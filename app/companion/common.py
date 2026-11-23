"""
Open ADE: Alat bersama untuk pemeta companion (kontrak, SPH, BAST).

Sebelumnya tiap pemeta punya salinan sendiri, dan salinan itu sudah berbeda diam-diam:
- identitas dokumen: pemeta memakai sha1 berkas, sementara `document_id` yang dibalas ke n8n
  memakai sha256 -- keduanya tidak pernah cocok, jadi n8n tidak bisa menemukan baris NocoDB
  dari `document_id` yang ia pegang;
- angka: `_num` hanya mengenal format Indonesia ("533,218,400" -> None), padahal
  `parse_id_number` di extractors sudah menangani format Indonesia dan Inggris.
Satu modul, satu perilaku.
"""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path
from typing import Any

from app.config import config
from app.document_ir.adapter import content_hash
from app.extractors.deterministic.dates import (
    parse_angka_kata,  # noqa: F401 (re-export)
    parse_id_date,
)
from app.extractors.deterministic.numbers import parse_id_number

# Status bukti pipeline (app/schemas/evidence.FieldStatus) -> pilihan nilai di dol_schema.
# Kata "verified" sengaja tidak dibawa: sistem hanya memeriksa keberadaan nilai di dokumen.
STATUS_KE_SKEMA = {
    "AUTO_VERIFIED": "bukti_kuat",
    "AUTO_ACCEPTED": "bukti_cukup",
    "REVIEW_REQUIRED": "perlu_dicek",
    "UNSUPPORTED": "tidak_ada_di_dokumen",
    "CONFLICT": "bertentangan",
    "MISSING": "kosong",
}

# Nilai mutu dari mesin pembaca (Docling) -> pilihan nilai "Mutu Pembacaan" di dol_schema.
MUTU_KE_SKEMA = {"poor": "buruk", "fair": "cukup", "good": "baik", "excellent": "sangat_baik"}

# Field yang dibaca LLM tapi sengaja TIDAK disimpan maupun ditampilkan ke PM.
#   NPWP (2026-10-04): tidak dipakai BAST maupun verifikasi PM. Tetap diminta di prompt karena
#   menghapusnya dari prompt terbukti menurunkan akurasi field lain (lenient 0,884 -> 0,858,
#   nilai salah yang lolos 4 -> 8 pada golden yang sama).
FIELD_TIDAK_DISIMPAN = ("NPWP",)


def disimpan(field_path: str) -> bool:
    return field_path.rsplit(".", 1)[-1] not in FIELD_TIDAK_DISIMPAN


# "Jenis Biaya" dari pembaca tabel (app/parsers/table_extractor.jenis_biaya_baris) -> pilihan
# nilai dol_schema. Nilai lain (mis. dari jalur cadangan LLM) dikirim kosong, bukan ditebak.
_JENIS_BIAYA = {"OTC": "otc", "MRC": "mrc", "OTC dan MRC": "otc_dan_mrc"}


def jenis_biaya(v: Any) -> str | None:
    return _JENIS_BIAYA.get(txt(v) or "")


def document_key(result: dict[str, Any], pdf_path: Path | None = None) -> str:
    """
    Kunci anti-dobel `document.content_hash` = `run_info.document_id` = sidik isi berkas.

    Berkas asli lebih dulu (dihitung ulang dari byte-nya); bila tidak ada, `document_id`
    dari pipeline -- yang juga dihitung dari byte berkas yang sama (engine.process_full).
    Tidak ada cadangan lain: kunci yang dikarang dari nama berkas membuat baris kembar.
    """
    if pdf_path and Path(pdf_path).exists():
        return content_hash(pdf_path)
    doc_id = (result.get("run_info") or {}).get("document_id")
    if not doc_id:
        raise ValueError(
            f"{result.get('document_name')}: tidak ada berkas asli maupun run_info.document_id; "
            f"identitas dokumen tidak bisa ditentukan"
        )
    return str(doc_id)


def txt(v: Any) -> str | None:
    if v is None or isinstance(v, (list, dict)):
        return None
    s = str(v).strip()
    return s or None


def num(v: Any) -> float | None:
    if v is None or v == "":
        return None
    return parse_id_number(v)


def iso(d: date | None) -> str | None:
    return d.isoformat() if d else None


def parse_indonesian_date(text: str | None) -> date | None:
    """
    Kembalikan date bila teks bisa dibaca dengan yakin, selain itu None.
    Sengaja konservatif: lebih baik NULL daripada tanggal yang salah tafsir -- teks aslinya
    tetap tersimpan di kolom `*_text` sebagai bukti.
    """
    return parse_id_date(text)


def is_our_org(name: str | None) -> bool:
    """Apakah nama instansi ini perusahaan kita (BUT)? Pola di config.OWN_COMPANY_PATTERNS."""
    if not name:
        return False
    return any(re.search(p, name, re.I) for p in config.OWN_COMPANY_PATTERNS)


def validation_notes(validation: dict[str, Any]) -> str | None:
    """Peringatan validasi -> teks untuk `document.validation_notes` (satu baris per peringatan)."""
    issues = [i for i in (validation or {}).get("issues") or [] if isinstance(i, dict)]
    lines = [f"[{i.get('severity')}] {i.get('message')}" for i in issues if i.get("message")]
    return "\n".join(lines) or None


