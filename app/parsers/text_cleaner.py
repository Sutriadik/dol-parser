"""
Open ADE: pembersihan teks hasil OCR

Membersihkan output OCR (PaddleOCR/Docling) sebelum dikirim ke LLM dan sebelum disimpan ke
*.parse.md.
Membereskan salah baca karakter OCR, kata yang menempel, dan perataan kolom tabel. Salah
ketik penulis dokumen dibiarkan apa adanya.

Pipeline cleaning:
  1. fix_common_ocr_typos()         : Perbaiki typo karakter OCR (TELK0M, 0racle, Isiam, dll.)
  2. fix_missing_spaces()           : Perbaiki kata/angka/tanda baca yang menempel
  3. fix_entity_and_legal_spacing() : Perbaiki kata kapital, nomor pasal, lampiran, badan usaha
  4. normalize_entity_casing()      : Normalisasi casing entitas resmi
  5. clean_signature_noise()        : Hapus artefak noise stempel/tanda tangan (MmEto, fer, dll.)
  6. clean_footer_noise()           : Bersihkan footer/running noise yang menyusup ke teks
  7. fix_number_formatting()        : Normalisasi format angka dan rupiah
  8. normalize_whitespace()         : Collapse spasi berlebih, rapikan newline
  9. reformat_tables()              : Ratakan ulang kolom tabel Markdown
  10. clean_ocr_text()              : Master function yang mengorkestrasi seluruh pipeline
"""

import re
from collections import Counter
from difflib import SequenceMatcher

from app.parsers.table_converter import reformat_markdown_tables_in_text

# 1. Common OCR Typo Dictionary

OCR_TYPO_MAP: dict[str, str] = {
    # Angka ↔ Huruf confusion
    "Nom0r": "Nomor",
    "nom0r": "nomor",
    "N0mor": "Nomor",
    "n0mor": "nomor",
    "0racle": "Oracle",
    "0racie": "Oracle",
    "Oracie": "Oracle",
    "oracie": "oracle",
    "TELK0M": "TELKOM",
    "Telk0m": "Telkom",
    "TELkoM": "TELKOM",
    "TELKOMREGIONALI": "TELKOM REGIONAL I",
    "TELKOMREGIONAL": "TELKOM REGIONAL",
    "REGIONALI": "REGIONAL I",
    "PlHAK": "PIHAK",
    "PiHAK": "PIHAK",
    "Plhak": "Pihak",
    "UNIvERsITAs": "UNIVERSITAS",
    "TELkOM": "TELKOM",
    "BHAKTi": "BHAKTI",
    "TEKNOvASI": "TEKNOVASI",
    "Isiam": "Islam",
    "isiam": "islam",
    "BuT": "BUT",
    "ATs": "ATS",
    "&OPERATION": "& OPERATION",
    "&operation": "& operation",
    # Kata menempel karena spasi hilang saat OCR
    "Yangdalam": "Yang dalam",
    "sebaik-baiknya.Berdasarkan": "sebaik-baiknya. Berdasarkan",
    "danSustainability": "dan Sustainability",
    "perbuatanhukum": "perbuatan hukum",
    "yangberwenang": "yang berwenang",
    "LampiranII": "Lampiran II",
    "LampiranI": "Lampiran I",
}
# Kamus ini hanya untuk salah BACA OCR (huruf/angka tertukar, spasi hilang). Salah KETIK penulis
# dokumen ("Standart", "Acess Point", "Progam", "diatas") sengaja tidak dibetulkan: golden dan PM
# membandingkan dengan PDF, dan entri seperti itu dulu diambil dari dokumen golden sendiri
# sehingga ikut menaikkan skor eval pada dokumen yang sama.
#
# Penggantian berbatas kata. Tanpa batas, "REGIONALI" memecah "REGIONALISASI" menjadi
# "REGIONAL ISASI", dan "sebesar Rp" -> "sebesar Rp." membuat "Rp." menjadi "Rp..". Batasnya
# huruf/angka saja, bukan \w: garis bawah teks miring markdown bukan bagian kata.
_TYPO_PATTERNS = [
    (
        re.compile(
            ("(?<![A-Za-z0-9])" if typo[0].isalnum() else "")
            + re.escape(typo)
            + ("(?![A-Za-z0-9])" if typo[-1].isalnum() else "")
        ),
        correct,
    )
    for typo, correct in OCR_TYPO_MAP.items()
]


