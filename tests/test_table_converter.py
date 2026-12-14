"""
Unit tests untuk penyusun tabel Markdown (app/parsers/table_converter.py).
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.parsers.table_converter import rows_to_markdown_table


class TestRowsToMarkdownTable:
    def test_basic(self):
        rows = [["Name", "Age"], ["Alice", "30"], ["Bob", "25"]]
        md = rows_to_markdown_table(rows)
        lines = md.strip().split("\n")
        assert len(lines) == 4  # header + separator + 2 data rows
        assert "Name" in lines[0]
        assert "---" in lines[1]
        assert "Alice" in lines[2]

    def test_uneven_rows(self):
        rows = [["A", "B", "C"], ["1", "2"]]
        md = rows_to_markdown_table(rows)
        lines = md.strip().split("\n")
        # Row 2 should be padded to 3 columns
        assert lines[2].count("|") == 4  # 3 cells = 4 pipes

    def test_single_row_no_header(self):
        rows = [["A", "B"]]
        md = rows_to_markdown_table(rows, has_header=False)
        lines = md.strip().split("\n")
        assert len(lines) == 1  # no separator

    def test_empty_rows(self):
        assert rows_to_markdown_table([]) == ""


def test_ejaan_asli_di_sel_tabel_tidak_dibetulkan():
    from app.parsers.table_converter import _clean_cell_content

    assert _clean_cell_content("Acess Point") == "Acess Point"
    assert (
        _clean_cell_content("Oracle Database Standart Edition 2")
        == "Oracle Database Standart Edition 2"
    )


def test_spesifikasi_sku_tidak_dipecah_titik():
    from app.parsers.table_converter import _clean_cell_content

    for sku in (
        "64GB DDR5 Memory",
        "8SFF Drive Backplane",
        "74PST Cable 0.55m",
        "75W AC Pluggable PSU",
        "10TB Add-on Storage",
        "2U Server Chassis",
        "24Ports Switch",
    ):
        assert _clean_cell_content(sku) == sku

    assert _clean_cell_content("1Penyediaan Fortigate") == "1. Penyediaan Fortigate"
    assert _clean_cell_content("2Cpanel License") == "2. Cpanel License"


def test_sel_nominal_dengan_suffix_rp_rata_kanan():
    from app.parsers.table_converter import _is_numeric_cell

    assert _is_numeric_cell("1,250,000,000.00 Rp")
    assert _is_numeric_cell("150.000.000,00 IDR")
    md = rows_to_markdown_table(
        [["Item", "Total Harga"], ["Server CTO Contoh", "1,250,000,000.00 Rp"]]
    )
    sep_line = md.splitlines()[1]
    assert sep_line.rstrip("|").endswith("---:")
