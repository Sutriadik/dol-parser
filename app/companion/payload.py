"""
Open ADE: Satu pintu dari hasil ekstraksi ke payload companion (skema dol_schema).

Dipakai oleh CLI (`scripts/companion.py`) dan API (`app/main.py`), supaya kedua jalur
menghasilkan tabel yang sama.

Hanya kontrak dan SPH yang menghasilkan payload. BAST tidak dibaca dol-parser sama sekali
(ditolak engine): BAST disusun dol-bast-compiler milik Network Engineer.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from app.companion.contract_mapper import map_contract
from app.companion.mutu import penolakan, tandai
from app.companion.sph_mapper import map_sph
from app.logger import logger
from dol_schema import validate_payload

SUPPORTED_TYPES = ("contract", "sph")


class PayloadTidakValid(ValueError):
    """Payload companion gagal validasi skema atau gerbang mutu tingkat `tolak`."""


def payload_note(doc_type: str | None) -> str | None:
    """Alasan sebuah jenis dokumen tidak menghasilkan payload, untuk ditampilkan ke pemanggil."""
    t = (doc_type or "").lower()
    if t in SUPPORTED_TYPES:
        return None
    return f"Jenis dokumen '{t}' belum punya pemeta companion."


def build_companion_payload(
    result: dict[str, Any], source_path: Path | None = None, *, strict: bool = True
) -> dict[str, list[dict[str, Any]]] | None:
    """
    Hasil ekstraksi -> {nama_tabel: [baris, ...]} sesuai dol_schema, atau None bila jenis
    dokumennya belum/tidak dikirim ke NocoDB (lihat `payload_note`).

    `source_path` sebaiknya berkas asli: kunci `document.content_hash` dihitung dari byte
    berkas itu, sama dengan `document_id` yang dibalas ke n8n.
    """
    doc_type = (result.get("document_type") or "").lower()
    src = source_path if source_path and Path(source_path).exists() else None
    if doc_type == "contract":
        payload = map_contract(result, pdf_path=src)
    elif doc_type == "sph":
        payload = map_sph(result, pdf_path=src)
    else:
        return None
    # Gerbang mutu: isi yang sah secara skema tetapi menyesatkan PM ditandai di Catatan
    # Validasi (app/companion/mutu.py); cacat skema atau tingkat `tolak` dihentikan di sini.
    tandai(payload)
    if strict:
        masalah = validate_payload(payload) + [str(t) for t in penolakan(payload)]
        if masalah:
            ringkas = "; ".join(masalah[:5])
            logger.error(f"Payload companion ditolak sebelum dikembalikan: {ringkas}")
            raise PayloadTidakValid(
                "Payload companion tidak lolos validasi/gerbang mutu:\n  "
                + "\n  ".join(masalah[:10])
            )
    return payload
