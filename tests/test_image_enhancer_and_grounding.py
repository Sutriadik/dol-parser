"""
Skor kecocokan grounding (app/evidence/matcher.calculate_match_confidence).

Tes perbaikan citra (image_enhancer) dibuang Des 2026 bersama jalur PaddleOCR; kodenya ada di
riwayat git (85d7065).
"""

from app.evidence.matcher import calculate_match_confidence

# 2. Smooth Grounding Confidence Scoring Tests


def test_calculate_match_confidence_exact_match():
    score, match_type = calculate_match_confidence(
        query="PT Bhakti Unggul Teknovasi",
        item_text="PT Bhakti Unggul Teknovasi",
        ocr_confidence=0.98,
    )
    assert match_type == "exact_match"
    assert 0.95 <= score <= 0.99


def test_calculate_match_confidence_phrase_containment():
    score, match_type = calculate_match_confidence(
        query="Sewa Router Koneksi Jaringan",
        item_text="Sewa Router Koneksi Jaringan Badan Pendapatan Daerah Prov. Contoh VPN IP Cisco "
        "1941",
        ocr_confidence=0.95,
    )
    assert match_type == "phrase_containment"
    assert 0.85 <= score <= 0.98


def test_calculate_match_confidence_number_matching():
    # Exact Indonesian currency formatted number match
    score, match_type = calculate_match_confidence(
        query="367200000", item_text="Unit/Bulan 900.000 | 367.200.000", ocr_confidence=0.95
    )
    assert match_type == "number_match"
    assert 0.85 <= score <= 0.98


def test_calculate_match_confidence_rejects_single_char_noise():
    # User's reported bug: snippet "E" matching a long category string
    score, match_type = calculate_match_confidence(
        query="B. Sharing knowledge terkait dengan pengelolaan jaringan Intra dan Internet",
        item_text="E",
        ocr_confidence=0.90,
    )
    assert score == 0.0
    assert match_type is None


def test_calculate_match_confidence_semantic_tokens():
    score, match_type = calculate_match_confidence(
        query="MGR PENGADAAN DUKUNGAN BISNIS Gedung Contoh",
        item_text="Kepada Yth. MGR PENGADAAN & DUKUNGAN BISNIS Gedung Contoh Lantai 5 Bandung",
        ocr_confidence=0.95,
    )
    assert match_type in ["phrase_containment", "semantic_token_match"]
    assert score >= 0.75
