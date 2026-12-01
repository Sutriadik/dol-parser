"""
Pemasangan penandatangan menurut kolom tanda tangan (bbox Docling).

Kasus nyata (Nota Pesanan dan kontrak layanan, hasil scan): tanda tangan dua kolom diratakan
OCR menjadi satu urutan teks, lalu LLM memasang direktur penyedia sebagai wakil pemberi kerja
dan sebaliknya, dengan status bukti_kuat. Bbox masih menyimpan kolomnya: nama perusahaan kedua
pihak sejajar, nama dan jabatan penandatangan di bawah masing-masing.

Semua nama dan perusahaan di sini rekaan.
"""

from app.document_ir.models import DocumentBlock, DocumentIR, DocumentPage
from app.extractors.reconcile import pasangkan_penandatangan
from app.schemas.evidence import ValidationReport
from app.validation.rules import note_penandatangan

PP, PK = "PT PEMBERI KERJA NUSANTARA TBK", "PT PENYEDIA JAYA ABADI"


def _blok(i, teks, x0, y0, x1, y1, page=2):
    return DocumentBlock(
        document_id="d",
        block_id=f"b{page}-{i}",
        page=page,
        text=teks,
        bbox=(x0, y0, x1, y1),
        reading_order=i,
        source_engine="uji",
    )


def _ir(*halaman):
    return DocumentIR(
        document_id="d",
        file_name="uji.pdf",
        source_engine="uji",
        pages=[DocumentPage(page_number=n, blocks=b) for n, b in halaman],
    )


def _ttd_dua_kolom(
    page=2, kiri="ANDI WIJAYA SENIOR MANAGER OPERASI", kanan="BUDI SANTOSO DIREKTUR"
):
    return (
        page,
        [
            _blok(0, PP, 0.14, 0.60, 0.46, 0.62, page),
            _blok(1, PK, 0.58, 0.60, 0.84, 0.62, page),
            _blok(2, "METERAI TEMPEL 5F2AOX0862", 0.20, 0.66, 0.36, 0.70, page),
            _blok(3, kiri, 0.15, 0.74, 0.45, 0.78, page),
            _blok(4, kanan, 0.60, 0.74, 0.80, 0.77, page),
        ],
    )


def _data(rep1=None, jab1=None, rep2=None, jab2=None):
    return {
        "Pihak Pertama": {"Nama Perusahaan": PP, "Nama Representative": rep1, "Jabatan": jab1},
        "Pihak Kedua": {"Nama Perusahaan": PK, "Nama Representative": rep2, "Jabatan": jab2},
    }


def test_wakil_yang_tertukar_dikembalikan_ke_kolomnya():
    data = _data("BUDI SANTOSO", "DIREKTUR", "ANDI WIJAYA", "SENIOR MANAGER OPERASI")

    perubahan = pasangkan_penandatangan(data, _ir(_ttd_dua_kolom()))

    assert data["Pihak Pertama"]["Nama Representative"] == "ANDI WIJAYA"
    assert data["Pihak Pertama"]["Jabatan"] == "SENIOR MANAGER OPERASI"
    assert data["Pihak Kedua"]["Nama Representative"] == "BUDI SANTOSO"
    assert data["Pihak Kedua"]["Jabatan"] == "DIREKTUR"
    assert {p["jenis"] for p in perubahan} == {"diganti"}


def test_wakil_yang_benar_tidak_diubah():
    data = _data("Andi Wijaya", "Senior Manager Operasi", "Budi Santoso", "Direktur")

    assert pasangkan_penandatangan(data, _ir(_ttd_dua_kolom())) == []
    assert data["Pihak Pertama"]["Nama Representative"] == "Andi Wijaya"


def test_wakil_kosong_diisi_dari_kolom_dan_teks_meterai_dibuang():
    data = _data()

    perubahan = pasangkan_penandatangan(data, _ir(_ttd_dua_kolom()))

    assert data["Pihak Pertama"]["Nama Representative"] == "ANDI WIJAYA"
    assert data["Pihak Pertama"]["Jabatan"] == "SENIOR MANAGER OPERASI"
    assert data["Pihak Kedua"]["Nama Representative"] == "BUDI SANTOSO"
    assert {p["jenis"] for p in perubahan} == {"diisi"}


