"""
Antrian job asinkron untuk pemanggilan dari n8n.

**Kenapa ini ada.** Benchmark di `storage/outputs/bench/_hasil/_ringkasan.json` mencatat
162-313 detik per dokumen (OCR + 2-3 panggilan LLM). Node HTTP Request di n8n punya timeout
default 300 detik, dan proxy di depannya (nginx/Cloudflare) umumnya 60-100 detik. Endpoint
sinkron `/api/v1/process-all` karena itu akan **timeout pada dokumen normal**, bukan pada
kasus ekstrem -- dan n8n akan mengulang kirim, menumpuk antrian pada mesin yang sama.

Pola yang dipakai di sini adalah pola standar untuk kerja panjang:

    n8n  --POST /api/v1/jobs-->  202 {job_id, document_id}   (balas SEKETIKA)
                                        |
                                 worker memproses
                                        |
    n8n  <--POST callback_url---  hasil lengkap + companion_payload
      atau
    n8n  --GET /api/v1/jobs/{id}-->  polling sampai status "done"

`document_id` dikembalikan **di respons pertama**, sebelum dokumen diproses, karena ia
dihitung dari sha256 isi berkas. Jadi n8n bisa langsung memakainya sebagai kunci idempotensi:
mengirim PDF yang sama dua kali menghasilkan `document_id` yang sama, dan push NocoDB-nya
menjadi UPDATE, bukan baris kembar.

**Satu worker, sengaja.** Docling/Ollama lokal tidak lebih cepat bila dipanggil
paralel di satu mesin -- mereka berebut CPU yang sama dan justru saling memperlambat. Antrian
membuat perilaku itu eksplisit dan terukur (`queue_position`), bukan tersembunyi di balik lock
yang membuat n8n menunggu tanpa tahu sedang menunggu apa.

**Ketahanan restart.** Bila `db_path` diisi (default: `storage/jobs.db`), setiap perubahan
status dan hasil job disimpan ke SQLite (mode WAL). Saat server restart, riwayat `done`/`failed`
dimuat kembali sehingga n8n tetap bisa mengambil hasilnya; job yang sedang `queued`/`running`
saat proses mati ditandai `failed` secara eksplisit agar tidak hilang diam-diam.
"""

from __future__ import annotations

import json
import queue
import sqlite3
import threading
import time
import traceback
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.logger import logger

QUEUED = "queued"
RUNNING = "running"
DONE = "done"
FAILED = "failed"


@dataclass
class Job:
    job_id: str
    document_id: str
    filename: str
    doc_type: str
    ocr: str | None
    max_pages: int | None
    callback_url: str | None
    source_path: Path
    status: str = QUEUED
    created_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat(timespec="seconds"))
    started_at: str | None = None
    finished_at: str | None = None
    duration_s: float | None = None
    result: dict[str, Any] | None = None
    error: str | None = None
    callback_status: str | None = None
    push_to_nocodb: bool = False
    nocodb_push: str | None = None  # "ok" / "gagal: <sebab>"; None bila push tidak diminta

    def summary(self) -> dict[str, Any]:
        """Status tanpa hasil. Ini yang dipoll n8n; hasil penuhnya bisa puluhan MB."""
        return {
            "job_id": self.job_id,
            "document_id": self.document_id,
            "filename": self.filename,
            "status": self.status,
            "created_at": self.created_at,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "duration_s": self.duration_s,
            "error": self.error,
            "callback_status": self.callback_status,
            "nocodb_push": self.nocodb_push,
        }