def document_row(result: dict[str, Any], doc_key: str, doc_type: str) -> dict[str, Any]:
    run = result.get("run_info") or {}
    # Hanya nilai rata-ratanya yang disimpan, tanpa peringatan otomatis. Diukur pada 4 dokumen
    # (10 Okt 2026): satu PDF digital yang teksnya terbaca utuh mendapat "fair"/"poor" karena
    # skor layout-nya rendah, sementara hasil pindai mendapat "good"/"excellent". Peringatan
    # "mutu buruk" akan menjadi alarm palsu, jadi nilainya ditampilkan apa adanya untuk PM.
    mutu = run.get("parse_quality") if isinstance(run.get("parse_quality"), dict) else {}
    return {
        "content_hash": doc_key,
        "doc_type": doc_type,
        "source_filename": result.get("document_name") or "(tanpa nama)",
        "page_count": run.get("page_count") or None,
        "markdown": result.get("markdown") or None,
        "validation_notes": validation_notes(result.get("validation") or {}),
        "parse_quality": MUTU_KE_SKEMA.get(str(mutu.get("rata_rata") or "").lower()),
    }


def alasan_per_field(validation: dict[str, Any] | None) -> dict[str, str]:
    """Pesan validasi yang menyebut field tertentu -> `extracted_field.status_reason`.
    Peringatan tingkat dokumen (fields kosong) tetap di Catatan Validasi saja."""
    alasan: dict[str, list[str]] = {}
    for i in (validation or {}).get("issues") or []:
        if not isinstance(i, dict) or not i.get("message"):
            continue
        for f in i.get("fields") or []:
            alasan.setdefault(str(f), []).append(str(i["message"]))
    return {f: "\n".join(dict.fromkeys(pesan)) for f, pesan in alasan.items()}


def alasan_bawaan(ev: dict[str, Any], status_skema: str) -> str | None:
    """
    Alasan Status bila tidak ada pesan validasi yang menyebut field ini.

    Antrean PM menampilkan `perlu_dicek`, `tidak_ada_di_dokumen`, dan `bertentangan`; dulu
    40 dari 121 field SPH masuk antrean tanpa alasan sama sekali, karena alasan hanya datang
    dari aturan validasi, padahal kebanyakan status ditentukan oleh bukti (skor kecocokan).
    Field berbukti kuat/cukup tidak diberi alasan: kolomnya sengaja kosong supaya yang terisi
    hanya yang perlu dibaca PM.
    """
    issues = [str(i) for i in ev.get("issues") or []]
    if status_skema == "tidak_ada_di_dokumen":
        return "Nilai terisi tetapi tidak ditemukan di teks dokumen; kemungkinan karangan model."
    if status_skema == "kosong":
        return "Model tidak menemukan nilainya di dokumen."
    if status_skema == "bertentangan":
        return "Melanggar aturan konsistensi: " + ", ".join(issues) if issues else None
    if status_skema != "perlu_dicek":
        return None
    if "ocr_kedua_berbeda" in issues:
        return "Bacaan OCR kedua berbeda dari nilai ini."
    if isinstance(ev.get("value"), bool):
        return "Nilai ya/tidak tidak bisa dicocokkan ke teks; periksa pasalnya."
    skor = ev.get("evidence_score")
    jenis = ev.get("match_type")
    if skor is not None and jenis:
        return f"Kecocokan dengan teks hanya {float(skor):.2f} ({jenis}); periksa halamannya."
    if issues:
        return "Peringatan validasi: " + ", ".join(issues)
    return "Bukti lemah; periksa halamannya."


def extracted_field_rows(result: dict[str, Any], doc_key: str) -> list[dict[str, Any]]:
    """Satu baris per field hasil ekstraksi, nama field persis seperti di skema ekstraksi."""
    alasan = alasan_per_field(result.get("validation"))
    rows = []
    for ev in result.get("evidence") or []:
        if not isinstance(ev, dict) or not ev.get("field") or not disimpan(str(ev["field"])):
            continue
        status = str(ev.get("status") or "MISSING").upper()
        status_skema = STATUS_KE_SKEMA.get(status, "perlu_dicek")
        rows.append(
            {
                "_document_ref": doc_key,
                "field_path": str(ev["field"]),
                "ai_value_text": txt(ev.get("value")),
                "evidence_page": ev.get("page"),
                "evidence_quote": txt(ev.get("evidence_text")),
                "evidence_score": ev.get("evidence_score"),
                # Skor gabungan dari app/evidence/locator.py. Untuk mengurutkan antrean PM;
                # tidak menentukan Status Bukti.
                "confidence": ev.get("confidence"),
                "system_status": status_skema,
                "status_reason": alasan.get(str(ev["field"])) or alasan_bawaan(ev, status_skema),
            }
        )
    return rows


def extraction_run_row(result: dict[str, Any], doc_key: str, schema_version: str) -> dict[str, Any]:
    run = result.get("run_info") or {}
    timings = run.get("timings") or {}
    return {
        "_document_ref": doc_key,
        "ocr_engine": run.get("parser_engine"),
        "llm_model": run.get("model"),
        "prompt_version": run.get("prompt_version"),
        "schema_version": schema_version,
        "llm_call_count": run.get("llm_calls"),
        "parse_seconds": timings.get("parse_s"),
        "extract_seconds": timings.get("extract_s"),
        "validation_status": (result.get("validation") or {}).get("status"),
        "started_at": run.get("timestamp"),
    }


def evidence_for(result: dict[str, Any], field: str) -> dict[str, Any] | None:
    return next(
        (
            e
            for e in result.get("evidence") or []
            if isinstance(e, dict) and e.get("field") == field
        ),
        None,
    )