# Huruf kecil yang bentuknya sama dengan kapitalnya (c k o s v w x z) dan terselip di tengah
# kata kapital hampir pasti salah baca OCR ("KERJAsAMA"). Aturan ini menggantikan entri kamus
# per kata -- kamus lama sempat memuat nama penandatangan asli hanya untuk satu huruf "w".
_KAPITAL_SALAH_BACA = re.compile(r"\b([A-Z]{2,})([cksovwxz])(?=[A-Z]{2,}\b)")


def fix_common_ocr_typos(text: str) -> str:
    """Mengganti typo OCR umum berdasarkan dictionary lookup."""
    for pattern, correct in _TYPO_PATTERNS:
        text = pattern.sub(correct, text)
    return _KAPITAL_SALAH_BACA.sub(lambda m: m.group(1) + m.group(2).upper(), text)


# 2. Fix Missing Spaces & Concatenations


def fix_missing_spaces(text: str) -> str:
    """
    Memperbaiki kata/angka/simbol yang menempel tanpa spasi.
    Menangani kasus uppercase glued words, missing space after punctuation, dll.
    """
    # 1. Angka menempel huruf: "29Mei" → "29 Mei", "11Kedaung" → "11 Kedaung", "12Lebak" → "12
    # Lebak"
    text = re.sub(r"(\d)([A-Z][a-z])", r"\1 \2", text)

    # 2. Nomor pasal / lampiran / tahun / tanggal yang menempel ke angka:
    # "Nomor2" → "Nomor 2", "Tahun2025" → "Tahun 2025", "tanggal3" → "tanggal 3", "Pasal2" → "Pasal
    # 2"
    text = re.sub(
        r"\b(Nomor|Tahun|tanggal|Pasal|No\.|Lampiran)(\d+)", r"\1 \2", text, flags=re.IGNORECASE
    )

    # 3. Nomor urut list menempel di awal kata: "1TELKOM" → "1. TELKOM", "1TELKOM"
    text = re.sub(r"(?m)^(\d+)([A-Z]{2,})", r"\1. \2", text)

    # 4. Spasi setelah No. <angka>: "No.1" → "No. 1", "No.12" → "No. 12"
    text = re.sub(r"\bNo\.(\d+)", r"No. \1", text)

    # 5. Spasi antara angka desimal/kolektif dan kata: "456.000sebuah" → "456.000 sebuah"
    text = re.sub(r"(\d{3}\.\d{3})([a-zA-Z])", r"\1 \2", text)

    # 6. Kata menempel kata (CamelCase): "InformasiUniversitas" → "Informasi Universitas".
    # Guard kata kiri minimal 5 huruf supaya nama produk CamelCase (FortiGate, PowerPoint) tidak
    # terpecah
    text = re.sub(r"(?<![A-Za-z])([A-Z]?[a-z]{5,})([A-Z][a-z]{2,})", r"\1 \2", text)

    # 7. "sebesarRp" → "sebesar Rp", "Rp.174" → "Rp. 174"
    text = re.sub(r"([a-z])(Rp[\.\s])", r"\1 \2", text)
    text = re.sub(r"(Rp\.?)(\d)", r"\1 \2", text)

    # 8. Titik menempel huruf besar (awal kalimat baru): "terlampir.Berdasarkan" → "terlampir.
    # Berdasarkan"
    text = re.sub(r"\.([A-Z])", r". \1", text)

    # 9. Koma menempel huruf/kata: "Bandung,40257" → "Bandung, 40257", "2024,yang" → "2024, yang",
    # "2025,selanjutnya" → "2025, selanjutnya"
    # Koma setelah digit diikuti digit TIDAK disentuh: "166.500.000,00", "1,5" tetap utuh
    text = re.sub(r"(?<!\d),(?=[^\s,])", ", ", text)
    text = re.sub(r"(\d{4}),([A-Za-z])", r"\1, \2", text)
    text = re.sub(r"(\d),([A-Za-z])", r"\1, \2", text)

    # 10. Typo OCR "JI." (huruf I) untuk singkatan "Jl." (Jalan)
    text = re.sub(r"\bJI\.(?=\s*[A-Z0-9])", "Jl.", text)

    # 11. Titik dua menempel huruf/angka: "Alamat:Jl." → "Alamat: Jl.", "Nomor:687" → "Nomor: 687"
    text = re.sub(r":([A-Za-z])", r": \1", text)
    text = re.sub(r":(\d)", r": \1", text)

    # 12. Kurung tutup menempel huruf: ")PIHAK" → ") PIHAK", "(UIN)Kota" → "(UIN) Kota"
    text = re.sub(r"\)([A-Za-z])", r") \1", text)

    # 13. Huruf menempel kurung buka: "sah(" → "sah (", "Negeri(UIN)" → "Negeri (UIN)"
    text = re.sub(r"([a-zA-Z])\(", r"\1 (", text)

    # 14. "disebutBUT"" → 'disebut "BUT"'
    text = re.sub(r'disebut\s*"?([A-Z]{2,})"?', r'disebut "\1"', text)
    text = re.sub(r'"Para Pihak dan', r'"Para Pihak" dan', text)

    return text


