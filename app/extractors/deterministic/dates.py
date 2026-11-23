"""
Open ADE: Deterministic date parsing untuk teks Indonesia.
"""

import re
from datetime import date

MONTHS_ID = {
    "januari": 1,
    "jan": 1,
    "februari": 2,
    "pebruari": 2,
    "feb": 2,
    "maret": 3,
    "mar": 3,
    "april": 4,
    "apr": 4,
    "mei": 5,
    "may": 5,
    "juni": 6,
    "jun": 6,
    "juli": 7,
    "jul": 7,
    "agustus": 8,
    "agu": 8,
    "agt": 8,
    "aug": 8,
    "september": 9,
    "sep": 9,
    "sept": 9,
    "oktober": 10,
    "okt": 10,
    "oct": 10,
    "november": 11,
    "nov": 11,
    "nopember": 11,
    "desember": 12,
    "des": 12,
    "dec": 12,
    "january": 1,
    "february": 2,
    "march": 3,
    "june": 6,
    "july": 7,
    "august": 8,
    "october": 10,
    "december": 12,
}

_TEXT_DATE = re.compile(r"\b(\d{1,2})\s+([A-Za-z]{3,10})\.?\s+(\d{4})\b")
_ISO_DATE = re.compile(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b")
_NUMERIC_DATE = re.compile(r"\b(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{4})\b")

_BULAN_NAMA = (
    "",
    "Januari",
    "Februari",
    "Maret",
    "April",
    "Mei",
    "Juni",
    "Juli",
    "Agustus",
    "September",
    "Oktober",
    "November",
    "Desember",
)
_SATUAN = {
    "nol": 0,
    "satu": 1,
    "dua": 2,
    "tiga": 3,
    "empat": 4,
    "lima": 5,
    "enam": 6,
    "tujuh": 7,
    "delapan": 8,
    "sembilan": 9,
}
_KATA_BILANGAN = (
    r"(?:nol|satu|dua|tiga|empat|lima|enam|tujuh|delapan|sembilan|"
    r"sepuluh|sebelas|belas|puluh|ratus|seratus|ribu|seribu|se)"
)
_ANGKA_ATAU_KATA = rf"(?:\d{{1,4}}|{_KATA_BILANGAN}(?:[\s-]+{_KATA_BILANGAN})*)"
_SPELLED_DATE = re.compile(
    rf"\btanggal\s+(?P<hari>{_ANGKA_ATAU_KATA})(?:\s*\([^)]{{1,40}}\))?"
    rf"\s+bulan\s+(?P<bulan>[A-Za-z]{{3,12}})"
    rf"\s+tahun\s+(?P<tahun>{_ANGKA_ATAU_KATA})\b",
    re.IGNORECASE,
)


def _safe_date(y: int, m: int, d: int) -> date | None:
    try:
        return date(y, m, d)
    except ValueError:
        return None


def parse_angka_kata(teks: str) -> int | None:
    """
    Bilangan Indonesia berupa kata -> int. Cukup untuk tanggal: hari 1-31, tahun 2000-2099.

    Diperlukan karena sebagian kontrak dan BAST menulis tanggal HANYA dalam kata, tanpa angka
    pembanding dalam kurung ("tanggal Dua Puluh Dua bulan Juni tahun Dua Ribu Dua Puluh Enam").
    Tanpa ini, tanggal dokumen tidak terbaca atau gagal diverifikasi terhadap teks asli.
    """
    kata = [w for w in re.split(r"[\s-]+", teks.lower().strip()) if w]
    if not kata:
        return None
    # Tiga penampung, karena satu penampung tidak cukup: pengali ("puluh") memakai angka
    # SEBELUMNYA, sedangkan sisa kelompok ("dua" pada "dua puluh dua") harus DITAMBAHKAN.
    # Versi pertama hanya punya `sekarang` sehingga "dua puluh dua" terbaca 2, bukan 22.
    total = 0  # kelompok yang sudah ditutup oleh "ribu"
    grup = 0  # kelompok berjalan (< 1000) yang sudah pasti
    sekarang = 0  # satuan yang belum tahu akan dikali apa
    for w in kata:
        if w == "se":  # jaga-jaga bila terpisah spasi
            sekarang = 1
        elif w in _SATUAN:
            sekarang = _SATUAN[w]
        elif w == "sepuluh":
            grup += 10
            sekarang = 0
        elif w == "sebelas":
            grup += 11
            sekarang = 0
        elif w == "belas":  # "tiga belas" = 13
            grup += 10 + sekarang
            sekarang = 0
        elif w == "puluh":  # "dua puluh" = 20, satuan berikutnya ditambahkan
            grup += (sekarang or 1) * 10
            sekarang = 0
        elif w == "ratus":
            grup += (sekarang or 1) * 100
            sekarang = 0
        elif w == "seratus":
            grup += 100
            sekarang = 0
        elif w in ("ribu", "seribu"):
            total += (grup + sekarang or 1) * 1000
            grup = sekarang = 0
        else:
            return None  # kata asing -> jangan menebak
    return (total + grup + sekarang) or None


def format_id_date(d: date) -> str:
    return f"{d.day} {_BULAN_NAMA[d.month]} {d.year}"


def _parse_spelled_match(m: re.Match) -> date | None:
    month = MONTHS_ID.get(m.group("bulan").lower())
    if not month:
        return None
    h_raw, t_raw = m.group("hari").strip(), m.group("tahun").strip()
    hari = int(h_raw) if h_raw.isdigit() else parse_angka_kata(h_raw)
    tahun = int(t_raw) if t_raw.isdigit() else parse_angka_kata(t_raw)
    tahun_valid = tahun is not None and (
        1900 <= tahun <= 2100 if t_raw.isdigit() else 2000 <= tahun <= 2099
    )
    if hari is None or not (1 <= hari <= 31) or not tahun_valid:
        return None
    return _safe_date(tahun, month, hari)


def find_spelled_dates(text: str) -> list[date]:
    """Semua tanggal ejaan kata-kata ('tanggal ... bulan ... tahun ...'), urut kemunculan."""
    if not text:
        return []
    hasil: list[date] = []
    for m in _SPELLED_DATE.finditer(text):
        parsed = _parse_spelled_match(m)
        if parsed:
            hasil.append(parsed)
    return hasil


def find_dates(text: str) -> list[date]:
    """Semua tanggal yang terbaca di teks, urut sesuai kemunculan."""
    if not text:
        return []
    hits: list[tuple[int, int, date]] = []
    for m in _TEXT_DATE.finditer(text):
        month = MONTHS_ID.get(m.group(2).lower())
        if month:
            parsed = _safe_date(int(m.group(3)), month, int(m.group(1)))
            if parsed:
                hits.append((m.start(), m.end(), parsed))
    for m in _ISO_DATE.finditer(text):
        parsed = _safe_date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        if parsed:
            hits.append((m.start(), m.end(), parsed))
    for m in _NUMERIC_DATE.finditer(text):
        parsed = _safe_date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
        if parsed:
            hits.append((m.start(), m.end(), parsed))
    for m in _SPELLED_DATE.finditer(text):
        if any(s < m.end() and m.start() < e for s, e, _ in hits):
            continue
        parsed = _parse_spelled_match(m)
        if parsed:
            hits.append((m.start(), m.end(), parsed))
    hits.sort(key=lambda h: h[0])
    return [d for _, _, d in hits]


def parse_id_date(text: str | None) -> date | None:
    """'2 Juni 2026' / '2026-06-02' / '02/06/2026' -> date(2026, 6, 2)."""
    if not text:
        return None
    dates = find_dates(text)
    return dates[0] if dates else None


def is_pure_date_query(text: str) -> bool:
    t = (text or "").strip()
    return bool(
        (_ISO_DATE.fullmatch(t) or _TEXT_DATE.fullmatch(t) or _NUMERIC_DATE.fullmatch(t))
        and parse_id_date(t) is not None
    )
