"""Gerbang mutu payload (app/companion/mutu.py): isi yang sah secara skema tapi menyesatkan PM."""

from app.companion.mutu import penolakan, periksa, tandai
from dol_schema import SCHEMA_VERSION


def _payload():
    return {
        "document": [
            {
                "content_hash": "doc-x",
                "doc_type": "sph",
                "source_filename": "x.pdf",
                "validation_notes": None,
            }
        ],
        "sph": [
            {
                "_document_ref": "doc-x",
                "vendor_name": "PT Vendor Contoh",
                "direction": "masuk_dari_vendor",
                "subtotal_value": 40_000_000,
            }
        ],
        "sph_item": [
            {"line_no": 1, "description": "AAA-1 Lisensi Alfa", "quantity": 30, "line_total": 30e6},
            {"line_no": 2, "description": "BBB-2 Lisensi Beta", "quantity": 5, "line_total": 10e6},
        ],
        "extracted_field": [
            {"field_path": "Nomor SPH", "system_status": "bukti_kuat", "status_reason": None},
            {"field_path": "Perihal", "system_status": "perlu_dicek", "status_reason": "skor 0.6"},
        ],
        "extraction_run": [{"schema_version": SCHEMA_VERSION}],
    }


def test_payload_bersih_tanpa_temuan():
    assert periksa(_payload()) == []


def test_field_antrean_tanpa_alasan_ditolak():
    p = _payload()
    p["extracted_field"][1]["status_reason"] = None
    tolak = penolakan(p)
    assert len(tolak) == 1 and "Alasan Status" in tolak[0].pesan


def test_versi_skema_lama_ditolak():
    p = _payload()
    p["extraction_run"][0]["schema_version"] = "companion-2026.10.1"
    assert any("schema_version" in t.pesan for t in penolakan(p))


def test_sph_terbitan_but_dan_salinan_tanpa_harga_ditandai_di_catatan_validasi():
    p = _payload()
    p["sph"][0].update(
        {"vendor_name": "PT Bhakti Unggul Teknovasi", "direction": "keluar_ke_pelanggan"}
    )
    p["sph_item"] += [
        {"line_no": 3, "description": "Lisensi Alfa", "quantity": 30, "line_total": None},
        {"line_no": 4, "description": "Lisensi Beta", "quantity": 5, "line_total": None},
    ]
    tanda = tandai(p)
    pesan = p["document"][0]["validation_notes"]
    assert all(t.tingkat == "tanda" for t in tanda) and penolakan(p) == []
    assert "[tanda] SPH terbitan BUT" in pesan
    assert "2 baris tanpa harga menyerupai baris berharga (no 3, 4)" in pesan
    # idempoten: menandai dua kali tidak menggandakan baris catatan
    tandai(p)
    assert p["document"][0]["validation_notes"] == pesan


def test_jumlah_rincian_tidak_sama_subtotal_ditandai():
    p = _payload()
    p["sph_item"][1]["line_total"] = 5e6
    assert any("Subtotal" in t.pesan for t in tandai(p))


def test_dokumen_bermutu_rendah_ditandai():
    p = _payload()
    p["extracted_field"] = [
        {"field_path": f"F{i}", "system_status": "perlu_dicek", "status_reason": "x"}
        for i in range(8)
    ] + [
        {"field_path": f"G{i}", "system_status": "bukti_kuat", "status_reason": None}
        for i in range(4)
    ]
    assert any("antrean PM" in t.pesan and t.tingkat == "tanda" for t in periksa(p))