# 3. Fix Entity & Legal Spacing (Uppercase Compounds)

UPPERCASE_GLUED_PAIRS = [
    (r"\bTELEKOMUNIKASIINDONESIA\b", "TELEKOMUNIKASI INDONESIA"),
    (r"\bPENYEDIAANFIREWALL\b", "PENYEDIAAN FIREWALL"),
    (r"\bCPEUNTUK\b", "CPE UNTUK"),
    (r"\bPIHAKPERTAMA\b", "PIHAK PERTAMA"),
    (r"\bPIHAKKEDUA\b", "PIHAK KEDUA"),
    (r"\bPIHAKKESATU\b", "PIHAK KESATU"),
    (r"\bPERTAMAmemberi\b", "PERTAMA memberi"),
    (r"\bKONTRAKLAYANAN\b", "KONTRAK LAYANAN"),
    (r"\bLINGKUPPEKERJAAN\b", "LINGKUP PEKERJAAN"),
    (r"\bSYARAT-SYARATPELAKSANAAN\b", "SYARAT-SYARAT PELAKSANAAN"),
    (r"\bUNIVERSITASISLAMNEGERI\b", "UNIVERSITAS ISLAM NEGERI"),
    (r"\bSURATPERINTAHKERJA\b", "SURAT PERINTAH KERJA"),
    (r"\bBERITAACARA\b", "BERITA ACARA"),
    (r"\bIslamNegeri\b", "Islam Negeri"),
    (r"\bPutihKec\.\b", "Putih Kec."),
    (r"\bAgamSumatera\b", "Agam Sumatera"),
    (r"\bKotaBandung\b", "Kota Bandung"),
    (r"\bJawaBarat\b", "Jawa Barat"),
    (r"\bCoblongKota\b", "Coblong Kota"),
    (r"\bSiliwangi-Coblong\b", "Siliwangi - Coblong"),
]


def fix_entity_and_legal_spacing(text: str) -> str:
    """Memperbaiki kata-kata entitas hukum dan kapital yang menempel dari OCR."""
    for pattern, replacement in UPPERCASE_GLUED_PAIRS:
        text = re.sub(pattern, replacement, text, flags=re.IGNORECASE)
    return text


# 4. Normalize Entity Casing

UPPERCASE_ENTITIES = [
    r"universitas\s+telkom",
    r"pt\.\s*bhakti\s+unggul\s+teknovasi",
    r"pihak\s+pertama",
    r"pihak\s+kedua",
    r"pihak\s+kesatu",
    r"surat\s+perintah\s+kerja",
    r"berita\s+acara\s+serah\s+terima",
]


def normalize_entity_casing(text: str) -> str:
    """Normalisasi casing acak dari OCR pada entitas penting."""
    for pattern in UPPERCASE_ENTITIES:
        text = re.sub(pattern, lambda m: m.group(0).upper(), text, flags=re.IGNORECASE)
    return text


# 5. Clean Signature Noise & Artifacts


def clean_signature_noise(text: str) -> str:
    """
    Menghapus artefak noise hasil OCR stempel basah / tanda tangan
    (seperti 'MmEto', 'fer', 'XMohamad', karakter sampah 1-3 huruf terisolasi di area ttd).
    """
    lines = text.split("\n")
    cleaned_lines = []

    # Pola kata sampah yang sering muncul dari stempel/tanda tangan
    noise_standalone_words = {
        "mmeto",
        "fer",
        "ttd",
        "materai",
        "ttd.",
        "cap",
        "stempel",
        "xmohamad",
        "xindah",
        "x",
        "xx",
        "xxx",
        "v",
        "vv",
    }

    for line in lines:
        stripped = line.strip()
        stripped_lower = stripped.lower()

        # Hapus baris sampah pendek 1-6 huruf yang cocok dengan noise stempel
        if stripped_lower in noise_standalone_words:
            continue

        # Hapus baris karakter acak tanpa vokal yang bermakna atau hanya simbol/huruf aneh
        if (
            len(stripped) <= 4
            and re.match(r"^[a-zA-Z\W_]+$", stripped)
            and not any(v in stripped_lower for v in "aeiou")
        ):
            continue

        # Hilangkan awalan 'X' atau 'x' pada nama penandatangan (akibat tanda tangan/silang)
        # Misal: "XBudi Santoso Wijaya" → "Budi Santoso Wijaya"
        line_clean = re.sub(r"\b[xX]([A-Z][a-z]+(?:\s+[A-Z][a-z]+)+)\b", r"\1", line)
        cleaned_lines.append(line_clean)

    return "\n".join(cleaned_lines)


