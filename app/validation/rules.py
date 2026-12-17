"""
Rule & cross-field validation (Plan §15).

Pydantic hanya menjamin tipe/struktur. Modul ini memeriksa apakah nilainya masuk akal
secara bisnis: total = subtotal + PPN, terbilang = total, jumlah item = subtotal, dst.
Semua rule deterministik, tanpa LLM.
"""

import re
from collections.abc import Callable
from typing import Any

from app.extractors.deterministic.dates import find_dates, parse_id_date
from app.extractors.deterministic.numbers import (
    TARIF_PPN_UMUM,
    amounts_equal,
    parse_id_number,
    terbilang_to_number,
)
from app.parsers.table_extractor import is_markdown_table_separator, parse_markdown_table_row
from app.schemas.evidence import Severity, ValidationIssue, ValidationReport

RULE_VERSION = "rules-2026.12.1"
# Toleransi absolut untuk selisih pembulatan PPN/harga satuan. Toleransi relatif (0.5%) sempat
# dicoba tapi meloloskan terbilang yang salah ~Rp824 ribu pada nilai kontrak Rp174 juta.
ROUNDING_TOLERANCE = 1000.0


def _num(value: Any) -> float | None:
    parsed = parse_id_number(value)
    return parsed if parsed not in (None, 0.0) else None


def _close(a: float | None, b: float | None, tolerance: float = ROUNDING_TOLERANCE) -> bool:
    if a is None or b is None:
        return False
    return amounts_equal(a, b, tolerance=tolerance)


def _percent(value: Any) -> float | None:
    match = re.search(r"(\d+(?:[.,]\d+)?)\s*%", str(value or ""))
    return float(match.group(1).replace(",", ".")) / 100 if match else None


class _Checker:
    def __init__(self) -> None:
        self.issues: list[ValidationIssue] = []
        self.checked: list[str] = []

    def rule(self, name: str) -> None:
        self.checked.append(name)

    def add(
        self,
        rule: str,
        severity: Severity,
        fields: list[str],
        message: str,
        expected: Any = None,
        actual: Any = None,
    ) -> None:
        self.issues.append(
            ValidationIssue(
                rule=rule,
                severity=severity,
                fields=fields,
                message=message,
                expected=expected,
                actual=actual,
            )
        )

    def report(self) -> ValidationReport:
        if any(i.severity == Severity.ERROR for i in self.issues):
            status = "fail"
        elif self.issues:
            status = "warn"
        else:
            status = "pass"
        return ValidationReport(
            status=status, rule_version=RULE_VERSION, checked_rules=self.checked, issues=self.issues
        )


def _check_totals(
    c: _Checker,
    subtotal_key: str,
    ppn_key: str,
    total_key: str,
    rate_key: str,
    data: dict[str, Any],
) -> None:
    subtotal, ppn, total = (
        _num(data.get(subtotal_key)),
        _num(data.get(ppn_key)),
        _num(data.get(total_key)),
    )

    c.rule("total_equals_subtotal_plus_ppn")
    if subtotal and total:
        expected_total = subtotal + (ppn or 0.0)
        if not _close(expected_total, total):
            c.add(
                "total_equals_subtotal_plus_ppn",
                Severity.ERROR,
                [subtotal_key, ppn_key, total_key],
                f"{subtotal_key} + {ppn_key} tidak sama dengan {total_key}",
                expected=expected_total,
                actual=total,
            )
        if total < subtotal:
            c.add(
                "total_not_below_subtotal",
                Severity.ERROR,
                [subtotal_key, total_key],
                f"{total_key} lebih kecil dari {subtotal_key}",
                expected=f">= {subtotal}",
                actual=total,
            )

    c.rule("ppn_matches_rate")
    rate = _percent(data.get(rate_key))
    if subtotal and ppn and rate:
        # PPN 12% dengan DPP nilai lain (11/12) menghasilkan tarif efektif 11%.
        candidates = [subtotal * rate, subtotal * rate * 11 / 12]
        if not any(_close(ppn, cand) for cand in candidates):
            c.add(
                "ppn_matches_rate",
                Severity.WARNING,
                [ppn_key, rate_key],
                f"{ppn_key} tidak sesuai tarif {data.get(rate_key)} dari {subtotal_key}",
                expected=round(candidates[0], 2),
                actual=ppn,
            )


