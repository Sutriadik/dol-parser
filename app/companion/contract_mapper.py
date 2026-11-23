"""
Open ADE: Pemeta hasil ekstraksi Kontrak / SPK / PKS -> baris tabel companion (dol_schema).

Masukan: isi `*.extract.json` (atau hasil `OpenADEEngine.process_full` jenis kontrak).
Keluaran: {nama_tabel: [baris, ...]} untuk tabel kontrak yang BERLAKU: document, contract,
contract_party, contract_item, contract_requirement, extracted_field, extraction_run.

Aturan yang dijaga di sini:
- **Tidak ada nilai karangan.** Nilai yang tidak terbaca dikirim kosong, bukan diisi pengganti
  ("(tidak terbaca)", nama berkas sebagai judul pekerjaan, kota bawaan). Kekosongan itu
  terlihat PM sebagai field `kosong` di Hasil Ekstraksi.
- **Peran pihak dari identitas, bukan dari sebutan.** "Pihak Pertama/Kedua" bisa menunjuk
  BUT atau pelanggan tergantung format dokumen. Pihak yang namanya cocok dengan BUT adalah
  `pelaksana`; pihak lainnya `pemberi_kerja`. Sebutan aslinya tetap disimpan.
- **Draf BAST tidak dibuat di sini.** Tabel BAST masih usulan; penyusunan BAST nanti membaca
  nilai yang sudah dikonfirmasi PM dari database (lihat app/companion/generator.py).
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


def _roles(p1: dict[str, Any], p2: dict[str, Any]) -> dict[str, Any]:
    """-> {"Pihak Pertama": peran, "Pihak Kedua": peran, "catatan": teks|None}."""
    org1, org2 = txt(p1.get("Nama Perusahaan")), txt(p2.get("Nama Perusahaan"))
    kita1, kita2 = is_our_org(org1), is_our_org(org2)
    if kita1 and not kita2:
        return {"Pihak Pertama": "pelaksana", "Pihak Kedua": "pemberi_kerja", "catatan": None}
    if kita2 and not kita1:
        return {"Pihak Pertama": "pemberi_kerja", "Pihak Kedua": "pelaksana", "catatan": None}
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
        "catatan": f"[warning] Peran pihak kontrak belum pasti ({alasan}); sementara "
        f"Pihak Pertama dianggap pemberi kerja. Mohon dicek.",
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

    contract = {
        "_document_ref": doc_key,
        "contract_number": txt(data.get("Nomor Kontrak Kerja")),
        "contract_number_internal": txt(data.get("Nomor Kontrak Internal")),
        "work_title": txt(data.get("Nama Pekerjaan")),
        "location_text": txt(data.get("Lokasi")),
        "contract_date_text": tanggal_teks,
        "contract_date": iso(parse_indonesian_date(tanggal_teks)),
        "start_date_text": mulai_teks,
        "start_date": iso(parse_indonesian_date(mulai_teks)),
        "end_date_text": selesai_teks,
        "end_date": iso(parse_indonesian_date(selesai_teks)),
        "duration_text": txt(data.get("Durasi Kerja")) or jangka,
        "contract_value": num(data.get("Total Harga Pekerjaan")),
        "subtotal_value": num(data.get("sub total")),
        "vat_value": num(data.get("Total PPN")),
        "vat_percentage": txt(data.get("persentase ppn")),
        "currency": "IDR",
        "payment_mechanism": txt(data.get("Mekanisme Skema Pembayaran")),
        "penalty_terms": txt(data.get("Persentase Sanksi/Penalti")),
        "bast_terms": "\n".join(f"- {x}" for x in lampiran) or None,
        "bank_name": txt(data.get("Nama Bank")),
        "bank_account_number": txt(data.get("Nomor Rekening Bank")),
        "bank_account_name": txt(data.get("Nama Rekening Bank")),
    }

    p1, p2 = data.get("Pihak Pertama") or {}, data.get("Pihak Kedua") or {}
    peran = _roles(p1, p2)
    if peran["catatan"]:
        document["validation_notes"] = "\n".join(
            x for x in (document["validation_notes"], peran["catatan"]) if x
        )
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

    # Lampiran wajib BAST = separuh checklist gabungan (briefing hlm. 11 & 15). Halaman dan
    # kutipan diambil dari bukti grounding, supaya PM bisa mengecek tanpa membaca ulang.
    # line_no = indeks mentah + 1, sama dengan "Syarat Lampiran Wajib BAST[i]" di Hasil
    # Ekstraksi -- generator mencari keputusan PM lewat indeks itu.
    requirements = []
    markdown = result.get("markdown") or ""
    for i, mentah in enumerate(lampiran_mentah):
        teks = txt(mentah)
        if not teks:
            continue
        ev = evidence_for(result, f"Syarat Lampiran Wajib BAST[{i}]") or {}
        kutipan = txt(ev.get("evidence_text"))
        requirements.append(
            {
                "_contract_ref": doc_key,
                "line_no": i + 1,
                "requirement_type": "lampiran_wajib",
                "requirement_text": teks,
                "clause_ref": _cari_pasal_rujukan(markdown, kutipan),
                "evidence_page": ev.get("page"),
                "evidence_quote": kutipan,
            }
        )

    # Syarat serah terima dan boleh parsial: satu baris per ayat/butir berisi teks, pasal, dan
    # kutipan (briefing hlm. 11). Hanya disimpan; urutan BAUT -> BAST atau tenggat pemeriksaan
    # tidak ditafsirkan menjadi aturan. Generator dan checklist BAST hanya membaca lampiran_wajib.
    serah_mentah = data.get("Syarat Serah Terima") or []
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
