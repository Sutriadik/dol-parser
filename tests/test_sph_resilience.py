"""Tes regresi untuk ketahanan ekstraksi vendor dan BoQ SPH lintas format."""

from pathlib import Path

import pytest

from app.companion.sph_mapper import map_sph
from app.document_ir.adapter import from_parsed_response
from app.extractors.reconcile import koreksi_vendor_sph_bukan_klien
from app.ingestion.header_ocr import ekstrak_teks_kop_gambar
from app.ingestion.profiler import profile_document
from app.parsers.markdown_refiner import _detect_severe_ocr_corruption
from app.parsers.table_extractor import (
    detect_item_columns,
    extract_items_from_markdown_tables,
    extract_tables_from_markdown,
)
from app.schemas.common import (
    BoundingBox,
    DocumentStructure,
    Grounding,
    LandingAIParsedResponse,
    ParseMetadata,
    StructureItem,
    TextRange,
)
from app.schemas.sph import SPHExtractionSchema, SPHItemDetail, SPHVendorInfo
from app.services.classifier import DocumentClassifier
from app.services.engine import _sisipkan_teks_kop


def test_gabung_kolom_mata_uang_terpisah_untuk_harga_dan_subtotal():
    md = """
| No | Product | Description | Qty | Satuan | Reseller Price | |
|---|---|---|---|---|---|---|
| 1 | Server | H3C UniServer R3950 G6 | 1 | Unit | Rp | 1,151,300,000.00 |
| 2 | Software | H3C CAS Software | 1 | License | Rp | 65,000,000.00 |
"""
    items = extract_items_from_markdown_tables(md, doc_type="sph")
    assert len(items) == 2
    assert items[0]["Harga Satuan"] == 1_151_300_000.0
    assert items[1]["Harga Satuan"] == 65_000_000.0
    assert "Kolom_7" not in (items[0].get("Atribut Tambahan") or {})

    md_puti = """
| ITEM | Spec | Unit Price | Unit Price | Qty | SubTotal Price (IDR) | SubTotal Price (IDR) |
|---|---|---|---|---|---|---|
| RG-RSR77-XA-03 | Main Frame | IDR | 63.100.000 | 1 | IDR | 63.100.000 |
| RG-PA460-RI | 460w AC Power | IDR | 6.310.000 | 2 | IDR | 12.620.000 |
"""
    puti_items = extract_items_from_markdown_tables(md_puti, doc_type="sph")
    assert len(puti_items) == 2
    assert puti_items[0]["Harga Satuan"] == 63_100_000.0
    assert puti_items[0]["Total Harga"] == 63_100_000.0
    assert puti_items[1]["Total Harga"] == 12_620_000.0


def test_lewati_tabel_sdm_mandays_dan_ambil_tabel_biaya_modul():
    md = """
## Tenaga Ahli

| No | Role | Amount | Days |
|---|---|---|---|
| Project Manager | 1 | 66 | 1 |
| System Analyst | 1 | 45 | 2 |

## Biaya - Biaya

| No | Modul | Biaya |
|---|---|---|
| 1 | Modul Administrator Akademik | Rp 199.000.000,00 |
| 2 | Modul TOSS | Rp 99.000.000,00 |
| 3 | Modul Keuangan | Rp 199.000.000,00 |
"""
    items = extract_items_from_markdown_tables(md, doc_type="sph")
    assert len(items) == 3
    assert [i["Nama Barang/Jasa"] for i in items] == [
        "Modul Administrator Akademik",
        "Modul TOSS",
        "Modul Keuangan",
    ]
    assert sum(i["Total Harga"] for i in items) == 497_000_000.0


def test_alias_biaya_per_bulan_terbaca_sebagai_harga_satuan():
    cols = detect_item_columns(
        [
            "No",
            "Uraian Pekerjaan",
            "QTY",
            "Satuan",
            "Periode (bln)",
            "Biaya per Bulan",
            "Biaya Total",
        ]
    )
    assert cols["price"] == ["Biaya per Bulan"]
    assert cols["total"] == ["Biaya Total"]


def test_lewati_baris_ringkasan_quickbooks_di_kolom_qty():
    md = """
| NO | DESCRIPTION | QTY | PRICE/RATE | TAX | AMOUNT |
|---|---|---|---|---|---|
| 1 | RASPBERRY PI 5 8GB | 4 | 2.700.000,00 | PPN | 10.800.000,00 |
| 2 | NVIDIA JETSON ORIN NANO | 2 | 11.750.000,00 | PPN | 23.500.000,00 |
| Kondisi Penawaran : | Kondisi Penawaran : | SUBTOTAL | | | 34.300.000,00 |
| Cara Pembayaran : 2 Minggu | Pengiriman 3-4 Minggu | TAX | | | 3.773.000,00 |
"""
    items = extract_items_from_markdown_tables(md, doc_type="sph")
    assert len(items) == 2
    assert sum(i["Total Harga"] for i in items) == 34_300_000.0