def _check_items(
    c: _Checker,
    items_key: str,
    qty_key: str,
    price_key: str,
    line_total_key: str,
    subtotal_key: str,
    total_key: str,
    data: dict[str, Any],
) -> None:
    items = data.get(items_key) or []
    c.rule("item_line_total")
    line_sum = 0.0
    all_lines_have_total = bool(items)
    for idx, item in enumerate(items):
        # Jumlah 0 tetap jumlah (item gratis); hanya jumlah yang kosong yang membatalkan
        # pemeriksaan total. Dulu satu item "Free" melewatkan pemeriksaan seluruh tabel.
        qty, price, line_total = (
            _num(item.get(qty_key)),
            _num(item.get(price_key)),
            parse_id_number(item.get(line_total_key)),
        )
        if line_total is None:
            all_lines_have_total = False
            continue
        line_sum += line_total
        if qty and price:
            periode = (
                _num(re.sub(r"[^\d.,]", "", str(item.get("Periode/Durasi") or "")))
                if item.get("Periode/Durasi")
                else None
            )
            candidates = [qty * price] + ([qty * price * periode] if periode else [])
            extra = item.get("Atribut Tambahan") or {}
            for extra_value in extra.values():
                multiplier = _num(extra_value)
                if multiplier and multiplier < 10_000:
                    candidates.append(qty * price * multiplier)
            if not any(_close(line_total, cand) for cand in candidates):
                base = f"{items_key}[{idx}]"
                c.add(
                    "item_line_total",
                    Severity.WARNING,
                    [f"{base}.{qty_key}", f"{base}.{price_key}", f"{base}.{line_total_key}"],
                    f"Item {idx + 1}: volume x harga satuan tidak sama dengan jumlah harga",
                    expected=round(qty * price, 2),
                    actual=line_total,
                )

    c.rule("items_sum_matches_subtotal")
    subtotal, total = _num(data.get(subtotal_key)), _num(data.get(total_key))
    c.rule("has_items")
    if not items and (subtotal or total):
        c.add(
            "has_items",
            Severity.WARNING,
            [items_key],
            "Dokumen memiliki nilai nominal tetapi daftar item kosong -- "
            "periksa tabel rincian barang/pekerjaan di PDF",
            expected=">= 1 item",
            actual=0,
        )
    # Bila subtotal tidak tertulis, total yang sudah termasuk PPN juga sah sebagai acuan.
    termasuk_ppn = not subtotal and any(_close(line_sum * (1 + t), total) for t in TARIF_PPN_UMUM)
    if (
        all_lines_have_total
        and line_sum
        and (subtotal or total)
        and not (_close(line_sum, subtotal) or _close(line_sum, total) or termasuk_ppn)
    ):
        # Setiap harga & jumlah item disebut satu per satu: status bukti dicocokkan per nama
        # field persis, jadi peringatan atas nama "List Item/Barang" saja membiarkan harga item
        # tetap bukti_kuat. Kasus nyata: harga item kedua tersalin dari item pertama.
        per_item = [
            f"{items_key}[{i}].{key}"
            for i in range(len(items))
            for key in (price_key, line_total_key)
        ]
        c.add(
            "items_sum_matches_subtotal",
            Severity.WARNING,
            [items_key, *per_item, subtotal_key],
            "Jumlah harga seluruh item tidak sama dengan subtotal maupun total",
            expected=subtotal,
            actual=line_sum,
        )


