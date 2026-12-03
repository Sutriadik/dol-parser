"""Tests untuk pelepasan memori parser sebelum tahap ekstraksi LLM."""

import sys
from types import SimpleNamespace

from app.parsers.docling_parser import DoclingParser
from app.parsers.paddle_parser import PaddleOCRParser
from app.schemas.common import (
    DocumentStructure,
    LandingAIParsedResponse,
    ParseMetadata,
)
from app.schemas.evidence import ValidationReport
from app.services import engine as engine_mod
from app.services.engine import OpenADEEngine


def test_docling_release_memory_mengosongkan_cache_converter():
    parser = DoclingParser()
    parser._converters[(True, "rapidocr")] = object()
    parser._converters[(False, "rapidocr")] = object()

    assert parser.release_memory() == 2
    assert parser._converters == {}
    assert parser.release_memory() == 0


def test_paddle_release_memory_mereset_engine_dan_mengabaikan_false(monkeypatch):
    monkeypatch.setattr(PaddleOCRParser, "_ocr_engine", object())
    monkeypatch.setattr(PaddleOCRParser, "_layout_parser", object())

    assert PaddleOCRParser.release_memory() == 2
    assert PaddleOCRParser._ocr_engine is None
    assert PaddleOCRParser._layout_parser is None
    assert PaddleOCRParser.release_memory() == 0

    monkeypatch.setattr(PaddleOCRParser, "_ocr_engine", object())
    monkeypatch.setattr(PaddleOCRParser, "_layout_parser", False)
    assert PaddleOCRParser.release_memory() == 1
    assert PaddleOCRParser._ocr_engine is None
    assert PaddleOCRParser._layout_parser is False


def test_engine_release_parser_memory_aman_tanpa_torch_dan_mock_parsial(monkeypatch):
    monkeypatch.delitem(sys.modules, "torch", raising=False)
    eng = OpenADEEngine()
    parser_docling = DoclingParser()
    parser_docling._converters[(True, "rapidocr")] = object()
    eng._docling = parser_docling
    eng._paddle = SimpleNamespace(parse=lambda *a, **kw: None)  # tidak punya release_memory

    assert eng.release_parser_memory() == 1
    assert "torch" not in sys.modules
    assert parser_docling._converters == {}


def test_engine_release_parser_memory_memanggil_mps_empty_cache_jika_torch_dimuat(monkeypatch):
    dipanggil = []
    fake_torch = SimpleNamespace(
        mps=SimpleNamespace(empty_cache=lambda: dipanggil.append("mps")),
        cuda=SimpleNamespace(
            is_available=lambda: False,
            empty_cache=lambda: dipanggil.append("cuda"),
        ),
        backends=SimpleNamespace(mps=SimpleNamespace(is_available=lambda: True)),
    )
    monkeypatch.setitem(sys.modules, "torch", fake_torch)

    eng = OpenADEEngine()
    parser_docling = DoclingParser()
    parser_docling._converters[(True, "rapidocr")] = object()
    eng._docling = parser_docling

    assert eng.release_parser_memory() == 1
    assert dipanggil == ["mps"]


def test_process_full_memanggil_release_sesuai_flag_config(tmp_path, monkeypatch):
    pdf = tmp_path / "contoh.pdf"
    pdf.write_bytes(b"%PDF-1.4\n%%EOF\n")

    parsed = LandingAIParsedResponse(
        markdown="PT BHAKTI UNGGUL TEKNOVASI " * 10,
        structure=DocumentStructure(type="document", children=[]),
        metadata=ParseMetadata(
            job_id="test-job",
            page_count=1,
            parser_engine="test",
            output_markdown_chars=260,
        ),
    )

    class _DummySchema:
        def model_dump(self, by_alias=True):
            return {}

    urutan = []
    eng = OpenADEEngine()
    monkeypatch.setattr(eng, "profile", lambda *a, **kw: None)
    monkeypatch.setattr(eng, "parse", lambda *a, **kw: parsed)
    monkeypatch.setattr(eng, "release_parser_memory", lambda: urutan.append("release") or 1)
    monkeypatch.setattr(
        eng,
        "extract",
        lambda *a, **kw: (urutan.append("extract"), (_DummySchema(), "contract"))[1],
    )
    monkeypatch.setattr(
        engine_mod,
        "validate_extraction",
        lambda *a, **kw: ValidationReport(status="pass", rule_version="test"),
    )
    monkeypatch.setattr(engine_mod, "note_penandatangan", lambda v, _p: v)
    monkeypatch.setattr(engine_mod, "build_field_evidence", lambda *a, **kw: [])
    monkeypatch.setattr(
        engine_mod,
        "verify_identifiers_second_ocr",
        lambda ev, *a, **kw: (ev, [], {"mesin": None, "diperiksa": 0, "berbeda": 0}),
    )
    monkeypatch.setattr(engine_mod, "note_second_ocr", lambda v, _b: v)
    monkeypatch.setattr(engine_mod, "check_amounts_grounded", lambda v, *a, **kw: v)
    monkeypatch.setattr(engine_mod, "note_duplicate_pages", lambda v, _d: v)
    monkeypatch.setattr(engine_mod, "note_tabel_kosong", lambda v, _m: v)
    monkeypatch.setattr(engine_mod, "note_hidden_text", lambda v, *a, **kw: v)

    monkeypatch.setattr(engine_mod.config, "RELEASE_PARSER_MEMORY_BEFORE_LLM", True)
    eng.process_full(str(pdf), output_dir=str(tmp_path / "out1"))
    assert urutan == ["release", "extract"]

    urutan.clear()
    monkeypatch.setattr(engine_mod.config, "RELEASE_PARSER_MEMORY_BEFORE_LLM", False)
    eng.process_full(str(pdf), output_dir=str(tmp_path / "out2"))
    assert urutan == ["extract"]
