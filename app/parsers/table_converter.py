"""
Penyusun tabel Markdown 2D dengan kolom rata, dari baris sel (Docling) atau dari tabel
Markdown yang sudah ada. Pengurai HTML & penyusun dari kotak OCR dibuang Des 2026 bersama
jalur PaddleOCR (riwayat git 85d7065).
"""

import re


def _is_numeric_cell(cell: str) -> bool:
    """Deteksi apakah isi sel adalah angka, nominal mata uang, atau persentase."""
    c = cell.strip()
    if not c:
        return False
    # Bersihkan Rp/IDR/$ di awal atau belakang, spasi, dan persen/dash
    c_clean = re.sub(r"^(?:Rp\.?|IDR|\$)\s*", "", c, flags=re.IGNORECASE)
    c_clean = re.sub(r"\s*(?:Rp\.?|IDR|\$)$", "", c_clean, flags=re.IGNORECASE)
    c_clean = c_clean.rstrip("%-–—").strip()
    # Cocokkan angka integer / float / currency berformat (misal 150.000.000,00 atau 12 atau 11%)
    return bool(re.match(r"^-?\d+(?:[\.,]\d+)*$", c_clean))


def _determine_column_alignment(col_cells: list[str], header_text: str = "") -> str:
    """
    Menentukan alignment LaTeX-style untuk kolom:
    - 'right' (---:) untuk nominal harga, volume, total, persentase
    - 'center' (:---:) untuk No, Satuan, Kode singkat
    - 'left' (:---) untuk deskripsi pekerjaan, nama, alamat, teks narasi
    """
    non_empty = [c for c in col_cells if c.strip()]
    if not non_empty:
        return "left"

    header_lower = header_text.lower().strip()
    if any(
        kw in header_lower
        for kw in [
            "harga",
            "jumlah",
            "total",
            "subtotal",
            "sub total",
            "vol",
            "volume",
            "nilai",
            "tarif",
            "rp",
            "ppn",
            "biaya",
        ]
    ):
        return "right"
    if any(
        kw in header_lower
        for kw in ["no", "no.", "nomor", "sat", "satuan", "unit", "kode", "status"]
    ):
        return "center"

    numeric_count = sum(1 for c in non_empty if _is_numeric_cell(c))
    if numeric_count / len(non_empty) >= 0.7:
        return "right"

    avg_len = sum(len(c) for c in non_empty) / len(non_empty)
    if avg_len <= 4 and all(len(c) <= 6 for c in non_empty):
        return "center"

    return "left"


_SATUAN_TEKNIS_AWAL = {
    "ports",
    "cores",
    "watts",
    "bytes",
    "months",
    "years",
    "slots",
    "channel",
    "channels",
    "meter",
    "meters",
    "hertz",
    "inches",
    "volts",
    "amps",
    "pairs",
    "lines",
}


def _pisah_nomor_menempel(m: re.Match) -> str:
    if m.group(2).lower() in _SATUAN_TEKNIS_AWAL:
        return m.group(0)
    return f"{m.group(1)}. {m.group(2)}"


def _clean_cell_content(cell: str) -> str:
    """Membersihkan isi sel dan meng-escape karakter pipa markdown."""
    c = str(cell).strip()
    c = re.sub(r"\s+", " ", c)
    # Escape pipe char jika tidak di-escape
    c = re.sub(r"(?<!\\)\|", r"\|", c)

    # Pisahkan nomor urut yang menempel di awal kata panjang ('1Penyediaan' -> '1. Penyediaan'),
    # tetapi biarkan SKU / spesifikasi teknis singkat seperti '64GB', '8SFF', '74PST', '75W',
    # '10TB', '2U', atau '24Ports' tetap utuh.
    c = re.sub(r"^(\d{1,2})([A-Z][a-z]{4,})", _pisah_nomor_menempel, c)

    # Perbaiki kata satuan/waktu menempel ke angka: "Paket12" -> "Paket 12"
    c = re.sub(r"\b(Paket|Bulan|Tahun|Hari|Item|pkt|Pkt)(\d+)\b", r"\1 \2", c)

    return c


