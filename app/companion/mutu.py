"""
Gerbang mutu payload companion: pemeriksaan ISI sebelum baris masuk NocoDB.

`dol_schema.validate_payload` menjaga BENTUK (kolom ada, tipe cocok, kolom PM tidak diisi).
Yang tidak ia lihat adalah isi yang secara skema sah tetapi menyesatkan PM. Potret keluaran
23 Okt 2026 menunjukkan tiga hal lolos tanpa tanda: 40 field masuk antrean PM tanpa Alasan
Status, SPH terbitan BUT sendiri tercatat sebagai SPH vendor, dan 4 baris salinan tabel tanpa
harga ikut jadi Rincian SPH. Aturan di sini menangkapnya.

Dua tingkat:

- **tolak**: cacat pengiriman (bug parser atau versi skema beda). `CompanionPusher.plan`
  menolak payload; tidak ada yang dikirim.
- **tanda**: isi yang perlu dilihat PM. Ditulis ke `document.validation_notes` dengan awalan
  `[tanda]`, sehingga tampil di Catatan Validasi -- mesin menandai, PM memutuskan.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from dol_schema import SCHEMA_VERSION

STATUS_ANTREAN_PM = ("perlu_dicek", "bertentangan", "tidak_ada_di_dokumen")
_TABEL_RINCIAN = ("sph_item", "contract_item")
_AMBANG_ANTREAN = 0.5  # porsi field di antrean PM (dari >= 10 field) = dokumen bermutu rendah
_TOLERANSI_RUPIAH = 1000.0


@dataclass(frozen=True)
class Temuan:
    tingkat: str  # tolak | tanda
    tabel: str
    pesan: str

    def __str__(self) -> str:
        return f"[{self.tingkat}] {self.tabel}: {self.pesan}"


def _kata(teks: str | None) -> set[str]:
    return {k for k in re.split(r"[^a-z0-9]+", (teks or "").lower()) if len(k) > 2}


def _mirip(a: str | None, b: str | None) -> bool:
    ka, kb = _kata(a), _kata(b)
    if not ka or not kb:
        return False
    return len(ka & kb) / min(len(ka), len(kb)) >= 0.5


def periksa(payload: dict[str, list[dict[str, Any]]]) -> list[Temuan]:
    """Semua temuan, tolak dan tanda, tanpa mengubah payload."""
    temuan: list[Temuan] = []

    for run in payload.get("extraction_run") or []:
        versi = run.get("schema_version")
        if versi and versi != SCHEMA_VERSION:
            temuan.append(
                Temuan(
                    "tolak",
                    "extraction_run",
                    f"schema_version {versi} != {SCHEMA_VERSION} yang terpasang; payload lama "
                    "tidak boleh dikirim ke base yang baru",
                )
            )

    fields = payload.get("extracted_field") or []
    tanpa_alasan = [
        f["field_path"]
        for f in fields
        if f.get("system_status") in STATUS_ANTREAN_PM and not f.get("status_reason")
    ]
    if tanpa_alasan:
        contoh = ", ".join(tanpa_alasan[:3])
        temuan.append(
            Temuan(
                "tolak",
                "extracted_field",
                f"{len(tanpa_alasan)} field di antrean PM tanpa Alasan Status (mis. {contoh}); "
                "PM tidak tahu apa yang harus dicek -- bug pemeta",
            )
        )
    if fields:
        porsi = sum(1 for f in fields if f.get("system_status") in STATUS_ANTREAN_PM) / len(fields)
        if len(fields) >= 10 and porsi >= _AMBANG_ANTREAN:
            temuan.append(
                Temuan(
                    "tanda",
                    "extracted_field",
                    f"{porsi:.0%} field masuk antrean PM; mutu bacaan rendah, pertimbangkan OCR "
                    "ulang atau periksa PDF sumbernya",
                )
            )

    for sph in payload.get("sph") or []:
        if sph.get("direction") == "keluar_ke_pelanggan":
            temuan.append(
                Temuan(
                    "tanda",
                    "sph",
                    f"SPH terbitan BUT sendiri ({sph.get('vendor_name')}); bukan bahan banding "
                    "harga vendor",
                )
            )

    for tabel in _TABEL_RINCIAN:
        baris = payload.get(tabel) or []
        berharga = [b for b in baris if b.get("unit_price") is not None or b.get("line_total")]
        tanpa_harga = [b for b in baris if b not in berharga]
        dobel = [
            b
            for b in tanpa_harga
            if any(
                b.get("quantity") == h.get("quantity")
                and _mirip(b.get("description"), h.get("description"))
                for h in berharga
            )
        ]
        if dobel:
            nomor = ", ".join(str(b.get("line_no")) for b in dobel[:6])
            temuan.append(
                Temuan(
                    "tanda",
                    tabel,
                    f"{len(dobel)} baris tanpa harga menyerupai baris berharga (no {nomor}); "
                    "kemungkinan salinan tabel (lampiran permintaan) yang ikut terbaca",
                )
            )

    for induk, tabel, kolom_subtotal in (
        ("sph", "sph_item", "subtotal_value"),
        ("contract", "contract_item", "subtotal_value"),
    ):
        kepala = (payload.get(induk) or [{}])[0]
        subtotal = kepala.get(kolom_subtotal)
        rincian = payload.get(tabel) or []
        jumlah = sum(float(b.get("line_total") or 0) for b in rincian)
        if subtotal and rincian and abs(jumlah - float(subtotal)) > _TOLERANSI_RUPIAH:
            temuan.append(
                Temuan(
                    "tanda",
                    tabel,
                    f"jumlah Jumlah Harga rincian ({jumlah:,.0f}) != Subtotal "
                    f"({float(subtotal):,.0f}); ada baris hilang, dobel, atau salah baca",
                )
            )
    return temuan


def penolakan(payload: dict[str, list[dict[str, Any]]]) -> list[Temuan]:
    return [t for t in periksa(payload) if t.tingkat == "tolak"]


def tandai(payload: dict[str, list[dict[str, Any]]]) -> list[Temuan]:
    """Tulis temuan `tanda` ke document.validation_notes (idempoten). Kembalikan temuannya."""
    tanda = [t for t in periksa(payload) if t.tingkat == "tanda"]
    dokumen = payload.get("document") or []
    if tanda and dokumen:
        lama = dokumen[0].get("validation_notes") or ""
        baris = [f"[tanda] {t.pesan}" for t in tanda if f"[tanda] {t.pesan}" not in lama]
        dokumen[0]["validation_notes"] = "\n".join([x for x in [lama, *baris] if x]) or None
    return tanda