def _check_terbilang(
    c: _Checker, terbilang_key: str, amount_keys: list[str], data: dict[str, Any]
) -> None:
    c.rule("terbilang_matches_amount")
    words = data.get(terbilang_key)
    if not words:
        return
    spelled = terbilang_to_number(words)
    amounts = [(k, _num(data.get(k))) for k in amount_keys]
    amounts = [(k, v) for k, v in amounts if v]
    if spelled is None:
        c.add(
            "terbilang_unparseable",
            Severity.WARNING,
            [terbilang_key],
            "Kalimat terbilang tidak dapat dibaca sebagai angka -- periksa terhadap PDF asli",
            actual=str(words)[:120],
        )
        return
    if not amounts:
        return
    if not any(_close(float(spelled), v, tolerance=1.0) for _, v in amounts):
        c.add(
            "terbilang_matches_amount",
            Severity.ERROR,
            [terbilang_key, *(k for k, _ in amounts)],
            "Jumlah terbilang tidak sama dengan nominal",
            expected=amounts[0][1],
            actual=spelled,
        )


def _check_required(c: _Checker, keys: list[str], data: dict[str, Any]) -> None:
    c.rule("required_fields")
    for key in keys:
        node: Any = data
        for part in key.split("."):
            node = node.get(part) if isinstance(node, dict) else None
        if node is None or (isinstance(node, str) and not node.strip()):
            c.add("required_fields", Severity.WARNING, [key], f"Field wajib '{key}' kosong")


def _check_date_range(c: _Checker, key: str, data: dict[str, Any]) -> None:
    c.rule("date_range_order")
    dates = find_dates(str(data.get(key) or ""))
    if len(dates) >= 2 and dates[1] < dates[0]:
        c.add(
            "date_range_order",
            Severity.ERROR,
            [key],
            "Tanggal selesai lebih awal dari tanggal mulai",
            expected=f">= {dates[0]}",
            actual=str(dates[1]),
        )


def _check_parties_distinct(
    c: _Checker, data: dict[str, Any], p1_key: str = "Pihak Pertama", p2_key: str = "Pihak Kedua"
) -> None:
    c.rule("parties_distinct")
    p1, p2 = data.get(p1_key) or {}, data.get(p2_key) or {}
    for key in ("Nama Perusahaan", "Alamat"):
        v1, v2 = (p1.get(key) or "").strip().lower(), (p2.get(key) or "").strip().lower()
        if v1 and v1 == v2:
            c.add(
                "parties_distinct",
                Severity.ERROR,
                [f"{p1_key}.{key}", f"{p2_key}.{key}"],
                f"{key} {p1_key} dan {p2_key} identik (kemungkinan tertukar/tersalin)",
            )
    # Wakil yang sama untuk dua pihak. Kasus nyata: blok tanda tangan dua kolom diratakan OCR dan
    # LLM memasang penandatangan Pihak Kedua (namanya rusak, "BUDIA" untuk "Budi ...") ke Pihak
    # Pertama. Nama tidak pernah identik karena salah baca, jadi dibandingkan kemiripan kata
    # pertamanya, dan hanya bila jabatannya juga sama (dua direktur berbeda itu wajar).
    r1, r2 = (
        (p1.get("Nama Representative") or "").strip(),
        (p2.get("Nama Representative") or "").strip(),
    )
    j1, j2 = (p1.get("Jabatan") or "").strip().lower(), (p2.get("Jabatan") or "").strip().lower()
    if r1 and r2 and j1 and j1 == j2 and _nama_mirip(r1, r2):
        c.add(
            "parties_distinct",
            Severity.WARNING,
            [
                f"{p1_key}.Nama Representative",
                f"{p1_key}.Jabatan",
                f"{p2_key}.Nama Representative",
                f"{p2_key}.Jabatan",
            ],
            f"Wakil {p1_key} dan {p2_key} tampak orang yang sama ({r1} / {r2}, jabatan "
            f"{j1}). Cek blok tanda tangan: penandatangan kedua pihak mungkin tertukar.",
        )


def _nama_mirip(a: str, b: str) -> bool:
    from difflib import SequenceMatcher

    k1, k2 = a.lower().split()[0], b.lower().split()[0]
    return (
        SequenceMatcher(None, k1, k2).ratio() >= 0.8
        or a.lower() in b.lower()
        or b.lower() in a.lower()
    )