def test_nama_rusak_di_satu_salinan_dikalahkan_salinan_yang_utuh():
    """Kasus nyata: satu salinan tanda tangan terbaca "BUDA", salinan lain "BUDI SANTOSO"."""
    data = _data()
    ir = _ir(
        _ttd_dua_kolom(page=2, kanan="BeuTeloMn BUDA DIREKTUR"),
        _ttd_dua_kolom(page=3, kanan="Be Tel - U BUDI SANTOSO DIREKTUR"),
    )

    pasangkan_penandatangan(data, ir)

    assert data["Pihak Kedua"]["Nama Representative"] == "BUDI SANTOSO"
    assert data["Pihak Kedua"]["Jabatan"] == "DIREKTUR"


def test_kepala_kolom_yang_tergabung_satu_blok_tidak_dipakai():
    """Kedua nama perusahaan dalam satu blok: kolom tidak bisa ditentukan, jadi tidak ada yang
    diubah walaupun LLM mengosongkan wakilnya."""
    data = _data()
    ir = _ir(
        (
            2,
            [
                _blok(0, f"{PP} {PK}", 0.14, 0.60, 0.84, 0.62),
                _blok(1, "ANDI WIJAYA SENIOR MANAGER OPERASI", 0.15, 0.74, 0.45, 0.78),
                _blok(2, "BUDI SANTOSO DIREKTUR", 0.60, 0.74, 0.80, 0.77),
            ],
        )
    )

    assert pasangkan_penandatangan(data, ir) == []
    assert data["Pihak Pertama"]["Nama Representative"] is None


def test_daftar_mewakili_tanpa_pasangan_sejajar_bukan_kolom_tanda_tangan():
    """Kasus nyata: 'Mewakili PT ...' di daftar penandatangan Berita Acara ada di kolom kiri,
    padahal tanda tangan pihak itu di kolom kanan."""
    data = _data()
    ir = _ir(
        (
            2,
            [
                _blok(0, f"Mewakili {PK}", 0.16, 0.48, 0.44, 0.49),
                _blok(1, "ANDI WIJAYA SENIOR MANAGER OPERASI", 0.15, 0.55, 0.45, 0.58),
            ],
        )
    )

    assert pasangkan_penandatangan(data, ir) == []


def test_blok_nama_selebar_dua_kolom_tidak_dipakai():
    """Kasus nyata (SPK): nama kedua penandatangan tergabung dalam satu blok selebar halaman."""
    data = _data()
    ir = _ir(
        (
            2,
            [
                _blok(0, "PIHAK PERTAMA", 0.14, 0.71, 0.27, 0.73),
                _blok(1, "PIHAK KEDUA", 0.65, 0.71, 0.75, 0.73),
                _blok(2, "ANDI WIJAYA BUDI SANTOSO DIREKTUR", 0.11, 0.77, 0.80, 0.83),
            ],
        )
    )

    assert pasangkan_penandatangan(data, ir) == []


def test_jabatan_dicari_dari_salinan_lain_bila_kolom_hanya_memuat_nama():
    data = _data()
    ir = _ir(
        _ttd_dua_kolom(page=2, kanan="BUDI SANTOSO"),
        (4, [_blok(0, "BUDI SANTOSO DIREKTUR", 0.60, 0.47, 0.79, 0.50, page=4)]),
    )

    pasangkan_penandatangan(data, ir)

    assert data["Pihak Kedua"]["Jabatan"] == "DIREKTUR"


def test_perubahan_masuk_validasi_sebagai_alasan_per_field():
    data = _data("BUDI SANTOSO", "DIREKTUR", None, None)
    perubahan = pasangkan_penandatangan(data, _ir(_ttd_dua_kolom()))

    laporan = note_penandatangan(ValidationReport(status="pass", rule_version="uji"), perubahan)

    isu = laporan.issues_for("Pihak Pertama.Nama Representative")
    assert isu and "kolom tanda tangan" in isu[0].message
    assert laporan.status == "warn"