# 5b. Pemulihan nama penandatangan rusak OCR dari penyebutan bersih di awal dokumen

_CAMEL_OCR = re.compile(r"(?<![A-Za-z])([A-Z]?[a-z]{5,})([A-Z][a-z]{2,})")
_STOP_NAMA = (
    r"(?=\s*(?:,|;|dalam[ \t]+hal|jabatan\b|selaku\b|selanjutnya\b|"
    r"yang[ \t]+bertindak|berkedudukan\b|dengan[ \t]+jabatan|\n|$))"
)
_PAT_DIWAKILI = re.compile(
    r"diwakili(?:[ \t]+secara[ \t]+sah)?[ \t]+oleh[ \t]*[,:]?[ \t]*"
    r"(?:(?:Bapak|Ibu|Sdr\.?|Sdri\.?|Ir\.?|Dr\.?|Prof\.?|H\.?|Hj\.?)[ \t]+)*"
    r"([A-Z][A-Za-z.'-]+(?:[ \t]+[A-Z][A-Za-z.'-]+){0,4}?)" + _STOP_NAMA,
    re.IGNORECASE,
)
_PAT_NAMA = re.compile(
    r"(?:^|\n)[ \t]*(?:[-*][ \t]*)?\*{0,2}"
    r"Nama(?:[ \t]+(?:Jelas|Lengkap|Wakil|Perwakilan))?\*{0,2}"
    r"(?:[ \t]*\n{1,2}[ \t]*|[ \t]*):[ \t]*"
    r"([A-Z][A-Za-z.'-]+(?:[ \t]+[A-Z][A-Za-z.'-]+){0,4}?)" + _STOP_NAMA,
)
_PAT_NAMA_JABATAN_KOLOM = re.compile(
    r"(?:^|\n)[ \t]*(?:[-*][ \t]*)?Nama[ \t]*\n{1,2}[ \t]*Jabatan[ \t]+"
    r"([A-Z][A-Za-z.'-]+(?:[ \t]+[A-Z][A-Za-z.'-]+){0,4}?)"
    r"(?=[ \t]+(?:direktur|director|manager|manajer|kepala|wakil|ketua|sm\b|gm\b|vp\b))",
    re.IGNORECASE,
)
_PAT_INDIVIDU = re.compile(
    r"(?:^|\n)[ \t]*(?:[-*][ \t]*)?(?:I{1,2}|[12])\.[ \t]*"
    r"([A-Z][A-Za-z.'-]+(?:[ \t]+[A-Z][A-Za-z.'-]+){0,4})[ \t]*,[ \t]*adalah[ \t]+"
    r"(?:Warga[ \t]+Negara|perseorangan|individu)",
    re.IGNORECASE,
)
_BUKAN_NAMA = {
    "pt",
    "cv",
    "ud",
    "tbk",
    "persero",
    "perseroan",
    "perusahaan",
    "universitas",
    "dinas",
    "kementerian",
    "bank",
    "proyek",
    "pekerjaan",
    "pengadaan",
    "layanan",
    "tidak",
    "tersedia",
    "terlampir",
    "jabatan",
    "direktur",
    "manager",
    "manajer",
    "pihak",
    "pertama",
    "kedua",
    "kesatu",
    "telkom",
    "indonesia",
    "kontrak",
    "meterai",
    "tempel",
    "bandung",
    "jakarta",
    "medan",
    "surabaya",
    "hormat",
    "kami",
    "be",
    "tel",
    "mitra",
    "tembusan",
    "lampiran",
    "total",
    "subtotal",
    "ppn",
}
_JABATAN_AWAL_TTD = re.compile(
    r"^(?:direktur|direktor|diektur|ditektur|director|dirut|manager|manajer|mgr|sm|gm|vp|"
    r"evp|svp|senior|kepala|kabag|kasubag|ketua|sekretaris|pimpinan|presiden|komisaris|"
    r"asman|staf|staff|officer|head|chief|koordinator|ppk|rektor|dekan|wakil|plt|pgs|"
    r"pjs|ka\.?\s*bag)(?:$|[^a-z])",
    re.IGNORECASE,
)
_TTD_TRIGGER = re.compile(
    r"(?:^|\n)(?:##\s*)?(?:[-*]\s*)?\*{0,2}(?:PIHAK\s+(?:PERTAMA|KEDUA|KESATU)|"
    r"Hormat\s+Kami\b|MITRA\s*,?\s*$|METERAI\b|TEMPEL\b|"
    r"Demikian\s+(?:Kontrak|Perjanjian|Surat|Nota))",
    re.IGNORECASE,
)
_LABEL_FORM_TTD = re.compile(
    r"^(?:jabatan|alamat|npwp|telp|telepon|email|nomor|tanggal|perihal|lampiran)\s*:",
    re.IGNORECASE,
)