def _check_field_date_order(
    c: _Checker, rule: str, earlier_key: str, later_key: str, data: dict[str, Any]
) -> None:
    c.rule(rule)
    earlier, later = (
        parse_id_date(str(data.get(earlier_key) or "")),
        parse_id_date(str(data.get(later_key) or "")),
    )
    if earlier and later and later < earlier:
        c.add(
            rule,
            Severity.ERROR,
            [earlier_key, later_key],
            f"{later_key} ({later}) lebih awal dari {earlier_key} ({earlier})",
            expected=f">= {earlier}",
            actual=str(later),
        )


def validate_contract(data: dict[str, Any]) -> ValidationReport:
    c = _Checker()
    _check_required(
        c,
        [
            "Nomor Kontrak Kerja",
            "Nama Pekerjaan",
            "Pihak Pertama.Nama Perusahaan",
            "Pihak Kedua.Nama Perusahaan",
        ],
        data,
    )
    _check_totals(c, "sub total", "Total PPN", "Total Harga Pekerjaan", "persentase ppn", data)
    _check_items(
        c,
        "List Item/Barang",
        "volume",
        "Harga Satuan",
        "Jumlah Harga",
        "sub total",
        "Total Harga Pekerjaan",
        data,
    )
    _check_terbilang(c, "Jumlah Terbilang", ["Total Harga Pekerjaan", "sub total"], data)
    _check_date_range(c, "Jangka Waktu", data)
    _check_parties_distinct(c, data)
    return c.report()


def _check_sph_vendor_distinct(c: _Checker, data: dict[str, Any]) -> None:
    c.rule("sph_vendor_distinct_from_client")
    vendor = ((data.get("Vendor") or {}).get("Nama Vendor") or "").strip().lower()
    klien = (data.get("Tujuan Surat / Klien") or "").strip().lower()
    if vendor and klien and vendor == klien:
        c.add(
            "sph_vendor_distinct_from_client",
            Severity.WARNING,
            ["Vendor.Nama Vendor", "Tujuan Surat / Klien"],
            "Nama Vendor dan Tujuan Surat / Klien identik -- periksa pihak pengirim & penerima SPH",
        )


def validate_sph(data: dict[str, Any]) -> ValidationReport:
    c = _Checker()
    _check_required(c, ["Nomor SPH", "Vendor.Nama Vendor"], data)
    _check_totals(c, "Subtotal", "Nilai PPN", "Grand Total", "Persentase PPN", data)
    _check_items(
        c,
        "Daftar Penawaran Harga",
        "Volume / Qty",
        "Harga Satuan",
        "Total Harga",
        "Subtotal",
        "Grand Total",
        data,
    )
    _check_terbilang(c, "Jumlah Terbilang", ["Grand Total", "Subtotal"], data)
    _check_field_date_order(
        c, "sph_valid_after_date", "Tanggal SPH", "Berlaku Sampai Tanggal", data
    )
    _check_field_date_order(
        c, "sph_after_spph_date", "Tanggal Surat Permintaan Dirujuk", "Tanggal SPH", data
    )
    _check_sph_vendor_distinct(c, data)
    return c.report()


# Nominal uang yang menentukan tagihan. Nilainya harus bisa ditunjukkan di dokumen.
AMOUNT_FIELDS: dict[str, list[str]] = {
    "contract": ["sub total", "Total PPN", "Total Harga Pekerjaan"],
    "sph": ["Subtotal", "Nilai PPN", "Grand Total"],
}


def check_amounts_grounded(
    report: ValidationReport, doc_type: str, evidence: list[Any]
) -> ValidationReport:
    """
    Rule lanjutan yang baru bisa dijalankan SETELAH grounding: nominal uang yang tidak
    ditemukan di dokumen (status UNSUPPORTED) tidak boleh ikut lolos sebagai `pass`.

    Cek aritmetika saja buta terhadap angka yang dikarang secara konsisten: SPH PT Vendor A
    pernah lolos `pass` dengan PPN dan Grand Total hasil hitung ulang (subtotal x tarif),
    padahal keduanya tidak tertulis di dokumen dan grounding sudah menandainya UNSUPPORTED.
    """
    c = _Checker()
    c.issues, c.checked = list(report.issues), list(report.checked_rules)
    c.rule("amounts_grounded")
    fields = set(AMOUNT_FIELDS.get(doc_type, []))
    for ev in evidence:
        if ev.field in fields and getattr(ev.status, "value", ev.status) == "UNSUPPORTED":
            c.add(
                "amounts_grounded",
                Severity.WARNING,
                [ev.field],
                f"Nominal '{ev.field}' tidak ditemukan di dokumen -- periksa terhadap PDF asli",
                actual=ev.value,
            )
    return c.report()


