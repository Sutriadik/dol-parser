"""
Open ADE: Pemeta hasil ekstraksi SPH (Surat Penawaran Harga) -> baris tabel companion.

Masukan: isi `*.extract.json` jenis SPH (lihat app/schemas/sph.py untuk nama aliasnya).
Keluaran: {nama_tabel: [baris, ...]} sesuai dol_schema.

SPH adalah dokumen HULU: penawaran dari vendor ke kita. Karena itu `vendor_name` diisi dari
blok Vendor, dan `client_name` dari tujuan surat -- bukan sebaliknya. Tertukar di sini
membuat tabel banding antar-vendor (Bulan 5) membandingkan pihak yang salah.

Kolom `mybhakti_*_ref` sengaja tidak dikirim: diisi n8n, dan mengirim None di sini akan
menghapus isian n8n setiap kali dokumen diproses ulang.
"""

from __future__ import annotations

import re
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

from app.companion.common import (
    document_key,
    document_row,
    extracted_field_rows,
    extraction_run_row,
    is_our_org,
    iso,
    jenis_biaya,
    num,
    parse_indonesian_date,
    txt,
)
from dol_schema import SCHEMA_VERSION


def arah_sph(vendor_name: str | None) -> str | None:
    """SPH terbitan BUT keluar ke pelanggan; selain itu penawaran masuk dari vendor."""
    nama = txt(vendor_name)
    if not nama:
        return None
    return "keluar_ke_pelanggan" if is_our_org(nama) else "masuk_dari_vendor"


def map_sph(
    result: dict[str, Any], pdf_path: Path | None = None
) -> dict[str, list[dict[str, Any]]]:
    """Hasil ekstraksi SPH -> {tabel: [baris]} sesuai dol_schema."""
    data = result.get("data") or {}
    doc_key = document_key(result, pdf_path)

    vendor = data.get("Vendor") or {}
    tanggal_teks = txt(data.get("Tanggal SPH"))
    sph = {
        "_document_ref": doc_key,
        "sph_number": txt(data.get("Nomor SPH")),
        "sph_date_text": tanggal_teks,
        "sph_date": iso(parse_indonesian_date(tanggal_teks)),
        "project_name": txt(data.get("Perihal / Nama Pekerjaan")),
        "client_name": txt(data.get("Tujuan Surat / Klien")),
        "vendor_name": txt(vendor.get("Nama Vendor")),
        "vendor_address_text": txt(vendor.get("Alamat Vendor")),
        "vendor_contact_text": txt(vendor.get("Kontak / Email")),
        "direction": arah_sph(txt(vendor.get("Nama Vendor"))),
        "revision_no": 1,
        "spph_number_ref_text": txt(data.get("Nomor Surat Permintaan Dirujuk")),
        "subtotal_value": num(data.get("Subtotal")),
        "vat_percentage": txt(data.get("Persentase PPN")),
        "vat_value": num(data.get("Nilai PPN")),
        "total_price": num(data.get("Grand Total")),
        "validity_text": txt(data.get("Masa Berlaku Penawaran")),
        "payment_mechanism": txt(data.get("Mekanisme Skema Pembayaran")),
        "currency": "IDR",
    }

    # line_no memakai urutan baca, bukan kolom "No" di dokumen: penomoran cetak kadang
    # berulang atau bergaya "1a/1b", dan itu melanggar UNIQUE (sph_id, line_no).
    items: list[dict[str, Any]] = []
    raw_items = data.get("Daftar Penawaran Harga") or []
    for i, row in enumerate(raw_items if isinstance(raw_items, list) else [], 1):
        if not isinstance(row, dict):
            continue
        desc = txt(row.get("Nama Barang/Jasa"))
        if not desc:
            continue
        items.append(
            {
                "_sph_ref": doc_key,
                "line_no": i,
                "category": txt(row.get("Kategori/Kelompok")),
                "description": desc,
                "specification": txt(row.get("Spesifikasi")),
                "brand": txt(row.get("Brand/Merek")),
                "part_number": txt(row.get("Part Number")),
                "quantity": num(row.get("Volume / Qty")),
                "unit": txt(row.get("Satuan")),
                "period": txt(row.get("Periode/Durasi")),
                "unit_price": num(row.get("Harga Satuan")),
                "line_total": num(row.get("Total Harga")),
                "charge_type": jenis_biaya(row.get("Jenis Biaya")),
                "remarks": txt(row.get("Keterangan")),
            }
        )

    return {
        "document": [document_row(result, doc_key, "sph")],
        "sph": [sph],
        "sph_item": items,
        "extracted_field": extracted_field_rows(result, doc_key),
        "extraction_run": [extraction_run_row(result, doc_key, SCHEMA_VERSION)],
    }


