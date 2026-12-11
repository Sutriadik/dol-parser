"""
Open ADE: OCR strip kop surat halaman 1 untuk PDF native bergambar.

Banyak vendor menaruh logo/nama perusahaan di kop surat berbentuk gambar PNG/JPEG pada
halaman pertama PDF native. Karena halaman itu penuh teks digital, Docling berjalan dengan
`do_ocr=False` dan melewatkan gambar kop -- akibatnya nama vendor hilang dan LLM rawan
mengambil nama penerima surat (PT BUT) sebagai vendor. Modul ini hanya men-OCR bagian
atas halaman pertama bila benar-benar ada gambar di area kop tersebut.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from app.logger import logger

_HEADER_OCR: Any = None
_NORM_ALNUM = re.compile(r"[^a-z0-9]+")


def _get_header_ocr():
    """Muat RapidOCR secara lazy agar server FastAPI dan CI ringan tidak terbebani."""
    global _HEADER_OCR
    if _HEADER_OCR is None:
        try:
            from rapidocr import RapidOCR
        except ImportError:
            return None
        _HEADER_OCR = RapidOCR()
    return _HEADER_OCR


def release_header_ocr_memory() -> int:
    """Bebaskan singleton RapidOCR kop surat sebelum tahap ekstraksi LLM."""
    global _HEADER_OCR
    if _HEADER_OCR is None:
        return 0
    _HEADER_OCR = None
    return 1


def _norm_alnum(text: str) -> str:
    return _NORM_ALNUM.sub("", text.lower())


def _extract_txts(ocr_result: Any) -> list[str]:
    if ocr_result is None:
        return []
    if hasattr(ocr_result, "txts") and ocr_result.txts:
        return [str(t) for t in ocr_result.txts]
    if isinstance(ocr_result, tuple) and ocr_result and isinstance(ocr_result[0], list):
        return [str(row[1]) for row in ocr_result[0] if len(row) >= 2]
    return []


def _has_header_image(page: Any, max_y_ratio: float) -> bool:
    limit_y = page.rect.height * max_y_ratio
    for info in page.get_image_info(xrefs=True):
        bbox = info.get("bbox")
        if not bbox or len(bbox) < 4:
            continue
        x0, y0, x1, y1 = bbox[:4]
        if y0 < limit_y and (x1 - x0) >= 20 and (y1 - y0) >= 10:
            return True
    return False


def ekstrak_teks_kop_gambar(
    pdf_path: str, existing_markdown: str = "", *, max_y_ratio: float = 0.28
) -> list[str]:
    """
    Baca teks dari gambar kop di bagian atas halaman 1 PDF, menyaring baris yang sudah ada
    di teks digital dokumen. Mengembalikan list baris unik yang baru ditemukan.
    """
    path = Path(pdf_path)
    if path.suffix.lower() != ".pdf" or not path.exists():
        return []

    try:
        import numpy as np
        import pymupdf
    except ImportError:
        return []

    doc = None
    try:
        doc = pymupdf.open(str(path))
        if len(doc) == 0:
            return []
        page = doc[0]
        if not _has_header_image(page, max_y_ratio):
            return []
        ocr = _get_header_ocr()
        if ocr is None:
            return []
        clip = pymupdf.Rect(0, 0, page.rect.width, page.rect.height * max_y_ratio)
        pix = page.get_pixmap(dpi=200, clip=clip)
        img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
        raw_lines = _extract_txts(ocr(img))
    except Exception as e:
        logger.debug(f"OCR strip kop surat gagal untuk {path.name}: {e}")
        return []
    finally:
        if doc is not None:
            doc.close()

    existing_norm = _norm_alnum(existing_markdown[:2000])
    seen: set[str] = set()
    hasil: list[str] = []
    for raw in raw_lines:
        line = " ".join(raw.split()).strip()
        if len(re.findall(r"[A-Za-z]", line)) < 3:
            continue
        norm = _norm_alnum(line)
        if not norm or norm in seen or (existing_norm and norm in existing_norm):
            continue
        seen.add(norm)
        hasil.append(line)
    return hasil