def note_duplicate_pages(report: ValidationReport, duplicate_pages: list[int]) -> ValidationReport:
    """
    Beri tahu PM bila berkas berisi salinan ganda yang tidak ikut diekstrak.

    Membuang halaman diam-diam berbahaya: kalau salinan kedua ternyata berbeda (mis. revisi
    harga), PM harus tahu bahwa halaman itu tidak dibaca AI.
    """
    c = _Checker()
    c.issues, c.checked = list(report.issues), list(report.checked_rules)
    c.rule("duplicate_copy")
    if duplicate_pages:
        c.add(
            "duplicate_copy",
            Severity.WARNING,
            [],
            f"Berkas berisi salinan ganda: halaman {duplicate_pages[0]}-{duplicate_pages[-1]} "
            f"mengulang halaman sebelumnya dan tidak ikut diekstrak. Pastikan isinya memang "
            f"sama (bukan revisi).",
            actual=duplicate_pages,
        )
    return c.report()


# Judul kolom khas tabel rincian/BoQ. Dua kecocokan cukup: tabel tata letak (kolom tanda
# tangan, kop) tidak punya satu pun.
_KOLOM_RINCIAN = re.compile(
    r"harga|jumlah|qty|volume|\bvol\b|satuan|uraian|deskripsi|layanan|barang|item", re.I
)


def note_tabel_kosong(report: ValidationReport, markdown_text: str) -> ValidationReport:
    """
    Beri tahu PM bila tabel rincian hanya terbaca judul kolomnya.

    Kasus nyata (lampiran nota pesanan scan): pembaca tabel mengeluarkan baris judul dan
    pemisah tanpa satu pun baris isi. Rincian tersimpan 0 item dan tidak ada tanda apa pun,
    sehingga PM bisa mengira kontraknya memang tanpa rincian. Salinan ganda tabel yang sama
    digabung menjadi satu catatan.
    """
    baris = markdown_text.splitlines()
    temuan: dict[str, list[int]] = {}
    halaman = 1
    for i, teks in enumerate(baris):
        if "<!-- PAGE BREAK -->" in teks:
            halaman += 1
            continue
        mulai_tabel = (
            teks.strip().startswith("|")
            and i + 1 < len(baris)
            and is_markdown_table_separator(baris[i + 1])
            and not (i > 0 and baris[i - 1].strip().startswith("|"))
        )
        if not mulai_tabel:
            continue
        j, berisi = i + 2, False
        while j < len(baris) and baris[j].strip().startswith("|"):
            berisi = berisi or any(c.strip() for c in parse_markdown_table_row(baris[j]))
            j += 1
        judul = [k.strip() for k in parse_markdown_table_row(teks) if k.strip()]
        if not berisi and sum(bool(_KOLOM_RINCIAN.search(k)) for k in judul) >= 2:
            temuan.setdefault(" | ".join(judul), []).append(halaman)

    c = _Checker()
    c.issues, c.checked = list(report.issues), list(report.checked_rules)
    c.rule("tabel_kosong")
    for judul, hal in temuan.items():
        c.add(
            "tabel_kosong",
            Severity.WARNING,
            [],
            f"Tabel di halaman {', '.join(map(str, hal))} hanya terbaca judul kolomnya "
            f"({judul}); isinya tidak terbaca. Rincian item bisa kurang: periksa tabel ini di "
            "PDF.",
            actual=hal,
        )
    return c.report()