def test_pulihkan_tabel_tergeser_satu_kolom_ke_kiri():
    md = """
| SKU | DESCRIPTION | Price / unit | QTY | SubTotal Price | Remarks |
|---|---|---|---|---|---|
| Ruijie GE | Ruijie GE | Ruijie GE | Ruijie GE | Ruijie GE | Ruijie GE |
| RG-RAP2266 AX3000 Dual band AP | Rp 1.749.000 | 100 | Rp 174.900.000 | Indent | RG-ES209 |
| 9-Port Gigabit Smart Cloud Switch | Rp 1.234.000 | 40 | Rp 49.360.000 | Indent | RG-POE |
| 1-port PoE adapter | Rp 213.000 | 100 | Rp 21.300.000 245.560.000 Rp | Indent | Total |
| | | | | | VAT (11%) |
"""
    items = extract_items_from_markdown_tables(md, doc_type="sph")
    assert len(items) == 3
    assert items[0]["Nama Barang/Jasa"].startswith("RG-RAP2266")
    assert items[0]["Volume / Qty"] == 100.0
    assert items[0]["Harga Satuan"] == 1_749_000.0
    assert items[0]["Total Harga"] == 174_900_000.0
    assert sum(i["Total Harga"] for i in items) == 245_560_000.0


def test_tabel_tergeser_tanpa_kolom_kiri_dibuang_aman():
    md = """
| DESCRIPTION | Price / unit | QTY |
|---|---|---|
| Rp 1.000.000 | 2 | Rp 2.000.000 |
| Rp 500.000 | 3 | Rp 1.500.000 |
"""
    assert extract_items_from_markdown_tables(md, doc_type="sph") == []


def test_sph_item_detail_mengizinkan_satuan_none():
    item = SPHItemDetail.model_validate(
        {
            "No": "1",
            "Nama Barang/Jasa": "Alibaba Cloud Security Center",
            "Volume / Qty": 1,
            "Satuan": None,
            "Harga Satuan": 40_562_100,
            "Total Harga": 40_562_100,
        }
    )
    assert item.satuan is None
    assert extract_tables_from_markdown("| A | B |\n|---|---|\n| 1 | 2 |")


def test_penjaga_vendor_sph_mencegah_but_sebagai_vendor_bila_penerima():
    ext = SPHExtractionSchema(
        Vendor=SPHVendorInfo(**{"Nama Vendor": "PT Bhakti Unggul Teknovasi"}),
        **{
            "Tujuan Surat / Klien": None,
            "Nomor SPH": "2026/REV-SYS/II/UNIB/11",
            "Tanggal SPH": "Friday, 06 Nov 2026",
            "Subtotal": 141_686_300.0,
            "Grand Total": 157_271_793.0,
        },
    )
    md = "Tagihan Kepada : PT Bhakti Unggul Teknovasi\nQuote Reference : 2026/REV-SYS/II/UNIB/11\n"
    koreksi_vendor_sph_bukan_klien(ext, md)
    assert ext.vendor.nama_vendor == ""
    assert ext.tujuan_surat == "PT Bhakti Unggul Teknovasi"

    payload = map_sph(
        {
            "document_name": "uji.pdf",
            "document_type": "sph",
            "data": ext.model_dump(by_alias=True),
            "run_info": {"document_id": "doc-uji-1"},
        }
    )
    assert payload["sph"][0]["vendor_name"] is None
    assert payload["sph"][0]["direction"] is None
    assert payload["sph"][0]["client_name"] == "PT Bhakti Unggul Teknovasi"


def test_penjaga_tidak_menghapus_vendor_jika_but_memang_pengirim():
    ext = SPHExtractionSchema(
        Vendor=SPHVendorInfo(**{"Nama Vendor": "PT Bhakti Unggul Teknovasi"}),
        **{
            "Tujuan Surat / Klien": "Universitas Telkom",
            "Nomor SPH": "001/BUT/2026",
            "Tanggal SPH": "1 Desember 2026",
            "Subtotal": 10_000_000.0,
            "Grand Total": 10_000_000.0,
        },
    )
    md = "PT Bhakti Unggul Teknovasi\nKepada Yth. Universitas Telkom\n"
    koreksi_vendor_sph_bukan_klien(ext, md)
    assert ext.vendor.nama_vendor == "PT Bhakti Unggul Teknovasi"