def test_jabatan_dua_huruf_dan_meterai_varian_ocr():
    """Kasus nyata: "SM REGIONAL ..." dulu kehilangan "SM" sehingga seluruh baris dianggap nama,
    dan "MMTERAI" (OCR) terbaca sebagai nama."""
    data = _data()
    ir = _ir(_ttd_dua_kolom(kiri="MMTERAI TEMPEL ANDI WIJAYA SM OPERASI REGIONAL II"))

    pasangkan_penandatangan(data, ir)

    assert data["Pihak Pertama"]["Nama Representative"] == "ANDI WIJAYA"
    assert data["Pihak Pertama"]["Jabatan"] == "SM OPERASI REGIONAL II"


def test_daftar_tembusan_di_bawah_tanda_tangan_diabaikan():
    data = _data()
    halaman, blok = _ttd_dua_kolom()
    blok = [b for b in blok if b.block_id != f"b{halaman}-3"] + [
        _blok(5, "Tembusan: - GM Wilayah Timur - Manager Proyek II", 0.10, 0.80, 0.45, 0.88)
    ]

    pasangkan_penandatangan(data, _ir((halaman, blok)))

    assert data["Pihak Pertama"]["Nama Representative"] is None


def test_ejaan_nama_digabung_dari_beberapa_salinan():
    data = _data()
    ir = _ir(
        _ttd_dua_kolom(page=2, kiri="ANDI WIJ'AYA SM OPERASI"),
        _ttd_dua_kolom(page=3, kiri="ANDI WJAYA SM OPERASI"),
    )

    pasangkan_penandatangan(data, ir)

    assert data["Pihak Pertama"]["Nama Representative"] == "ANDI WIJAYA"


def test_penandatangan_tunggal_surat_hormat_kami_mengisi_wakil_kosong():
    """Kasus nyata (SPK dari BUT ke vendor): hanya penerbit yang menandatangani, dengan pola
    "Hormat Kami, a.n <perusahaan> / <jabatan>" lalu nama di bawahnya. Teks logo menempel pada
    nama; nama asli muncul lagi di salinan halaman lain."""
    data = _data()
    ir = _ir(
        (
            1,
            [
                _blok(0, f"Hormat Kami, a.n {PP}\nDirektur", 0.18, 0.69, 0.41, 0.72, page=1),
                _blok(1, "Be Tel\nAndi\nWijaya", 0.17, 0.81, 0.33, 0.86, page=1),
            ],
        ),
        (
            3,
            [
                _blok(0, f"Hormat Kami, a.n {PP}\nDirektur", 0.15, 0.34, 0.38, 0.37, page=3),
                _blok(1, "tel - U\nAndi Wijaya", 0.15, 0.45, 0.31, 0.48, page=3),
            ],
        ),
    )

    perubahan = pasangkan_penandatangan(data, ir)

    assert data["Pihak Pertama"]["Nama Representative"] == "Andi Wijaya"
    assert data["Pihak Pertama"]["Jabatan"] == "Direktur"
    assert data["Pihak Kedua"]["Nama Representative"] is None
    assert [p["jenis"] for p in perubahan] == ["diisi"]


def test_penandatangan_tunggal_tidak_mengganti_nilai_llm():
    data = _data(rep1="Siapa Saja", jab1="Direktur")
    ir = _ir(
        (
            1,
            [
                _blok(0, f"Hormat Kami, a.n {PP}\nDirektur", 0.18, 0.69, 0.41, 0.72, page=1),
                _blok(1, "Andi Wijaya", 0.17, 0.81, 0.33, 0.86, page=1),
                _blok(2, "Andi Wijaya", 0.17, 0.91, 0.33, 0.93, page=1),
            ],
        )
    )

    assert pasangkan_penandatangan(data, ir) == []
    assert data["Pihak Pertama"]["Nama Representative"] == "Siapa Saja"