def _kata_huruf(teks: str) -> list[str]:
    return [re.sub(r"[^a-z]", "", w.lower()) for w in teks.split() if re.search(r"[A-Za-z]", w)]


def _bersih_ascii(teks: str) -> bool:
    return (
        bool(teks) and teks.isascii() and all(re.fullmatch(r"[A-Za-z.-]+", t) for t in teks.split())
    )


def _validasi_nama_konteks(teks: str, *, ascii_only: bool = False) -> str | None:
    bersih = re.sub(r"[*_]+", "", teks).strip(" ,.;:-")
    toks = bersih.split()
    if not (1 <= len(toks) <= 5):
        return None
    if any(re.search(r"\d|[@#$%^&*]", t) for t in toks):
        return None
    if ascii_only and not _bersih_ascii(" ".join(toks)):
        return None
    huruf = [re.sub(r"[^a-z]", "", t.lower()) for t in toks]
    if any(len(h) < 2 for h in huruf) or (set(huruf) & _BUKAN_NAMA):
        return None
    return " ".join(toks)


def kumpulkan_nama_bersih(text: str) -> list[tuple[int, str]]:
    """Kumpulkan `(posisi, nama)` dari penyebutan bersih di mukadimah atau baris `Nama:`."""
    if not text:
        return []
    t = _CAMEL_OCR.sub(r"\1 \2", text)
    hasil: list[tuple[int, str]] = []
    terlihat: set[str] = set()
    kandidat = []
    for pat in (_PAT_DIWAKILI, _PAT_NAMA, _PAT_NAMA_JABATAN_KOLOM, _PAT_INDIVIDU):
        for m in pat.finditer(t):
            kandidat.append((m.start(), m.group(1)))
    for pos, raw in sorted(kandidat, key=lambda x: x[0]):
        nama = _validasi_nama_konteks(raw)
        if nama and nama.lower() not in terlihat:
            terlihat.add(nama.lower())
            hasil.append((pos, nama))
    return hasil


def _skor_mirip_nama(kandidat: str, ref: str) -> float:
    wc, wr = _kata_huruf(kandidat), _kata_huruf(ref)
    if not wc or not wr or wc == wr:
        return 0.0
    ca, cr = "".join(wc), "".join(wr)
    if not ca or not cr:
        return 0.0
    full = SequenceMatcher(None, ca, cr).ratio()
    if len(wc) == len(wr) == 1:
        return full if len(cr) >= 5 and full >= 0.80 else 0.0
    if len(wc) < len(wr) and len(wr) >= 2:
        # Nama yang menempel akibat OCR (mis. "Mohamad'VeniRaharja" vs "Mohamad Veni Raharja")
        return full if full >= 0.85 else 0.0
    if len(wc) != len(wr):
        return 0.0
    ratios = [SequenceMatcher(None, a, b).ratio() for a, b in zip(wc, wr)]
    if not any(r >= 0.85 and len(b) >= 4 for r, b in zip(ratios, wr)) or full < 0.60:
        return 0.0
    for a, b, r in zip(wc, wr, ratios):
        if r >= 0.72:
            continue
        if len(b) >= 6 and a[:2] == b[:2] and 0.65 <= len(a) / len(b) <= 1.35 and r >= 0.42:
            continue
        return 0.0
    return full