def test_classifier_mengenali_variasi_judul_sph_nyata():
    clf = DocumentClassifier()
    for sample in (
        "PT Wahana\n## Q U O T A T I O N 0799/WPT/Q/IV/2026\nTo: PT BUT",
        "Tagihan Kepada : PT BUT\nQuote Reference : 2026/REV-SYS/II/UNIB/11\n",
        "Kepada Yth.\nSURAT PENAWARAN PRODUK\nNO : 005/ESA-P/XII/2026",
    ):
        doc_type, conf = clf.classify_fast_rule(sample)
        assert doc_type == "sph" and conf >= 0.90


def test_sisipkan_teks_kop_menjaga_offset_range_dan_blok_ir():
    parsed = LandingAIParsedResponse(
        markdown="Isi dokumen awal",
        metadata=ParseMetadata(job_id="j1", page_count=1, output_markdown_chars=16),
        structure=DocumentStructure(
            children=[
                StructureItem(
                    type="page",
                    id="page-1",
                    grounding=Grounding(
                        page=1,
                        range=TextRange(start=0, end=16),
                        box=BoundingBox(xmin=0.0, ymin=0.0, xmax=1.0, ymax=1.0),
                    ),
                    children=[
                        StructureItem(
                            type="paragraph",
                            id="p1-b0",
                            text="Isi dokumen awal",
                            grounding=Grounding(
                                page=1,
                                range=TextRange(start=0, end=16),
                                box=BoundingBox(xmin=0.1, ymin=0.4, xmax=0.9, ymax=0.5),
                            ),
                        )
                    ],
                )
            ]
        ),
    )
    _sisipkan_teks_kop(parsed, "CV. GRADASI KONSULTAN")
    assert parsed.markdown.startswith("CV. GRADASI KONSULTAN\n\nIsi dokumen awal")
    ir = from_parsed_response(parsed, file_name="test.pdf", document_id="doc-test-kop")
    blok_kop = ir.pages[0].blocks[0]
    assert blok_kop.text == "CV. GRADASI KONSULTAN"
    assert blok_kop.bbox == (0.0, 0.0, 1.0, 0.28)
    blok_lama = ir.pages[0].blocks[1]
    s, e = blok_lama.char_range
    assert parsed.markdown[s:e] == "Isi dokumen awal"


def test_ekstrak_teks_kop_gambar_pdf_nyata():
    pytest.importorskip("rapidocr")
    pdf = Path(
        "/Users/sutriadik24/Downloads/AI Engineering/dol-parser/sample_pdfs/Data Project BUT/"
        "Quotation SPH/"
        "Alibaba Cloud Security Center Quotation for Universitas Bengkulu - BUT.docx.pdf"
    )
    if not pdf.exists():
        pytest.skip("PDF contoh tidak tersedia")
    lines = ekstrak_teks_kop_gambar(str(pdf), "Tagihan Kepada : PT Bhakti Unggul Teknovasi")
    assert any("GRADASI" in line.upper() for line in lines)


def test_profiler_abaikan_halaman_kosong_tanpa_gambar(tmp_path):
    import pymupdf

    pdf = tmp_path / "native_plus_blank.pdf"
    with pymupdf.open() as doc:
        p1 = doc.new_page()
        for i in range(10):
            p1.insert_text((72, 72 + i * 20), f"Quotation PT Contoh Baris {i} Harga Total Rp 100")
        doc.new_page()  # halaman 2 kosong tanpa gambar
        doc.save(pdf)

    prof = profile_document(str(pdf))
    assert prof.kind == "native"
    assert not prof.needs_ocr
    assert prof.ocr_pages == []


def test_markdown_refiner_tidak_terpicu_judul_kapital_berjarak():
    md = "## PT Wahana\n## Q U O T A T I O N 0799/WPT/Q/IV/2026\nJakarta, 23 Apr 2026"
    assert _detect_severe_ocr_corruption(md) is False
    assert _detect_severe_ocr_corruption("pean ean be do ke lo ba") is True


def test_kolom_harga_palsu_berisi_teks_ditolak_agar_fallback_llm():
    md = """
| Price). Item Description | Kolom_2 | Yearly Subscription (Annual. | Kolom_5 |
|---|---|---|---|
| Security Center | Alibaba Cloud Security Center for Server #1 | | |
| : YES 1 | Application Protection Configuration | | |
| | Yearly Subscription | IDR | 40.562.100 |
"""
    assert extract_items_from_markdown_tables(md, doc_type="sph") == []