def test_wakil_dari_llm_ditandai_bila_kepala_kolom_tergabung():
    """Kasus nyata (nota pesanan, scan): nama kedua perusahaan terbaca satu blok, lalu LLM
    memasang penandatangan Pihak Pertama sebagai wakil Pihak Kedua dengan status bukti_kuat.
    Peran yang tidak bisa dipastikan dari tata letak harus dicek PM; nilainya tidak diubah."""
    data = _data(rep2="ANDI WIJAYA", jab2="DIREKTUR")
    ir = _ir(
        (
            2,
            [
                _blok(0, f"Menyetujui,\n{PK}\n{PP}", 0.12, 0.61, 0.88, 0.67),
                _blok(1, "ANDI WIJAYA", 0.12, 0.76, 0.27, 0.77),
                _blok(2, "BUDI SANTOSO", 0.67, 0.76, 0.84, 0.77),
            ],
        )
    )

    perubahan = pasangkan_penandatangan(data, ir)

    assert data["Pihak Kedua"]["Nama Representative"] == "ANDI WIJAYA"
    assert [(p["pihak"], p["jenis"]) for p in perubahan] == [("Pihak Kedua", "tak_pasti")]
    laporan = note_penandatangan(ValidationReport(status="pass", rule_version="uji"), perubahan)
    for field in ("Pihak Kedua.Nama Representative", "Pihak Kedua.Jabatan"):
        assert "tidak bisa dipastikan" in laporan.issues_for(field)[0].message


def test_kalimat_pembuka_yang_menyebut_kedua_perusahaan_bukan_kepala_kolom():
    data = _data(rep1="ANDI WIJAYA", jab1="DIREKTUR")
    kalimat = (
        f"Perjanjian ini dibuat oleh dan antara {PP} yang dalam hal ini diwakili oleh "
        f"ANDI WIJAYA selaku Direktur, dengan {PK}."
    )
    ir = _ir((1, [_blok(0, kalimat, 0.10, 0.20, 0.90, 0.26, page=1)]))

    assert pasangkan_penandatangan(data, ir) == []


def test_wakil_yang_perannya_tertulis_di_pembukaan_tidak_ditandai_walau_kepala_tergabung():
    data = _data(rep1="ANDI WIJAYA", jab1="DIREKTUR", rep2="BUDI SANTOSO", jab2="DIREKTUR")
    ir = _ir(
        (
            1,
            [
                _blok(
                    0,
                    f"{PP}, dalam hal ini diwakili oleh ANDI WIJAYA selaku Direktur.",
                    0.10,
                    0.20,
                    0.90,
                    0.24,
                    page=1,
                )
            ],
        ),
        (2, [_blok(0, f"{PK}\n{PP}", 0.12, 0.61, 0.88, 0.67)]),
    )

    perubahan = pasangkan_penandatangan(data, ir)

    assert [(p["pihak"], p["jenis"]) for p in perubahan] == [("Pihak Kedua", "tak_pasti")]


def test_kolom_tanda_tangan_rusak_meterai_memakai_nama_bersih_mukadimah():
    """Nama di blok ttd rusak tertimpa meterai harus dipulihkan dari penyebutan bersih awal."""
    data = _data()
    halaman_ttd, blok_ttd = _ttd_dua_kolom(page=2, kanan="Siti Rahmabrit DIREKTUR")
    ir = _ir(
        (
            1,
            [
                _blok(
                    0,
                    f"II. {PK}, dalam perbuatan hukum ini diwakili secara sah oleh "
                    "Siti Rahmawati Jabatan Direktur.",
                    0.10,
                    0.20,
                    0.90,
                    0.26,
                    page=1,
                )
            ],
        ),
        (halaman_ttd, blok_ttd),
    )

    perubahan = pasangkan_penandatangan(data, ir)

    assert data["Pihak Kedua"]["Nama Representative"] == "Siti Rahmawati"
    assert data["Pihak Kedua"]["Jabatan"] == "DIREKTUR"
    assert any(p["pihak"] == "Pihak Kedua" and p["baru"] == "Siti Rahmawati" for p in perubahan)