def note_hidden_text(
    report: ValidationReport, hidden: list[dict[str, Any]], dibuang: bool
) -> ValidationReport:
    """
    Beri tahu PM bila PDF memuat teks yang tidak terlihat di halaman.

    Kasus nyata: SPH vendor dengan baris PPN dan total yang ditimpa kotak putih. Tanpa
    peringatan ini PM melihat "Total Harga" di PDF, sementara sistem mengisi Grand Total
    dengan angka dari baris yang tidak tampak.
    """
    c = _Checker()
    c.issues, c.checked = list(report.issues), list(report.checked_rules)
    c.rule("teks_tersembunyi")
    if hidden:
        halaman = sorted({h["page"] for h in hidden})
        contoh = "; ".join(dict.fromkeys(h["text"] for h in hidden))
        if len(contoh) > 160:
            contoh = contoh[:157] + "..."
        akibat = (
            "Teks itu tidak ikut dibaca AI."
            if dibuang
            else "Teks itu menumpuk dengan teks yang terlihat, jadi tetap ikut dibaca AI."
        )
        c.add(
            "teks_tersembunyi",
            Severity.WARNING,
            [],
            f"PDF memuat teks yang tidak terlihat di halaman {', '.join(map(str, halaman))} "
            f'(tertutup kotak atau gambar, atau warnanya sama dengan latar): "{contoh}". '
            f"{akibat} Cocokkan dengan tampilan PDF dan tanyakan ke pengirim bila angkanya "
            f"menyangkut harga.",
            actual=hidden[:20],
        )
    return c.report()


def note_second_ocr(report: ValidationReport, berbeda: list[dict[str, Any]]) -> ValidationReport:
    """Alasan per field untuk identifier yang dibaca berbeda oleh OCR kedua (lihat
    app/evidence/locator.py, verify_identifiers_second_ocr)."""
    c = _Checker()
    c.issues, c.checked = list(report.issues), list(report.checked_rules)
    c.rule("ocr_kedua")
    for b in berbeda:
        bacaan = f': "{b["bacaan"]}"' if b.get("bacaan") else " tidak menemukan nilai ini"
        c.add(
            "ocr_kedua_berbeda",
            Severity.WARNING,
            [b["field"]],
            f"Bacaan kedua (Tesseract) di halaman {b['page']} berbeda{bacaan}. "
            f"Cocokkan tanda baca dan angkanya dengan PDF.",
            expected=b.get("bacaan"),
            actual=b.get("value"),
        )
    return c.report()


def note_penandatangan(
    report: ValidationReport, perubahan: list[dict[str, Any]]
) -> ValidationReport:
    """Alasan per field untuk wakil pihak yang diganti atau diisi dari kolom tanda tangan
    (app/extractors/reconcile.py, pasangkan_penandatangan). Tetap perlu dicek PM: kolom
    menentukan peran, bukan ejaan nama."""
    c = _Checker()
    c.issues, c.checked = list(report.issues), list(report.checked_rules)
    c.rule("penandatangan_per_kolom")
    for p in perubahan:
        if p["jenis"] == "tak_pasti":
            pesan = (
                f"Peran penandatangan tidak bisa dipastikan: nama kedua perusahaan di blok tanda "
                f"tangan terbaca sebagai satu blok, jadi tidak jelas apakah '{p['lama']}' "
                f"menandatangani untuk {p['perusahaan']}. Cek blok tanda tangan."
            )
        elif p["jenis"] == "diganti":
            pesan = (
                f"Wakil {p['pihak']} diganti mengikuti kolom tanda tangan: '{p['lama']}' tertulis "
                f"di bawah perusahaan pihak lain, sedangkan di bawah {p['perusahaan']} tertulis "
                f"'{p['baru']}'. Cek blok tanda tangan."
            )
        elif p["jenis"] == "dipulihkan":
            pesan = (
                f"Nama penandatangan '{p['lama']}' diselaraskan dengan penyebutan sebelumnya "
                f"di dokumen ('{p['baru']}'), karena bagian tanda tangan sering tertimpa "
                f"meterai/tanda tangan. Cek kesesuaian ejaan dengan PDF."
            )
        else:
            pesan = (
                f"Wakil {p['pihak']} diisi dari kolom tanda tangan di bawah {p['perusahaan']}: "
                f"'{p['baru']}'. LLM tidak mengisinya. Cek ejaan nama dengan PDF."
            )
        c.add(
            "penandatangan_per_kolom",
            Severity.WARNING,
            p.get("fields") or [f"{p['pihak']}.Nama Representative", f"{p['pihak']}.Jabatan"],
            pesan,
            expected=p["baru"],
            actual=p["lama"],
        )
    return c.report()