def rows_to_markdown_table(rows: list[list[str]], has_header: bool = True) -> str:
    """
    Konversi list of rows menjadi Markdown table 2D berformat LaTeX tabular.
    - Kolom diberi padding supaya rata di teks monospace
    - Alignment: Rata kanan untuk angka/nominal, rata kiri untuk deskripsi, rata tengah untuk
      No/Satuan.
    """
    if not rows:
        return ""

    # Filter baris yang benar-benar kosong
    valid_rows = [r for r in rows if any(str(c).strip() for c in r)]
    if not valid_rows:
        return ""

    max_cols = max(len(row) for row in valid_rows)
    if max_cols < 2:
        return ""

    normalized_rows = []
    for row in valid_rows:
        padded = row + [""] * (max_cols - len(row))
        normalized_rows.append([_clean_cell_content(c) for c in padded])

    # Tentukan alignment per kolom
    header_row = normalized_rows[0] if has_header else [""] * max_cols
    col_alignments = []
    for col_idx in range(max_cols):
        col_cells = [r[col_idx] for r in (normalized_rows[1:] if has_header else normalized_rows)]
        align = _determine_column_alignment(
            col_cells, header_row[col_idx] if col_idx < len(header_row) else ""
        )
        col_alignments.append(align)

    # Hitung lebar kolom optimal (minimal 3, maksimal 80 untuk keterbacaan)
    col_widths = []
    for col_idx in range(max_cols):
        max_width = 3
        for row in normalized_rows:
            cell_len = len(row[col_idx]) if col_idx < len(row) else 0
            max_width = max(max_width, cell_len)
        col_widths.append(max(max_width, 4))

    lines = []
    for row_idx, row in enumerate(normalized_rows):
        cells = []
        for col_idx, cell in enumerate(row):
            width = col_widths[col_idx]
            align = col_alignments[col_idx]
            if align == "right":
                cells.append(f" {cell:>{width}} ")
            elif align == "center":
                cells.append(f" {cell:^{width}} ")
            else:
                cells.append(f" {cell:<{width}} ")
        line = "|" + "|".join(cells) + "|"
        lines.append(line)

        if row_idx == 0 and has_header:
            sep_cells = []
            for col_idx, width in enumerate(col_widths):
                align = col_alignments[col_idx]
                dash_len = width + 2
                if align == "right":
                    sep = "-" * (dash_len - 1) + ":"
                elif align == "center":
                    sep = ":" + "-" * (dash_len - 2) + ":"
                else:
                    sep = ":" + "-" * (dash_len - 1)
                sep_cells.append(sep)
            sep_line = "|" + "|".join(sep_cells) + "|"
            lines.append(sep_line)

    return "\n".join(lines)


def parse_markdown_table_to_rows(table_md: str) -> list[list[str]]:
    """Parse teks tabel Markdown yang ada menjadi list of rows."""
    lines = [line.strip() for line in table_md.strip().split("\n") if line.strip()]
    rows = []
    for line in lines:
        if not line.startswith("|") or not line.endswith("|"):
            continue
        # Abaikan separator line |---|---|
        if re.match(r"^\|[\s\-:]+(\|[\s\-:]+)+\|$", line):
            continue
        parts = [c.strip() for c in line[1:-1].split("|")]
        rows.append(parts)
    return rows


def reformat_markdown_tables_in_text(text: str) -> str:
    """
    Mendeteksi semua tabel Markdown dalam teks dokumen dan
    memformat ulang dengan kolom yang rata.
    """
    if not text or "|" not in text:
        return text

    table_pattern = re.compile(r"((?:^[ \t]*\|[^\n]+\|[ \t]*\n)+)", re.MULTILINE)

    def _replace_table(match):
        raw_table = match.group(1)
        rows = parse_markdown_table_to_rows(raw_table)
        if len(rows) >= 2:
            formatted = rows_to_markdown_table(rows, has_header=True)
            if formatted:
                return "\n" + formatted + "\n"
        return raw_table

    return table_pattern.sub(_replace_table, text)