def cari_nama_serupa(kandidat: str, referensi: list[str]) -> str | None:
    """
    Cari nama bersih di `referensi` yang merupakan orang yang sama dengan `kandidat` yang
    rusak dibaca OCR (tertimpa meterai/tanda tangan). Mengembalikan None bila sudah identik
    bersih, berbeda orang, atau seri/ambigu dengan lebih dari satu referensi.
    """
    if not kandidat or not referensi:
        return None
    if sum(c.isdigit() for c in kandidat) > 2:
        return None
    wc = _kata_huruf(kandidat)
    if len("".join(wc)) < 3:
        return None
    persis = [r for r in referensi if r and _kata_huruf(r) == wc]
    if persis:
        if _bersih_ascii(kandidat):
            return None
        terbaik = persis[0]
        huruf_kandidat = re.sub(r"[^A-Za-z]", "", kandidat)
        return terbaik.upper() if huruf_kandidat.isupper() else terbaik
    kandidat_skor = [(_skor_mirip_nama(kandidat, ref), ref) for ref in referensi if ref]
    lolos = [(s, r) for s, r in kandidat_skor if s > 0]
    if not lolos:
        return None
    lolos.sort(key=lambda x: x[0], reverse=True)
    if len(lolos) > 1 and lolos[0][0] - lolos[1][0] < 0.15:
        return None
    terbaik = lolos[0][1]
    huruf_kandidat = re.sub(r"[^A-Za-z]", "", kandidat)
    return terbaik.upper() if huruf_kandidat.isupper() else terbaik


def _pecah_baris_ttd(line: str) -> tuple[str, str, list[str], list[str], str]:
    indent = line[: len(line) - len(line.lstrip(" \t"))]
    s = line[len(indent) :].rstrip("\r\n")
    eol = line[len(indent) + len(s) :]
    pembungkus = ""
    for w in ("**", "__", "*", "_"):
        if len(s) > len(w) * 2 and s.startswith(w) and s.endswith(w):
            pembungkus, s = w, s[len(w) : -len(w)].strip()
            break
    toks = s.split()
    cut = next(
        (i for i, t in enumerate(toks) if _JABATAN_AWAL_TTD.match(t.strip(".,:;()"))), len(toks)
    )
    return indent, pembungkus, toks[:cut], toks[cut:], eol


def _ada_derau_stempel(nama_toks: list[str]) -> bool:
    if not nama_toks:
        return False
    if not _bersih_ascii(" ".join(nama_toks)):
        return True
    if any(len(re.sub(r"[^A-Za-z]", "", t)) < 2 for t in nama_toks):
        return True
    huruf = [t for t in nama_toks if re.search(r"[A-Za-z]", t)]
    return bool(huruf and 0.5 <= sum(t.isupper() for t in huruf) / len(huruf) < 1.0)


def pulihkan_baris_penandatangan(
    line: str,
    referensi: list[str],
    *,
    hanya_jika_berderau: bool = False,
) -> str:
    """Pulihkan potongan nama di satu baris tanda tangan bila cocok dengan referensi."""
    if not line or not referensi:
        return line
    indent, pembungkus, nama_toks, sisa_toks, eol = _pecah_baris_ttd(line)
    if not nama_toks:
        return line
    berderau = _ada_derau_stempel(nama_toks)
    varian = [nama_toks]
    tanpa_tunggal = [t for t in nama_toks if len(re.sub(r"[^A-Za-z]", "", t)) >= 2]
    if tanpa_tunggal and tanpa_tunggal != nama_toks:
        varian.append(tanpa_tunggal)
    huruf_toks = [t for t in nama_toks if re.search(r"[A-Za-z]", t)]
    if huruf_toks and sum(t.isupper() for t in huruf_toks) / len(huruf_toks) >= 0.5:
        kapital = [t for t in nama_toks if re.search(r"[A-Za-z]", t) and t.isupper()]
        if kapital and kapital != nama_toks:
            varian.append(kapital)

    for var in varian:
        nama_bagian = " ".join(var).strip(" ,.-_")
        if not (1 <= len(nama_bagian.split()) <= 5):
            continue
        ganti = cari_nama_serupa(nama_bagian, referensi)
        if not ganti:
            continue
        if (
            hanya_jika_berderau
            and not berderau
            and len(_kata_huruf(nama_bagian)) >= len(_kata_huruf(ganti))
        ):
            continue
        sisa = " ".join(sisa_toks)
        isi_baru = f"{ganti} {sisa}".strip() if sisa else ganti
        return f"{indent}{pembungkus}{isi_baru}{pembungkus}{eol}"
    return line