# Saran tautan Rincian SPH -> BoQ Permintaan (Bulan 5, price matching).
# Hanya SARAN: tautan resmi `procurement_item_id` tetap diisi PM. Deterministik, tanpa LLM,
# supaya cepat (dipanggil n8n sinkron) dan bisa diukur. Lebih baik kosong daripada salah.
AMBANG_SARAN = 0.5
_KATA_UMUM = {
    "dan", "untuk", "dengan", "termasuk", "the", "and", "of", "unit", "pcs", "buah", "set",
    "lot", "ls", "paket", "pekerjaan", "pengadaan",
}  # fmt: skip


def _token(*teks: Any) -> set[str]:
    gabung = " ".join(str(t) for t in teks if t)
    kata = re.split(r"[^0-9a-z]+", gabung.lower())
    return {k for k in kata if len(k) >= 2 and k not in _KATA_UMUM}


def _kode(teks: Any) -> str:
    return re.sub(r"[^0-9A-Z]", "", str(teks or "").upper())


def _kode_model(token: set[str]) -> set[str]:
    """Token campuran huruf+angka (200f, ax3000, cat6): biasanya tipe/model barang."""
    return {t for t in token if re.search(r"\d", t) and re.search(r"[a-z]", t) and len(t) >= 3}


def _skor_tautan(
    baris: dict[str, Any], minta: dict[str, Any], kode_unik: set[str]
) -> tuple[float, list[str]]:
    t_sph = _token(baris.get("description"), baris.get("specification"), baris.get("part_number"))
    t_minta = _token(minta.get("item_name"), minta.get("specification"))
    if not t_sph or not t_minta:
        return 0.0, []
    alasan: list[str] = []
    dice = 2 * len(t_sph & t_minta) / (len(t_sph) + len(t_minta))
    urut = SequenceMatcher(
        None, " ".join(sorted(t_sph)), " ".join(sorted(t_minta)), autojunk=False
    ).ratio()
    skor = max(dice, urut)
    if skor >= 0.3:
        alasan.append(f"uraian {round(skor * 100)}% mirip")

    pn = _kode(baris.get("part_number"))
    if len(pn) >= 4 and pn in _kode(f"{minta.get('item_name')} {minta.get('specification')}"):
        skor = max(skor, 0.9)
        alasan.insert(0, "part number sama")
    # Kode model hanya dihitung bila menunjuk SATU barang permintaan: "cat6" di kabel dan
    # patch cord bukan pembeda, dan memakainya akan menyarankan barang yang salah.
    kode = sorted(_kode_model(t_sph) & _kode_model(t_minta) & kode_unik)
    if kode:
        skor = max(skor, 0.7)
        alasan.insert(0, f"kode {', '.join(k.upper() for k in kode)} sama")

    merek = _token(baris.get("brand"))
    if merek and merek & t_minta:
        skor += 0.1
        alasan.append("merek sama")
    if txt(baris.get("unit")) and txt(baris.get("unit")) == txt(minta.get("unit")):
        skor += 0.05  # pemecah seri, tidak cukup sendirian
    return min(round(skor, 2), 1.0), alasan


def sarankan_tautan(
    baris_sph: list[dict[str, Any]], baris_permintaan: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """
    Untuk setiap baris SPH: BoQ Permintaan mana yang paling mungkin ditawar baris itu.

    `baris_permintaan` memakai nama teknis dol-schema plus `Id` NocoDB. Penugasan satu-ke-satu
    dari skor tertinggi; baris tanpa kandidat >= AMBANG_SARAN mendapat saran kosong (None),
    yang juga menghapus saran lama yang sudah tidak berlaku.
    """
    hitung: dict[str, int] = {}
    for m in baris_permintaan:
        for k in _kode_model(_token(m.get("item_name"), m.get("specification"))):
            hitung[k] = hitung.get(k, 0) + 1
    kode_unik = {k for k, n in hitung.items() if n == 1}

    kandidat = []
    for b in baris_sph:
        for m in baris_permintaan:
            skor, alasan = _skor_tautan(b, m, kode_unik)
            if skor >= AMBANG_SARAN:
                kandidat.append((skor, b["line_no"], m, alasan))
    kandidat.sort(key=lambda k: (-k[0], k[1], k[2].get("line_no") or 0))

    pilih: dict[int, tuple[float, dict[str, Any], list[str]]] = {}
    terpakai: set[Any] = set()
    for skor, line_no, m, alasan in kandidat:
        if line_no in pilih or m["Id"] in terpakai:
            continue
        pilih[line_no] = (skor, m, alasan)
        terpakai.add(m["Id"])

    keluar = []
    for b in baris_sph:
        skor, m, alasan = pilih.get(b["line_no"], (None, None, []))
        keluar.append(
            {
                "line_no": b["line_no"],
                "suggested_procurement_item_id": m["Id"] if m else None,
                "suggestion_label": f"No {m.get('line_no')} · {m.get('item_name')}" if m else None,
                "suggestion_score": skor,
                "suggestion_reason": "; ".join(alasan) if m else None,
            }
        )
    return keluar