def test_daftar_penandatangan_rusak_dipulihkan_dari_konteks_awal_dan_dicatat():
    data = _data(rep1="Andi Wijaya", jab1="Wakil Rektor", rep2="Siti Rahmawati", jab2="Direktur")
    data["Daftar Penandatangan"] = [
        {"Nama": "Andi Wijaya", "Jabatan": "Wakil Rektor"},
        {"Nama": "Siti Rahmabrit", "Jabatan": "Direktur"},
    ]
    ir = _ir(
        (
            1,
            [
                _blok(
                    0,
                    f"II. {PK} diwakili secara sah oleh Siti Rahmawati Jabatan Direktur.",
                    0.10,
                    0.20,
                    0.90,
                    0.26,
                    page=1,
                )
            ],
        ),
        _ttd_dua_kolom(page=2, kiri="Andi Wijaya Wakil Rektor", kanan="Siti Rahmabrit Direktur"),
    )

    perubahan = pasangkan_penandatangan(data, ir)

    assert data["Daftar Penandatangan"][1]["Nama"] == "Siti Rahmawati"
    laporan = note_penandatangan(ValidationReport(status="pass", rule_version="uji"), perubahan)
    isu = laporan.issues_for("Daftar Penandatangan[1].Nama")
    assert isu and "tertimpa meterai" in isu[0].message


def test_daftar_penandatangan_orang_berbeda_tidak_tertukar():
    data = _data(rep1="Budi Santoso", jab1="Direktur")
    data["Daftar Penandatangan"] = [{"Nama": "Budi Hartono", "Jabatan": "Direktur"}]
    ir = _ir(
        (
            1,
            [
                _blok(
                    0,
                    f"I. {PP} diwakili secara sah oleh Budi Santoso, Jabatan Direktur.",
                    0.10,
                    0.20,
                    0.90,
                    0.24,
                    page=1,
                )
            ],
        )
    )

    perubahan = pasangkan_penandatangan(data, ir)

    assert data["Daftar Penandatangan"][0]["Nama"] == "Budi Hartono"
    assert perubahan == []


def test_spk_label_nama_multibaris_memulihkan_penandatangan_menempel():
    data = _data(rep1="Andi'WijayaSaputra", jab1="Diektur Operasional", rep2="Siti Rahmawati")
    ir = _ir(
        (
            1,
            [
                _blok(
                    0,
                    "Nama\n\n: Andi Wijaya Saputra\n\nJabatan\n\n: Direktur Operasional",
                    0.10,
                    0.20,
                    0.85,
                    0.28,
                    page=1,
                )
            ],
        ),
        _ttd_dua_kolom(
            page=2,
            kiri="Andi'WijayaSaputra Diektur Operasional",
            kanan="Siti Rahmawati Direktur",
        ),
    )

    perubahan = pasangkan_penandatangan(data, ir)

    assert data["Pihak Pertama"]["Nama Representative"] == "Andi Wijaya Saputra"
    assert any(p["pihak"] == "Pihak Pertama" and p["jenis"] == "dipulihkan" for p in perubahan)


def test_bast_pasangkan_penandatangan_dan_koreksi_tanggal_serah_terima_ejaan():
    from app.extractors.reconcile import koreksi_tanggal_dokumen_ejaan
    from app.schemas.bast import BASTExtractionSchema

    data = _data("BUDI SANTOSO", "DIREKTUR", "ANDI WIJAYA", "MANAGER")
    perubahan = pasangkan_penandatangan(data, _ir(_ttd_dua_kolom()))
    assert data["Pihak Pertama"]["Nama Representative"] == "ANDI WIJAYA"
    assert data["Pihak Kedua"]["Nama Representative"] == "BUDI SANTOSO"
    assert {p["jenis"] for p in perubahan} == {"diganti"}

    bast = BASTExtractionSchema.model_validate(
        {
            "Pihak Pertama": {"Nama Perusahaan": PP, "Nama Representative": "Andi Wijaya"},
            "Pihak Kedua": {"Nama Perusahaan": PK, "Nama Representative": "Budi Santoso"},
            "Tanggal Serah Terima": None,
        }
    )
    md = (
        "Pada hari ini, Rabu tanggal Dua Puluh Tujuh bulan November tahun Dua Ribu Dua Puluh "
        "Enam, telah dilakukan serah terima pekerjaan."
    )
    koreksi_tanggal_dokumen_ejaan(bast, md, attr="tanggal_serah_terima")
    assert bast.tanggal_serah_terima == "27 November 2026"