class JobQueue:
    """
    Antrian FIFO dengan satu worker thread.

    `runner` disuntikkan (bukan meng-import engine langsung) supaya modul ini bisa diuji
    tanpa memuat Docling/Ollama, karena memuat keduanya butuh belasan detik dan ratusan MB.
    """

    def __init__(
        self,
        runner: Callable[[Job], dict[str, Any]],
        notifier: Callable[[Job], str] | None = None,
        max_history: int = 200,
        db_path: Path | str | None = None,
    ):
        self._runner = runner
        self._notifier = notifier
        self._max_history = max_history
        self._jobs: dict[str, Job] = {}
        self._order: list[str] = []
        self._q: queue.Queue[str] = queue.Queue()
        self._lock = threading.Lock()
        self._worker: threading.Thread | None = None
        self._db: sqlite3.Connection | None = None
        if db_path:
            self._init_db(Path(db_path))

    # persistensi SQLite (opsional)
    def _init_db(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(path), check_same_thread=False)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS jobs (
                job_id TEXT PRIMARY KEY,
                document_id TEXT NOT NULL,
                filename TEXT NOT NULL,
                doc_type TEXT NOT NULL,
                ocr TEXT,
                max_pages INTEGER,
                callback_url TEXT,
                source_path TEXT NOT NULL,
                status TEXT NOT NULL,
                created_at TEXT NOT NULL,
                started_at TEXT,
                finished_at TEXT,
                duration_s REAL,
                result_json TEXT,
                error TEXT,
                callback_status TEXT,
                push_to_nocodb INTEGER NOT NULL DEFAULT 0,
                nocodb_push TEXT
            )
            """
        )
        conn.commit()
        self._db = conn
        self._load_from_db()

    def _load_from_db(self) -> None:
        assert self._db is not None
        rows = self._db.execute(
            """
            SELECT job_id, document_id, filename, doc_type, ocr, max_pages, callback_url,
                   source_path, status, created_at, started_at, finished_at, duration_s,
                   result_json, error, callback_status, push_to_nocodb, nocodb_push
            FROM jobs
            ORDER BY rowid DESC
            LIMIT ?
            """,
            (self._max_history,),
        ).fetchall()
        now = datetime.now(UTC).isoformat(timespec="seconds")
        terputus = 0
        for row in reversed(rows):
            (
                job_id,
                document_id,
                filename,
                doc_type,
                ocr,
                max_pages,
                callback_url,
                source_path,
                status,
                created_at,
                started_at,
                finished_at,
                duration_s,
                result_json,
                error,
                callback_status,
                push_to_nocodb,
                nocodb_push,
            ) = row
            job = Job(
                job_id=job_id,
                document_id=document_id,
                filename=filename,
                doc_type=doc_type,
                ocr=ocr,
                max_pages=max_pages,
                callback_url=callback_url,
                source_path=Path(source_path),
                status=status,
                created_at=created_at,
                started_at=started_at,
                finished_at=finished_at,
                duration_s=duration_s,
                result=json.loads(result_json) if result_json else None,
                error=error,
                callback_status=callback_status,
                push_to_nocodb=bool(push_to_nocodb),
                nocodb_push=nocodb_push,
            )
            if job.status in (QUEUED, RUNNING):
                # Berkas unggahan sementara dibersihkan saat restart; tandai eksplisit gagal.
                job.status = FAILED
                job.error = "Terputus oleh restart server sebelum selesai. Kirim ulang dokumen."
                job.finished_at = now
                self._persist_locked(job)
                terputus += 1
            self._jobs[job.job_id] = job
            self._order.append(job.job_id)
        if terputus:
            logger.warning(f"{terputus} job yang belum selesai saat restart ditandai gagal.")

    def _persist_locked(self, job: Job) -> None:
        if self._db is None:
            return
        result_json = (
            json.dumps(job.result, ensure_ascii=False, default=str)
            if job.result is not None
            else None
        )
        self._db.execute(
            """
            INSERT INTO jobs (
                job_id, document_id, filename, doc_type, ocr, max_pages, callback_url,
                source_path, status, created_at, started_at, finished_at, duration_s,
                result_json, error, callback_status, push_to_nocodb, nocodb_push
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(job_id) DO UPDATE SET
                document_id=excluded.document_id,
                status=excluded.status,
                started_at=excluded.started_at,
                finished_at=excluded.finished_at,
                duration_s=excluded.duration_s,
                result_json=excluded.result_json,
                error=excluded.error,
                callback_status=excluded.callback_status,
                nocodb_push=excluded.nocodb_push
            """,
            (
                job.job_id,
                job.document_id,
                job.filename,
                job.doc_type,
                job.ocr,
                job.max_pages,
                job.callback_url,
                str(job.source_path),
                job.status,
                job.created_at,
                job.started_at,
                job.finished_at,
                job.duration_s,
                result_json,
                job.error,
                job.callback_status,
                int(job.push_to_nocodb),
                job.nocodb_push,
            ),
        )
        self._db.commit()

    def _delete_db_locked(self, job_id: str) -> None:
        if self._db is None:
            return
        self._db.execute("DELETE FROM jobs WHERE job_id = ?", (job_id,))
        self._db.commit()

    def close(self) -> None:
        with self._lock:
            if self._db is not None:
                self._db.close()
                self._db = None

    # siklus hidup
    def start(self) -> None:
        if self._worker and self._worker.is_alive():
            return
        self._worker = threading.Thread(target=self._loop, name="openade-worker", daemon=True)
        self._worker.start()
        logger.info("Worker antrian job dijalankan (1 dokumen pada satu waktu)")

    def submit(self, job: Job) -> Job:
        with self._lock:
            self._jobs[job.job_id] = job
            self._order.append(job.job_id)
            self._persist_locked(job)
            self._evict_locked()
        self._q.put(job.job_id)
        logger.info(f"Job {job.job_id} masuk antrian ({job.filename}, doc {job.document_id})")
        return job

    def get(self, job_id: str) -> Job | None:
        with self._lock:
            return self._jobs.get(job_id)

    def find_by_document(self, document_id: str) -> list[Job]:
        """Dipakai n8n untuk mengecek apakah berkas ini pernah/sedang diproses."""
        with self._lock:
            return [j for j in self._jobs.values() if j.document_id == document_id]

    def list_jobs(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            ids = self._order[-limit:][::-1]
            return [self._jobs[i].summary() for i in ids if i in self._jobs]

    def stats(self) -> dict[str, Any]:
        with self._lock:
            jobs = list(self._jobs.values())
        return {
            "queued": sum(1 for j in jobs if j.status == QUEUED),
            "running": sum(1 for j in jobs if j.status == RUNNING),
            "done": sum(1 for j in jobs if j.status == DONE),
            "failed": sum(1 for j in jobs if j.status == FAILED),
            "worker_alive": bool(self._worker and self._worker.is_alive()),
        }

    def queue_position(self, job_id: str) -> int | None:
        """Berapa job antre di depannya. Dipakai n8n untuk mengatur jeda polling."""
        with self._lock:
            waiting = [i for i in self._order if i in self._jobs and self._jobs[i].status == QUEUED]
        return waiting.index(job_id) if job_id in waiting else None

    # internal
    def _evict_locked(self) -> None:
        """Buang job lama yang sudah selesai; job antre/berjalan tidak pernah dibuang."""
        while len(self._order) > self._max_history:
            for idx, jid in enumerate(self._order):
                job = self._jobs.get(jid)
                if job is None or job.status in (DONE, FAILED):
                    self._order.pop(idx)
                    self._jobs.pop(jid, None)
                    self._delete_db_locked(jid)
                    break
            else:
                return  # semua masih antre/berjalan, jangan buang apa pun

    def _loop(self) -> None:
        while True:
            job_id = self._q.get()
            job = self.get(job_id)
            if job is None:
                self._q.task_done()
                continue
            t0 = time.time()
            with self._lock:
                job.status = RUNNING
                job.started_at = datetime.now(UTC).isoformat(timespec="seconds")
                self._persist_locked(job)
            try:
                hasil = self._runner(job)
                with self._lock:
                    job.result = hasil
                    job.status = DONE
            except Exception as e:
                # Satu job gagal tidak boleh mematikan worker: job berikutnya harus tetap jalan.
                with self._lock:
                    job.status = FAILED
                    job.error = f"{type(e).__name__}: {e}"
                logger.error(f"Job {job.job_id} gagal: {job.error}\n{traceback.format_exc()}")
            finally:
                with self._lock:
                    job.finished_at = datetime.now(UTC).isoformat(timespec="seconds")
                    job.duration_s = round(time.time() - t0, 2)
                    self._persist_locked(job)
                if job.callback_url and self._notifier:
                    try:
                        status_cb = self._notifier(job)
                    except Exception as e:
                        status_cb = f"gagal: {type(e).__name__}: {e}"
                        logger.error(f"Callback job {job.job_id} gagal: {e}")
                    with self._lock:
                        job.callback_status = status_cb
                        self._persist_locked(job)
                self._q.task_done()
                logger.info(f"Job {job.job_id} {job.status} dalam {job.duration_s}s")


def new_job_id() -> str:
    return f"job-{uuid.uuid4().hex[:12]}"