def pulihkan_nama_penandatangan(text: str, referensi: list[str] | None = None) -> str:
    """
    Pulihkan nama penandatangan di area tanda tangan yang rusak OCR menggunakan penyebutan
    bersih dari blok identitas (`diwakili oleh`, `Nama :`), konsensus tanda tangan, atau
    salinan tanda tangan bersih yang muncul lebih awal bila baris terdeteksi berderau.
    """
    if not text:
        return text

    lines = text.splitlines(keepends=True)
    di_area_ttd: list[bool] = []
    in_ttd = 0
    for idx, raw_line in enumerate(lines):
        s = raw_line.strip()
        if _TTD_TRIGGER.search(s):
            in_ttd = 16
            di_area_ttd.append(False)
            continue
        di_jendela = in_ttd > 0
        if in_ttd > 0:
            in_ttd -= 1
        if not s or len(s) > 80 or s.startswith(("<!--", "|", "#")) or _LABEL_FORM_TTD.match(s):
            di_area_ttd.append(False)
            continue
        sebelum_jabatan = False
        if not di_jendela:
            dilihat = 0
            for nxt in lines[idx + 1 : idx + 6]:
                ns = nxt.strip(" \t\r\n_*")
                if not ns:
                    continue
                if len(ns) > 80 or ns.startswith(("<!--", "|", "#")):
                    break
                dilihat += 1
                if _JABATAN_AWAL_TTD.match(ns):
                    sebelum_jabatan = True
                    break
                if dilihat >= 3:
                    break
        di_area_ttd.append(di_jendela or sebelum_jabatan)

    if referensi is not None:
        primer = list(referensi)
    else:
        struct_refs = [n for _, n in kumpulkan_nama_bersih(text)]
        ttd_bersih: list[str] = []
        for raw_line, is_ttd in zip(lines, di_area_ttd):
            if not is_ttd:
                continue
            _, _, nama_toks, _, _ = _pecah_baris_ttd(raw_line)
            if not _ada_derau_stempel(nama_toks):
                calon = _validasi_nama_konteks(" ".join(nama_toks), ascii_only=True)
                if calon and 2 <= len(calon.split()) <= 4:
                    ttd_bersih.append(calon)
        frek = Counter(" ".join(_kata_huruf(x)) for x in ttd_bersih)
        primer = list(struct_refs)
        for calon in ttd_bersih:
            kunci = " ".join(_kata_huruf(calon))
            if frek[kunci] < 2:
                continue
            if not any(
                _kata_huruf(calon) == _kata_huruf(s)
                or _skor_mirip_nama(calon, s) > 0
                or _skor_mirip_nama(s, calon) > 0
                for s in primer
            ):
                primer.append(calon)

    awal_bersih: list[str] = []
    hasil: list[str] = []
    for raw_line, is_ttd in zip(lines, di_area_ttd):
        if not is_ttd:
            hasil.append(raw_line)
            continue
        tetap = pulihkan_baris_penandatangan(raw_line, primer) if primer else raw_line
        if tetap == raw_line and referensi is None and awal_bersih:
            tetap = pulihkan_baris_penandatangan(raw_line, awal_bersih, hanya_jika_berderau=True)
        if tetap == raw_line and referensi is None:
            _, _, nama_toks, _, _ = _pecah_baris_ttd(raw_line)
            if not _ada_derau_stempel(nama_toks):
                calon = _validasi_nama_konteks(" ".join(nama_toks), ascii_only=True)
                if (
                    calon
                    and 2 <= len(calon.split()) <= 4
                    and calon.lower() not in {x.lower() for x in awal_bersih}
                ):
                    awal_bersih.append(calon)
        hasil.append(tetap)

    return "".join(hasil)


# 6. Clean Footer Noise

FOOTER_NOISE_PATTERNS = [
    # Alamat kampus panjang yang bukan konten utama
    r"Main\s+Campus\s+Bangkit\s+Building.*?(?:www\.\S+|\.ac\.id)",
    # URL standalone
    r"^www\.\S+\.\S+$",
    # Nomor telepon panjang standalone
    r"^[t\s:]*[\+]?\d[\d\s\-/\(\)]{15,}$",
]


def clean_footer_noise(text: str) -> str:
    """Menghapus noise footer yang ikut ter-parse tapi bukan konten dokumen sebenarnya."""
    for pattern in FOOTER_NOISE_PATTERNS:
        text = re.sub(pattern, "", text, flags=re.MULTILINE | re.DOTALL | re.IGNORECASE)
    return text


# 7. Fix Number Formatting


