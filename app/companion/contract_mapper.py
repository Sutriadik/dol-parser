"""
Open ADE: Pemeta hasil ekstraksi Kontrak / SPK / PKS -> baris tabel companion (dol_schema).

Masukan: isi `*.extract.json` (atau hasil `OpenADEEngine.process_full` jenis kontrak).
Keluaran: {nama_tabel: [baris, ...]} untuk tabel kontrak yang BERLAKU: document, contract,
contract_party, contract_item, contract_requirement, contract_payment_term,
extracted_field, extraction_run.

Aturan yang dijaga di sini:
- **Tidak ada nilai karangan.** Nilai yang tidak terbaca dikirim kosong, bukan diisi pengganti
  ("(tidak terbaca)", nama berkas sebagai judul pekerjaan, kota bawaan). Kekosongan itu
  terlihat PM sebagai field `kosong` di Hasil Ekstraksi.
- **Arah & peran dua arah yang cerdas, bukan asumsi tunggal.** Dokumen bisa berupa kontrak
  pelanggan -> BUT (`dari_pelanggan`: BUT `pelaksana`) maupun PKS/SPK BUT -> vendor/mitra
  (`ke_vendor`: BUT `pemberi_kerja`), dan sebutan "Pihak Pertama/Kedua" bisa tertukar pada
  kedua arah. Penentuan peran memakai bukti rekening penerima, kalimat pembayaran, surat/
  penunjukan, serta profil pihak; bila meragukan atau bertentangan, dicatat `[warning]`.
- **Draf BAST tidak dibuat di dol-parser.** Yang disiapkan di sini hanya aturannya dari
  kontrak (lampiran wajib, syarat serah terima, boleh parsial). Perakitan BAST milik
  dol-bast-compiler (Network) dan render milik RPA (briefing hlm. 13 & 15).
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from app.companion.common import (
    document_key,
    document_row,
    evidence_for,
    extracted_field_rows,
    extraction_run_row,
    is_our_org,
    iso,
    jenis_biaya,
    num,
    parse_indonesian_date,
    txt,
)
from app.evidence.matcher import canon
from dol_schema import SCHEMA_VERSION

_SEBUTAN = {"Pihak Pertama": "PIHAK PERTAMA", "Pihak Kedua": "PIHAK KEDUA"}

_KATA_UMUM_PIHAK = {
    "pt",
    "cv",
    "ud",
    "pd",
    "tbk",
    "persero",
    "sdr",
    "sdri",
    "bpk",
    "bapak",
    "ibu",
    "drs",
    "dra",
    "ir",
    "hj",
    "h",
    "pimpinan",
    "direktur",
    "yth",
}
_BADAN_USAHA_ATAU_INSTANSI = re.compile(
    r"\b(?:pt|cv|ud|pd|firma|koperasi|yayasan|universitas|institut|politeknik|poltekkes|"
    r"iain|uin|sekolah|dinas|kementerian|badan|lembaga|pemerintah|pemkab|pemkot|pemprov|"
    r"kabupaten|kota|rsud|rumah\s+sakit|bank|persero|tbk|telkom|ltd|inc|corp|gmbh)\b",
    re.IGNORECASE,
)
_SAPAAN_INDIVIDU = re.compile(r"^\s*(?:sdr\.?|sdri\.?|bpk\.?|bapak|ibu)\b", re.IGNORECASE)
_INSTITUSI_PELANGGAN = re.compile(
    r"\b(?:telkom|telekomunikasi\s+indonesia|universitas|institut|politeknik|poltekkes|"
    r"iain|uin|yayasan|dinas|kementerian|badan|pemerintah|pemkab|pemkot|pemprov|"
    r"kabupaten|rsud|persero)\b",
    re.IGNORECASE,
)

_ATAS_NAMA_REK = re.compile(
    r"(?<![A-Za-z0-9])(?:atas\s+nama|a\.\s*n\.?|a/n|an\.)\s+"
    r"([A-Za-z0-9][A-Za-z0-9 .,'&-]{2,65})",
    re.IGNORECASE,
)
_KE_PIHAK_REK = re.compile(
    r"(?:ke\s+rekening|kepada|(?:oleh|dari)\s+pihak\s+(?:pertama|kedua)\s+kepada)\s+"
    r"pihak\s+(pertama|kedua)\b",
    re.IGNORECASE,
)
_BUT_KE_LAWAN = re.compile(
    r"\boleh\s+(?:pt\.?\s*)?bhakti\s+unggul\s+teknovasi\b[^.\n]{0,40}\bkepada\b",
    re.IGNORECASE,
)
_LAWAN_KE_BUT = re.compile(
    r"\bkepada\s+(?:pt\.?\s*)?bhakti\s+unggul\s+teknovasi\b",
    re.IGNORECASE,
)
_KEPADA_YTH = re.compile(r"kepada\s+yth\b[. :;,-]*([\s\S]{3,220})", re.IGNORECASE)
_BATAS_TUJUAN = re.compile(
    r"\b(?:perihal|hal|lampiran)\s*:|\bdengan\s+hormat\b|\bmenunjuk\b|\bberdasarkan\b",
    re.IGNORECASE,
)
_PENUNJUKAN_PELAKSANA = re.compile(
    r"(?:menunjuk|penunjukan)\s+([^\n.;]{3,80}?)\s+sebagai\s+pelaksana\b|"
    r"([^\n.;]{3,80}?)\s+telah\s+ditetapkan\s+sebagai\s+pelaksana\b",
    re.IGNORECASE,
)
_KEBUTUHAN_P1 = re.compile(
    r"\bpihak\s+pertama\b[^.\n]{0,120}\b"
    r"(?:membutuhkan\s+jasa|memberikan\s+pekerjaan|menyerahkan\s+pekerjaan)\b",
    re.IGNORECASE,
)

_POLA_JENIS_KONTRAK = (
    ("nota_pesanan", re.compile(r"\bnota\s+pesanan\b|\bnopes\b", re.I)),
    ("surat_pesanan", re.compile(r"\bsurat\s+pesanan\b", re.I)),
    (
        "spk",
        re.compile(r"\bsurat\s+perintah\s+(?:mulai\s+)?kerja\b|\bspmk\b|\bspk\b", re.I),
    ),
    ("pks", re.compile(r"\bperjanjian\s+kerja\s*sama\b|\bpks\b", re.I)),
    (
        "kontrak_kerja_sama",
        re.compile(r"\bkontrak\s+(?:kerja\s*sama|layanan|pengadaan|pekerjaan)\b", re.I),
    ),
)


def jenis_kontrak(nomor_kontrak: str | None, markdown: str = "") -> str | None:
    """
    Simpulkan `contract.contract_type` hanya dari tajuk pembuka markdown atau kode nomor
    kontrak yang eksplisit. Tidak menebak bila tidak ada penanda yang jelas.
    """
    kandidat = [markdown[:1500]] if markdown else []
    if markdown:
        heading = [
            baris.lstrip("# ").strip()
            for baris in markdown.splitlines()
            if baris.strip().startswith("#")
            and not re.match(r"^#+\s*(?:pasal\s+\d+|quotation\b|term)", baris.strip(), re.I)
        ]
        if heading:
            kandidat.append(" | ".join(heading[:8]))
    if nomor_kontrak:
        kandidat.append(nomor_kontrak)
    for sumber in kandidat:
        for kode, pola in _POLA_JENIS_KONTRAK:
            if pola.search(sumber):
                return kode
    return None


def _token_pihak(nama: str | None) -> set[str]:
    if not nama:
        return set()
    return {
        k
        for k in re.split(r"[^a-z0-9]+", nama.lower())
        if len(k) >= 3 and k not in _KATA_UMUM_PIHAK
    }


def _nama_pihak_cocok(teks: str | None, nama_pihak: str | None) -> bool:
    k_teks = _token_pihak(teks)
    k_pihak = _token_pihak(nama_pihak)
    if not k_teks or not k_pihak:
        return False
    irisan = k_teks & k_pihak
    ambang = 1 if len(k_pihak) == 1 else min(2, len(k_pihak))
    return len(irisan) >= ambang


def _adalah_perorangan(nama: str | None) -> bool:
    if not nama:
        return False
    teks = re.sub(r"\s+", " ", nama).strip()
    if not teks or teks.lower() == "null" or _BADAN_USAHA_ATAU_INSTANSI.search(teks):
        return False
    if _SAPAAN_INDIVIDU.match(teks):
        return True
    kata = re.findall(r"[A-Za-z]+", teks)
    if len(kata) < 2:
        return False
    return not any(k.lower() in {"dpmptsp", "kominfo", "diskominfo"} for k in kata)


def _sinyal_rekening(rek: str | None, nama_lawan: str | None) -> list[tuple[str, str, str]]:
    if not rek or rek.lower() == "null":
        return []
    if is_our_org(rek):
        return [("rekening", "dari_pelanggan", "rekening penerima milik BUT")]
    if _nama_pihak_cocok(rek, nama_lawan):
        return [("rekening", "ke_vendor", "rekening penerima milik vendor/mitra")]
    return []


def _sinyal_pembayaran(
    teks_pembayaran: str, but_di_p1: bool, nama_lawan: str | None
) -> list[tuple[str, str, str]]:
    if not teks_pembayaran:
        return []
    sinyal: list[tuple[str, str, str]] = []
    label_but = "pertama" if but_di_p1 else "kedua"
    for m in _ATAS_NAMA_REK.finditer(teks_pembayaran):
        pemilik = m.group(1)
        if is_our_org(pemilik):
            sinyal.append(("pembayaran", "dari_pelanggan", "pembayaran a.n. BUT"))
        elif _nama_pihak_cocok(pemilik, nama_lawan):
            sinyal.append(("pembayaran", "ke_vendor", "pembayaran a.n. vendor/mitra"))
    for m in _KE_PIHAK_REK.finditer(teks_pembayaran):
        tujuan = m.group(1).lower()
        if tujuan == label_but:
            sinyal.append(("pembayaran", "dari_pelanggan", "pembayaran ke pihak BUT"))
        elif nama_lawan:
            sinyal.append(("pembayaran", "ke_vendor", "pembayaran ke pihak lawan"))
    if _BUT_KE_LAWAN.search(teks_pembayaran):
        sinyal.append(("pembayaran", "ke_vendor", "pembayaran oleh BUT kepada lawan"))
    elif _LAWAN_KE_BUT.search(teks_pembayaran):
        sinyal.append(("pembayaran", "dari_pelanggan", "pembayaran kepada BUT"))
    return sinyal


def _sinyal_markdown(
    markdown: str, but_di_p1: bool, nama_lawan: str | None
) -> list[tuple[str, str, str]]:
    if not markdown:
        return []
    sinyal: list[tuple[str, str, str]] = []
    pembuka = markdown[:2000]
    m_yth = _KEPADA_YTH.search(pembuka)
    if m_yth:
        potongan = _BATAS_TUJUAN.split(m_yth.group(1), maxsplit=1)[0]
        baris_tujuan = " ".join(b.strip() for b in potongan.splitlines() if b.strip())[:160]
        if is_our_org(baris_tujuan):
            sinyal.append(("surat", "dari_pelanggan", "surat ditujukan kepada BUT"))
        elif _nama_pihak_cocok(baris_tujuan, nama_lawan):
            sinyal.append(("surat", "ke_vendor", "surat ditujukan BUT kepada vendor/mitra"))

    for m in _PENUNJUKAN_PELAKSANA.finditer(pembuka):
        pihak = m.group(1) or m.group(2)
        if is_our_org(pihak):
            sinyal.append(("penunjukan", "dari_pelanggan", "BUT ditunjuk sebagai pelaksana"))
        elif _nama_pihak_cocok(pihak, nama_lawan):
            sinyal.append(("penunjukan", "ke_vendor", "vendor/mitra ditunjuk sebagai pelaksana"))

    ttd_but = re.search(
        r"hormat\s+kami[\s\S]{0,120}(?:bhakti\s+unggul\s+teknovasi|\bbut\b)",
        markdown,
        re.I,
    )
    if re.search(r"saudara\s+kami\s+tunjuk", pembuka, re.I) and ttd_but:
        sinyal.append(("surat", "ke_vendor", "surat penunjukan resmi ditandatangani BUT"))

    if _KEBUTUHAN_P1.search(markdown[:4000]):
        sinyal.append(
            (
                "klausul",
                "ke_vendor" if but_di_p1 else "dari_pelanggan",
                "klausul kebutuhan jasa menunjuk Pihak Pertama",
            )
        )
    return sinyal


def arah_dan_peran_kontrak(data: dict[str, Any], markdown: str = "") -> dict[str, Any]:
    """
    Simpulkan arah kontrak (`dari_pelanggan` / `ke_vendor`) dan peran pihak (`pemberi_kerja`
    vs `pelaksana`) dari bukti rekening, pembayaran, surat/penunjukan, lalu profil pihak.
    """
    p1 = data.get("Pihak Pertama") or {}
    p2 = data.get("Pihak Kedua") or {}
    org1, org2 = txt(p1.get("Nama Perusahaan")), txt(p2.get("Nama Perusahaan"))
    kita1, kita2 = is_our_org(org1), is_our_org(org2)

    if not (kita1 ^ kita2):
        # Skema ekstraksi mendefinisikan Pihak Pertama = pemberi kerja (app/schemas/contract.py).
        # Dipakai hanya sebagai cadangan, dan PM diberi tahu bahwa perannya belum pasti.
        alasan = (
            "BUT tidak ditemukan di kedua pihak"
            if not (kita1 or kita2)
            else "kedua pihak tampak seperti BUT"
        )
        return {
            "Pihak Pertama": "pemberi_kerja",
            "Pihak Kedua": "pelaksana",
            "direction": None,
            "catatan": f"[warning] Peran pihak kontrak belum pasti ({alasan}); sementara "
            "Pihak Pertama dianggap pemberi kerja. Mohon dicek.",
        }

    nama_lawan = org2 if kita1 else org1
    ketentuan = data.get("Ketentuan Pembayaran") or []
    teks_pembayaran = "\n".join(
        [
            txt(data.get("Mekanisme Skema Pembayaran")) or "",
            *(txt(k) or "" for k in (ketentuan if isinstance(ketentuan, list) else [ketentuan])),
        ]
    ).strip()

    sinyal = (
        _sinyal_rekening(txt(data.get("Nama Rekening Bank")), nama_lawan)
        + _sinyal_pembayaran(teks_pembayaran, kita1, nama_lawan)
        + _sinyal_markdown(markdown, kita1, nama_lawan)
    )
    arah_unik = list(dict.fromkeys(arah for _, arah, _ in sinyal))
    catatan = None

    if len(arah_unik) == 1:
        arah = arah_unik[0]
    elif len(arah_unik) > 1:
        rekening_sinyal = [s for s in sinyal if s[0] == "rekening"]
        arah = rekening_sinyal[0][1] if rekening_sinyal else arah_unik[0]
        rincian = "; ".join(dict.fromkeys(alasan for _, _, alasan in sinyal))
        catatan = (
            f"[warning] Sinyal arah kontrak bertentangan ({rincian}); "
            f"sementara dicatat {arah}. Mohon dicek PM."
        )
    elif _adalah_perorangan(nama_lawan):
        arah = "ke_vendor"
    elif _INSTITUSI_PELANGGAN.search(nama_lawan or "") or kita2:
        arah = "dari_pelanggan"
    else:
        arah = "ke_vendor"
        catatan = (
            "[warning] Arah kontrak ke_vendor disimpulkan dari posisi Pihak Pertama tanpa bukti "
            "rekening/penunjukan; mohon dicek PM."
        )

    peran_but = "pelaksana" if arah == "dari_pelanggan" else "pemberi_kerja"
    peran_lawan = "pemberi_kerja" if peran_but == "pelaksana" else "pelaksana"
    return {
        "Pihak Pertama": peran_but if kita1 else peran_lawan,
        "Pihak Kedua": peran_lawan if kita1 else peran_but,
        "direction": arah,
        "catatan": catatan,
    }


# Sebutan SATU termin. "Termin sebanyak 2" atau "masing-masing termin" sengaja tidak cocok:
# kalimat seperti itu menjelaskan beberapa termin sekaligus.
_TERMIN = re.compile(
    r"\btermin\s+(?:ke[-\s]*)?(?:[IVX]+|\d+|pertama|kedua|ketiga|keempat|kelima|terakhir)\b"
    r"|\buang\s+muka\b|\bdown\s+payment\b|\bpelunasan\b|\bretensi\b",
    re.IGNORECASE,
)
_NOMINAL_RP = re.compile(r"Rp\.*\s*(\d[\d.,]*\d)", re.IGNORECASE)
_PERSEN = re.compile(r"\b\d{1,3}(?:[.,]\d+)?\s*%")
_BANYAK_TERMIN = re.compile(r"masing[-\s]*masing|\bsetiap\b|\btiap\b|per\s*bulan", re.I)


def _ketentuan_pembayaran(teks: str) -> dict[str, Any]:
    """
    Satu baris Ketentuan Pembayaran -> sebutan termin, nominal, persentase. Hanya yang
    tertulis: nominal diisi bila kalimat menyebut satu termin dengan tepat satu nominal Rp.
    Tidak ada pembagian total per termin dan tidak ada nominal dari persentase (aturan 3).
    """
    sebutan = [m.group(0) for m in _TERMIN.finditer(teks)]
    bernomor = {s.lower() for s in sebutan if s.lower().startswith("termin")}
    satu_termin = bool(sebutan) and len(bernomor) <= 1 and not _BANYAK_TERMIN.search(teks)
    nominal = {num(m.group(1)) for m in _NOMINAL_RP.finditer(teks)} - {None}
    persen = {p.replace(" ", "") for p in _PERSEN.findall(teks)}
    return {
        "term_label_text": sebutan[0] if satu_termin else None,
        "amount": nominal.pop() if satu_termin and len(nominal) == 1 else None,
        "percentage_text": persen.pop() if len(persen) == 1 else None,
    }


# Jenis = topik klausul, bukan keputusan boleh/tidak: isinya tetap dibaca PM. Klausul yang
# melarang serah terima sebagian tetap syarat_serah_terima, supaya "boleh_parsial" tidak
# pernah berlawanan dengan isinya. "sebagian" saja tidak cukup: Nota Pesanan menulis "Pejabat
# yang ... melaksanakan sebagian atau secara keseluruhan fungsi-fungsi delivery".
_PARSIAL = re.compile(
    r"\bparsial\b|\bbertahap\b|\bper\s*tahap(?:an)?\b|\bsebagian\s+(?:dari\s+)?(?:hasil\s+)?"
    r"pekerjaan\b|serah\s*terima(?:kan)?\s+(?:secara\s+)?sebagian",
    re.IGNORECASE,
)
_LARANGAN = re.compile(r"\btidak\s+(?:dapat|boleh|diperkenankan|diizinkan)\b", re.IGNORECASE)

# Baris serah terima mulai dari nomor ini. (contract_id, line_no) unik di seluruh Syarat
# Kontrak, dan foto bukti Network menunjuk baris lampiran lewat Id-nya. Dengan nomor yang
# menyambung lampiran, proses ulang yang mengubah jumlah lampiran akan menimpa baris lampiran
# menjadi syarat serah terima tanpa suara; dengan rentang sendiri, baris lampiran yang hilang
# dihapus dan ditolak bila masih dirujuk foto (nocodb_push._guard_not_referenced).
LINE_NO_SERAH_TERIMA = 101


def _jenis_syarat_serah_terima(teks: str) -> str:
    if _PARSIAL.search(teks) and not _LARANGAN.search(teks):
        return "boleh_parsial"
    return "syarat_serah_terima"


def _cari_pasal_rujukan(markdown: str, kutipan: str | None) -> str | None:
    """
    Cari nomor pasal (dan ayat bila ada) di markdown tempat kutipan lampiran wajib berada.
    Mengembalikan nilai hanya bila tepat satu rujukan cocok; bila nol atau ambigu -> None.
    """
    if not markdown or not kutipan:
        return None
    target = canon(kutipan)
    if len(target) < 12:
        return None
    potongan = target[:80]
    pasal: str | None = None
    temuan: list[str] = []
    for baris in markdown.splitlines():
        s = baris.strip()
        if not s:
            continue
        if s.startswith("#"):
            m = re.match(r"^#+\s*[*_]*pasal\s+(\d+)\b", s, re.I)
            pasal = m.group(1) if m else None
            continue
        if not pasal:
            continue
        teks_baris = re.sub(r"^[-*]\s+", "", s)
        bc = canon(teks_baris)
        if not bc:
            continue
        if potongan in bc or (len(bc) >= 20 and bc in target):
            m_ayat = re.match(r"^\((\d+)\)", teks_baris)
            rujukan = f"Pasal {pasal} ayat ({m_ayat.group(1)})" if m_ayat else f"Pasal {pasal}"
            temuan.append(rujukan)
    unik = list(dict.fromkeys(temuan))
    return unik[0] if len(unik) == 1 else None


def _jangka_waktu(teks: str | None):
    if not teks:
        return None, None
    tanggal = re.findall(
        r"\b\d{1,2}[-/ ]\d{1,2}[-/ ]\d{4}\b|\b\d{4}-\d{2}-\d{2}\b"
        r"|\b\d{1,2}\s+[A-Za-z]+\s+\d{4}\b",
        teks,
    )
    if len(tanggal) >= 2:
        return tanggal[0], tanggal[1]
    return None, None


LINE_NO_PRASYARAT_SERAH = 51

_LOKASI_PELAKSANAAN = re.compile(
    r"lokasi\s+(?:pelaksanaan(?:\s+pekerjaan)?|pekerjaan|instalasi(?:\s*/\s*layanan)?)"
    r"(?:\s+sebagaimana\s+dimaksud[^:\n]{0,80}?)?"
    r"(?:\s*(?::|adalah|yaitu|bertempat\s+di|\bdi\b))\s+([^\n]+)",
    re.IGNORECASE,
)
_LOKASI_ABAIKAN = re.compile(r"^(?:sesuai|tersebut|sebagaimana|terlampir)\b", re.IGNORECASE)

_TANGGAL_TEKS = r"(\d{1,2}\s+[A-Za-z]+\s+\d{4}|\d{1,2}[-/]\d{1,2}[-/]\d{4}|\d{4}-\d{2}-\d{2})"
_BATAS_DELIVERY = re.compile(
    r"(?:target\s+waktu\s+delivery|batas\s+waktu\s+(?:delivery|pengiriman|penyerahan)"
    r"|waktu\s+delivery(?:\s+layanan)?(?:\s*\([^)\n]+\))?)"
    r"[^\n.]{0,160}?(?:selambat[-\s]*lambatnya|paling\s+lambat|maksimal)\s+"
    r"(?:tanggal\s+)?" + _TANGGAL_TEKS,
    re.IGNORECASE,
)

_POLA_JENIS_DOKUMEN_LAMPIRAN: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("baut", re.compile(r"\bberita\s+acara\s+uji\s+terima\b|\bbaut\b|\buat\b", re.I)),
    ("bard", re.compile(r"\bberita\s+acara\s+rekonsiliasi\s+delivery\b|\bbard\b", re.I)),
    ("bapp", re.compile(r"\bberita\s+acara\s+pemeriksaan\s+pekerjaan\b|\bbapp\b", re.I)),
    ("bapb", re.compile(r"\bberita\s+acara\s+pemeriksaan\s+barang\b|\bbapb\b", re.I)),
    ("bast_vendor", re.compile(r"\bbast\s+(?:vendor|mitra)\b", re.I)),
    ("surat_jalan", re.compile(r"\bsurat\s+jalan\b|\bdelivery\s+order\b|\bdo\b", re.I)),
    ("sertifikat_garansi", re.compile(r"\bsertifikat\s+garansi\b|\bgaransi\s+resmi\b", re.I)),
    ("jaminan_pelaksanaan", re.compile(r"\bjaminan\s+pelaksanaan\b", re.I)),
    (
        "laporan_pekerjaan",
        re.compile(r"\blaporan\s+(?:pekerjaan|bulanan|pemeliharaan|kegiatan|pelaksanaan)\b", re.I),
    ),
    (
        "pemberitahuan_serah_terima",
        re.compile(
            r"\bpemberitahuan\s+tertulis\b|\bdelivery\s+notice\b|"
            r"\bmemberitahukan\s+secara\s+tertulis\b",
            re.I,
        ),
    ),
)

_PRASYARAT_SERAH_ATURAN: tuple[tuple[str, re.Pattern[str], str], ...] = (
    (
        "baut",
        re.compile(r"\bberita\s+acara\s+uji\s+terima\b|\bbaut\b", re.I),
        "Berita Acara Uji Terima (BAUT)",
    ),
    (
        "bard",
        re.compile(r"\bberita\s+acara\s+rekonsiliasi\s+delivery\b|\bbard\b", re.I),
        "Berita Acara Rekonsiliasi Delivery (BARD)",
    ),
    (
        "bapp",
        re.compile(r"\bberita\s+acara\s+pemeriksaan\s+pekerjaan\b|\bbapp\b", re.I),
        "Berita Acara Pemeriksaan Pekerjaan (BAPP)",
    ),
    (
        "bapb",
        re.compile(r"\bberita\s+acara\s+pemeriksaan\s+barang\b|\bbapb\b", re.I),
        "Berita Acara Pemeriksaan Barang (BAPB)",
    ),
    (
        "pemberitahuan_serah_terima",
        re.compile(
            r"\bmemberitahukan\s+secara\s+tertulis\b[^\n.]{0,120}"
            r"\b(?:sebelum|menyerahkan|pemeriksaan|uji\s+terima)\b",
            re.I,
        ),
        "Pemberitahuan Tertulis Sebelum Serah Terima",
    ),
)


def _lokasi_pelaksanaan(markdown: str) -> str | None:
    """Ambil lokasi instalasi/pelaksanaan pekerjaan di lapangan dari teks kontrak."""
    if not markdown:
        return None
    for m in _LOKASI_PELAKSANAAN.finditer(markdown):
        nilai = re.sub(r"\s+", " ", m.group(1)).strip(" .;:-")
        if len(nilai) < 8 or _LOKASI_ABAIKAN.match(nilai):
            continue
        return nilai
    return None


def _batas_delivery(markdown: str) -> tuple[str | None, str | None]:
    """Ambil tanggal batas waktu delivery/penyerahan bila tertulis eksplisit di kontrak."""
    if not markdown:
        return None, None
    for m in _BATAS_DELIVERY.finditer(markdown):
        teks = re.sub(r"\s+", " ", m.group(1)).strip()
        tgl_iso = iso(parse_indonesian_date(teks))
        if tgl_iso:
            return teks, tgl_iso
    return None, None


def _jenis_dokumen_lampiran(teks: str) -> str:
    """Petakan teks bebas syarat lampiran BAST ke kategori baku dol_schema (`doc_kind`)."""
    for kode, pola in _POLA_JENIS_DOKUMEN_LAMPIRAN:
        if pola.search(teks):
            return kode
    return "lainnya"


def _prasyarat_lampiran_dari_serah_terima(
    serah_mentah: list[Any],
    sudah_ada_kinds: set[str],
    result: dict[str, Any],
    doc_key: str,
) -> list[dict[str, Any]]:
    """
    Turunkan dokumen prasyarat BAST (BAUT, BARD, BAPP, BAPB, pemberitahuan tertulis) yang
    disebut eksplisit di `Syarat Serah Terima` menjadi baris `lampiran_wajib` ber-`doc_kind`.
    """
    hasil: list[dict[str, Any]] = []
    for j, klausul in enumerate(serah_mentah if isinstance(serah_mentah, list) else []):
        teks = txt(klausul.get("Isi Klausul")) if isinstance(klausul, dict) else None
        if not teks:
            continue
        ev = evidence_for(result, f"Syarat Serah Terima[{j}].Isi Klausul") or {}
        pasal = txt(klausul.get("Nomor Pasal"))
        kutipan = txt(ev.get("evidence_text"))
        halaman = ev.get("page")
        for kode, pola, label in _PRASYARAT_SERAH_ATURAN:
            if kode in sudah_ada_kinds or not pola.search(teks):
                continue
            sudah_ada_kinds.add(kode)
            hasil.append(
                {
                    "_contract_ref": doc_key,
                    "line_no": LINE_NO_PRASYARAT_SERAH + len(hasil),
                    "requirement_type": "lampiran_wajib",
                    "doc_kind": kode,
                    "requirement_text": label,
                    "clause_ref": pasal,
                    "evidence_page": halaman,
                    "evidence_quote": kutipan,
                }
            )
    return hasil


def map_contract(
    result: dict[str, Any], pdf_path: Path | None = None
) -> dict[str, list[dict[str, Any]]]:
    """Hasil ekstraksi kontrak -> {tabel: [baris]} sesuai dol_schema."""
    data = result.get("data") or {}
    doc_key = document_key(result, pdf_path)
    document = document_row(result, doc_key, "kontrak")

    tanggal_teks = txt(data.get("Tanggal Pembuatan Dokumen"))
    jangka = txt(data.get("Jangka Waktu"))
    mulai_teks, selesai_teks = _jangka_waktu(jangka)
    lampiran_mentah = data.get("Syarat Lampiran Wajib BAST") or []
    if not isinstance(lampiran_mentah, list):
        lampiran_mentah = [lampiran_mentah]
    lampiran = [txt(x) for x in lampiran_mentah if txt(x)]

    markdown = result.get("markdown") or ""
    p1, p2 = data.get("Pihak Pertama") or {}, data.get("Pihak Kedua") or {}
    peran = arah_dan_peran_kontrak(data, markdown)
    if peran["catatan"]:
        document["validation_notes"] = "\n".join(
            x for x in (document["validation_notes"], peran["catatan"]) if x
        )

    lokasi_pelaksanaan = _lokasi_pelaksanaan(markdown)
    delivery_teks, delivery_iso = _batas_delivery(markdown)
    serah_mentah = data.get("Syarat Serah Terima") or []

    # Lampiran wajib BAST = separuh checklist gabungan (briefing hlm. 11 & 15). Halaman dan
    # kutipan diambil dari bukti grounding, supaya PM bisa mengecek tanpa membaca ulang.
    # line_no = indeks mentah + 1, sama dengan "Syarat Lampiran Wajib BAST[i]" di Hasil
    # Ekstraksi -- generator mencari keputusan PM lewat indeks itu.
    requirements = []
    sudah_ada_kinds: set[str] = set()
    for i, mentah in enumerate(lampiran_mentah):
        teks = txt(mentah)
        if not teks:
            continue
        kode_dok = _jenis_dokumen_lampiran(teks)
        if kode_dok != "lainnya":
            sudah_ada_kinds.add(kode_dok)
        ev = evidence_for(result, f"Syarat Lampiran Wajib BAST[{i}]") or {}
        kutipan = txt(ev.get("evidence_text"))
        requirements.append(
            {
                "_contract_ref": doc_key,
                "line_no": i + 1,
                "requirement_type": "lampiran_wajib",
                "doc_kind": kode_dok,
                "requirement_text": teks,
                "clause_ref": _cari_pasal_rujukan(markdown, kutipan),
                "evidence_page": ev.get("page"),
                "evidence_quote": kutipan,
            }
        )

    prasyarat_serah = _prasyarat_lampiran_dari_serah_terima(
        serah_mentah, sudah_ada_kinds, result, doc_key
    )
    requirements.extend(prasyarat_serah)

    # Ringkasan di kolom contract.bast_terms: pakai Syarat Lampiran Wajib BAST bila ada; bila
    # kosong namun pasal serah terima menyebut prasyarat (mis. BAUT/BARD), tampilkan ringkasannya.
    ringkas_bast = lampiran or [r["requirement_text"] for r in prasyarat_serah]

    nomor_kontrak = txt(data.get("Nomor Kontrak Kerja"))
    contract = {
        "_document_ref": doc_key,
        "direction": peran["direction"],
        "contract_type": jenis_kontrak(nomor_kontrak, markdown),
        "contract_number": nomor_kontrak,
        "contract_number_internal": txt(data.get("Nomor Kontrak Internal")),
        "work_title": txt(data.get("Nama Pekerjaan")),
        "location_text": txt(data.get("Lokasi")),
        "work_location_text": lokasi_pelaksanaan,
        "contract_date_text": tanggal_teks,
        "contract_date": iso(parse_indonesian_date(tanggal_teks)),
        "start_date_text": mulai_teks,
        "start_date": iso(parse_indonesian_date(mulai_teks)),
        "end_date_text": selesai_teks,
        "end_date": iso(parse_indonesian_date(selesai_teks)),
        "delivery_deadline_text": delivery_teks,
        "delivery_deadline": delivery_iso,
        "duration_text": txt(data.get("Durasi Kerja")) or jangka,
        "contract_value": num(data.get("Total Harga Pekerjaan")),
        "subtotal_value": num(data.get("sub total")),
        "vat_value": num(data.get("Total PPN")),
        "vat_percentage": txt(data.get("persentase ppn")),
        "currency": "IDR",
        "payment_mechanism": txt(data.get("Mekanisme Skema Pembayaran")),
        "penalty_terms": txt(data.get("Persentase Sanksi/Penalti")),
        "bast_terms": "\n".join(f"- {x}" for x in ringkas_bast) or None,
        "bank_name": txt(data.get("Nama Bank")),
        "bank_account_number": txt(data.get("Nomor Rekening Bank")),
        "bank_account_name": txt(data.get("Nama Rekening Bank")),
    }

    parties = []
    for sebutan, party in (("Pihak Pertama", p1), ("Pihak Kedua", p2)):
        org = txt(party.get("Nama Perusahaan"))
        if not org:
            continue  # pihak tanpa nama tidak bisa dikenali PM
        parties.append(
            {
                "_contract_ref": doc_key,
                "role": peran[sebutan],
                "party_label_text": _SEBUTAN[sebutan],
                "org_name_text": org,
                "signer_name": txt(party.get("Nama Representative")),
                "signer_title": txt(party.get("Jabatan")),
                "org_address_text": txt(party.get("Alamat")),
            }
        )

    # line_no = urutan baca. Kolom "No" di dokumen kadang berulang atau "1a/1b".
    items = []
    raw_items = data.get("List Item/Barang") or []
    for i, row in enumerate(raw_items if isinstance(raw_items, list) else [], 1):
        if not isinstance(row, dict):
            continue
        desc = txt(row.get("Deskripsi Item/Barang/Pekerjaan")) or txt(row.get("Deskripsi"))
        if not desc:
            continue
        items.append(
            {
                "_contract_ref": doc_key,
                "line_no": i,
                "category": txt(row.get("Kategori/Kelompok")),
                "description": desc,
                "specification": txt(row.get("Spesifikasi")),
                "quantity": num(row.get("volume")),
                "unit": txt(row.get("unit")),
                "period": txt(row.get("Periode/Durasi")),
                "unit_price": num(row.get("Harga Satuan")),
                "line_total": num(row.get("Jumlah Harga")),
                "charge_type": jenis_biaya(row.get("Jenis Biaya")),
                "remarks": txt(row.get("Keterangan")),
            }
        )

    # Syarat serah terima dan boleh parsial: satu baris per ayat/butir berisi teks, pasal, dan
    # kutipan (briefing hlm. 11).
    for j, klausul in enumerate(serah_mentah if isinstance(serah_mentah, list) else []):
        teks = txt(klausul.get("Isi Klausul")) if isinstance(klausul, dict) else None
        if not teks:
            continue
        ev = evidence_for(result, f"Syarat Serah Terima[{j}].Isi Klausul") or {}
        requirements.append(
            {
                "_contract_ref": doc_key,
                "line_no": LINE_NO_SERAH_TERIMA + j,
                "requirement_type": _jenis_syarat_serah_terima(teks),
                "doc_kind": None,
                "requirement_text": teks,
                "clause_ref": txt(klausul.get("Nomor Pasal")),
                "evidence_page": ev.get("page"),
                "evidence_quote": txt(ev.get("evidence_text")),
            }
        )

    # Termin dan syarat pembayaran. Semua baris disimpan (sebutan termin kosong = syarat umum);
    # line_no = indeks mentah + 1, sama dengan "Ketentuan Pembayaran[i]" di Hasil Ekstraksi.
    ketentuan_mentah = data.get("Ketentuan Pembayaran") or []
    if not isinstance(ketentuan_mentah, list):
        ketentuan_mentah = [ketentuan_mentah]
    payment_terms = []
    for i, mentah in enumerate(ketentuan_mentah):
        teks = txt(mentah)
        if not teks:
            continue
        ev = evidence_for(result, f"Ketentuan Pembayaran[{i}]") or {}
        payment_terms.append(
            {
                "_contract_ref": doc_key,
                "line_no": i + 1,
                "term_text": teks,
                **_ketentuan_pembayaran(teks),
                "evidence_page": ev.get("page"),
                "evidence_quote": txt(ev.get("evidence_text")),
            }
        )

    return {
        "document": [document],
        "contract": [contract],
        "contract_party": parties,
        "contract_item": items,
        "contract_requirement": requirements,
        "contract_payment_term": payment_terms,
        "extracted_field": extracted_field_rows(result, doc_key),
        "extraction_run": [extraction_run_row(result, doc_key, SCHEMA_VERSION)],
    }