# Di antara simbol dan kata satuannya hanya boleh ada kata bilangan ("1% (satu permil)").
# Tanpa batas ini "PPN 11% dan denda satu permil" ikut ditandai padahal keduanya benar.
_KATA_BILANGAN = (
    r"(?:nol|satu|dua|tiga|empat|lima|enam|tujuh|delapan|sembilan|sepuluh|sebelas|"
    r"seratus|setengah|seperempat|belas|puluh|ratus|koma|se)"
)
_SIMBOL_LAWAN_KATA = re.compile(
    rf"(\d+(?:[.,]\d+)?)\s*(%o(?![a-z])|%|‰|o/oo)\s*\(?\s*((?:{_KATA_BILANGAN}\s*)+)"
    r"(per\s*mill?|permil|per\s*seribu|persen|per\s*seratus)\b",
    re.I,
)


def _teks_per_field(value: Any, path: str = ""):
    if isinstance(value, dict):
        for key, isi in value.items():
            yield from _teks_per_field(isi, f"{path}.{key}" if path else str(key))
    elif isinstance(value, list):
        for i, isi in enumerate(value):
            yield from _teks_per_field(isi, f"{path}[{i}]")
    elif isinstance(value, str):
        yield path, value


def _check_permil_persen(c: _Checker, data: dict[str, Any]) -> None:
    """
    Simbol satuan harus cocok dengan kata satuan yang menyertainya.

    Kasus nyata (nota pesanan pindai, Des 2026): OCR membaca '1‰ (satu permil)' sebagai
    '1% (satu permil)', sehingga denda keterlambatan terbaca 10 kali lipat. Kata dalam
    kurung tetap benar, jadi ketidakcocokan itulah tandanya. OCR juga sering mengeluarkan ‰
    sebagai '%o'; itu dihitung simbol permil. Nilai tidak diubah: mesin tidak
    tahu mana yang salah, simbolnya atau kata-katanya. Berlaku untuk setiap field teks di
    semua jenis dokumen.
    """
    c.rule("satuan_permil_persen")
    for field, teks in _teks_per_field(data):
        for m in _SIMBOL_LAWAN_KATA.finditer(teks):
            angka, simbol, kata = m.group(1), m.group(2), m.group(4).lower()
            kata_permil = "mil" in kata or "seribu" in kata
            if (simbol == "%") == kata_permil:
                benar = f"{angka}‰" if kata_permil else f"{angka}%"
                c.add(
                    "satuan_permil_persen",
                    Severity.WARNING,
                    [field],
                    f"'{angka}{simbol}' tidak cocok dengan kata satuannya ('{m.group(0)}'). "
                    "OCR sering membaca ‰ (permil) sebagai %, padahal selisihnya 10 kali "
                    "lipat. Cocokkan dengan PDF.",
                    expected=benar,
                    actual=f"{angka}{simbol}",
                )


_VALIDATORS: dict[str, Callable[[dict[str, Any]], ValidationReport]] = {
    "contract": validate_contract,
    "sph": validate_sph,
}


def validate_extraction(doc_type: str, data: dict[str, Any]) -> ValidationReport:
    validator = _VALIDATORS.get(doc_type, validate_contract)
    report = validator(data)
    # Aturan lintas jenis dokumen dijalankan di sini, bukan di tiap validator, supaya jenis
    # dokumen yang ditambah nanti ikut terperiksa tanpa perlu diingat.
    c = _Checker()
    c.issues, c.checked = list(report.issues), list(report.checked_rules)
    _check_permil_persen(c, data)
    return c.report()