def fix_number_formatting(text: str) -> str:
    """
    Normalisasi format angka rupiah & simbol permil agar konsisten.
    - '166.500.000-' → '166.500.000' (hilangkan dash trailing)
    - '1%e (satu permil)' / '1% (satu permil)' → '1‰ (satu permil)'
    """
    text = re.sub(r"(\d{1,3}(?:\.\d{3})+)\s*[-–—](?!\d)", r"\1", text)
    text = re.sub(r"\b(\d+(?:[.,]\d+)?)\s*%[eo°]\b", r"\1‰", text)
    text = re.sub(
        r"\b(\d+(?:[.,]\d+)?)\s*%(?=\s*\([^)]*permil[^)]*\)|\s*permil\b)",
        r"\1‰",
        text,
        flags=re.IGNORECASE,
    )
    return text


# 8. Normalize Whitespace


_INDENT_LIST = re.compile(r"^( +)(?:[-*] |\d{1,3}[.)] )")


def normalize_whitespace(text: str) -> str:
    """Membersihkan whitespace berlebih tanpa menghilangkan struktur markdown."""
    lines = []
    for line in text.split("\n"):
        # Indentasi butir list bersarang ("  - a.") adalah struktur, bukan noise OCR.
        indent = _INDENT_LIST.match(line)
        rapi = re.sub(r"[ \t]+", " ", line).strip()
        lines.append(indent.group(1) + rapi if indent else rapi)
    text = "\n".join(lines)

    # Collapse 3+ newlines berturut-turut menjadi 2
    text = re.sub(r"\n{3,}", "\n\n", text)

    return text.strip()


def strip_invisible_and_control_chars(text: str) -> str:
    """
    Membersihkan karakter tak kasat mata (zero-width unicode, soft hyphen, BOM)
    dan karakter kontrol ASCII berbahaya (terinspirasi dari AI safety filter OpenDataLoader)
    yang rawan merusak tokenisasi LLM atau menyelipkan prompt injection tersembunyi.
    """
    if not text:
        return text
    # Hapus Zero-Width Space (\u200B), ZWNJ (\u200C), ZWJ (\u200D), BOM (\uFEFF), Word Joiner
    # (\u2060), Soft Hyphen (\u00AD)
    text = re.sub(r"[\u200B-\u200D\uFEFF\u2060\u00AD]", "", text)
    # Hapus karakter kontrol ASCII non-printable (kecuali \n, \t, \r)
    text = re.sub(r"[\x00-\x08\x0B\x0C\x0E-\x1F\x7F]", "", text)
    return text


# Master Cleaning Function


def clean_ocr_text(text: str) -> str:
    """
    Master function yang menjalankan seluruh pipeline pembersihan OCR & Formatting Markdown.

    Args:
        text: Raw markdown text dari OCR engine

    Returns:
        Cleaned markdown text siap untuk LLM extraction & human viewing
    """
    if not text:
        return text

    # Step 0: AI Safety & Invisible text filter (OpenDataLoader inspired)
    text = strip_invisible_and_control_chars(text)

    # Step 1: Fix typo karakter OCR
    text = fix_common_ocr_typos(text)

    # Step 2: Fix missing spaces & concatenations
    text = fix_missing_spaces(text)

    # Step 3: Fix uppercase legal entities & compound words
    text = fix_entity_and_legal_spacing(text)

    # Step 4: Normalisasi casing entitas
    text = normalize_entity_casing(text)

    # Step 5: Bersihkan noise stempel / tanda tangan
    text = clean_signature_noise(text)

    # Step 5b: Pulihkan nama penandatangan rusak OCR dari konteks bersih di awal dokumen
    text = pulihkan_nama_penandatangan(text)

    # Step 6: Bersihkan footer noise
    text = clean_footer_noise(text)

    # Step 7: Fix format angka
    text = fix_number_formatting(text)

    # Step 8: Normalize whitespace
    text = normalize_whitespace(text)

    # Step 9: ratakan ulang kolom semua tabel Markdown
    text = reformat_markdown_tables_in_text(text)

    return text


def clean_ocr_line(line_text: str) -> str:
    """
    Versi ringan untuk membersihkan satu baris OCR (per-line cleaning).
    Digunakan di PaddleOCR parser sebelum merge.
    """
    if not line_text:
        return line_text

    line_text = strip_invisible_and_control_chars(line_text)
    line_text = fix_common_ocr_typos(line_text)
    line_text = fix_missing_spaces(line_text)
    line_text = fix_entity_and_legal_spacing(line_text)
    line_text = re.sub(r"\s+", " ", line_text).strip()

    return line_text
