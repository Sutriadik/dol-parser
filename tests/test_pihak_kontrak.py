"""
Konsistensi dua pihak kontrak.

Kasus nyata (Nota Pesanan hasil scan): blok tanda tangan dua kolom diratakan OCR, lalu LLM
memasang penandatangan Pihak Kedua (namanya rusak dibaca OCR) ke Pihak Pertama. Jabatannya
ikut tertukar dan sempat lolos sebagai bukti_cukup. Dua pihak kontrak adalah badan berbeda
dengan wakil berbeda; nama mirip + jabatan sama hampir pasti tanda peran tertukar.

Nilai di sini rekaan.
"""

from types import SimpleNamespace

from app.extractors import ollama_client as oc
from app.extractors.ollama_client import OllamaExtractor
from app.schemas.contract import ContractExtractionSchema
from app.validation.rules import validate_contract


def _kontrak(pp_rep, pp_jab, pk_rep, pk_jab):
    return {
        "Nomor Kontrak Kerja": "12/AB/2031",
        "Nama Pekerjaan": "Pengadaan Lisensi",
        "Pihak Pertama": {
            "Nama Perusahaan": "PT Satu",
            "Nama Representative": pp_rep,
            "Jabatan": pp_jab,
        },
        "Pihak Kedua": {
            "Nama Perusahaan": "PT Dua",
            "Nama Representative": pk_rep,
            "Jabatan": pk_jab,
        },
    }


def _isu_wakil(data):
    return [i for i in validate_contract(data).issues if i.rule == "parties_distinct"]


def test_wakil_mirip_dengan_jabatan_sama_ditandai():
    isu = _isu_wakil(_kontrak("BUDIA", "DIREKTUR", "Budi Santoso", "Direktur"))
    assert len(isu) == 1
    assert "Pihak Pertama.Nama Representative" in isu[0].fields
    assert "Pihak Kedua.Nama Representative" in isu[0].fields


def test_dua_direktur_berbeda_tidak_ditandai():
    assert _isu_wakil(_kontrak("Andi Wijaya", "Direktur", "Budi Santoso", "Direktur")) == []


def test_nama_mirip_jabatan_berbeda_tidak_ditandai():
    assert _isu_wakil(_kontrak("Budi Hartono", "Senior Manager", "Budi Santoso", "Direktur")) == []


_ITEM = [
    {
        "Deskripsi Item/Barang/Pekerjaan": "Lisensi",
        "volume": 1,
        "unit": "paket",
        "Harga Satuan": 1000,
        "Jumlah Harga": 1000,
    }
]


def _ekstraktor_dengan_petunjuk(petunjuk):
    ekstraktor = OllamaExtractor.__new__(OllamaExtractor)
    ekstraktor.context_analyzer = SimpleNamespace(get_entity_hints=lambda _md: petunjuk)
    return ekstraktor


def test_alamat_kosong_diisi_dari_preambule_walau_pihak_lain_tanpa_petunjuk():
    """Dulu petunjuk diabaikan seluruhnya bila salah satu pihak tidak punya petunjuk."""
    hasil = ContractExtractionSchema.model_validate(
        {
            "Pihak Pertama": {"Nama Perusahaan": "PT Satu"},
            "Pihak Kedua": {"Nama Perusahaan": "PT Dua"},
            "List Item/Barang": _ITEM,
        }
    )
    ekstraktor = _ekstraktor_dengan_petunjuk(
        {"Pihak Kedua": {"alamat": "Jl. Contoh No. 1, Bandung"}}
    )

    ekstraktor._reconcile_parties(hasil, "teks dokumen")

    assert hasil.pihak_kedua.alamat == "Jl. Contoh No. 1, Bandung"
    assert hasil.pihak_pertama.alamat in (None, "")


def test_alamat_yang_sudah_diisi_llm_tidak_ditimpa_petunjuk():
    hasil = ContractExtractionSchema.model_validate(
        {
            "Pihak Pertama": {"Nama Perusahaan": "PT Satu"},
            "Pihak Kedua": {"Nama Perusahaan": "PT Dua", "Alamat": "Jl. Dari LLM 9"},
            "List Item/Barang": _ITEM,
        }
    )
    ekstraktor = _ekstraktor_dengan_petunjuk({"Pihak Kedua": {"alamat": "Jl. Contoh No. 1"}})

    ekstraktor._reconcile_parties(hasil, "teks dokumen")

    assert hasil.pihak_kedua.alamat == "Jl. Dari LLM 9"


# Format surat: "Kepada Yth, <jabatan> <perusahaan> <alamat>". Kasus nyata: Nota Pesanan hasil
# scan tanpa preambule "selanjutnya disebut PIHAK KEDUA". Qwen sempat mengisi jabatan Pihak
# Kedua dari baris ini, lalu mengosongkannya setelah dua perubahan kecil di teks (ejaan
# "diatas" dipertahankan, "Rp.." diperbaiki). Pembacaan deterministik tidak bergantung pada itu.
from app.services.context_analyzer import ContextAnalyzer  # noqa: E402

SURAT = (
    "# NOTA PESANAN\n\nMedan, 3 Maret 2031\n"
    "Kepada Yth, Direktur PT Contoh Jaya Jl. Mawar No. 1, Sukamaju, Kota Contoh 40000\n"
    "Telkom\n"
)


def test_alamat_surat_dibaca_jabatan_perusahaan_dan_alamat():
    assert ContextAnalyzer.parse_alamat_surat(SURAT) == {
        "jabatan": "Direktur",
        "nama_perusahaan": "PT Contoh Jaya",
        "alamat": "Jl. Mawar No. 1, Sukamaju, Kota Contoh 40000",
    }


def test_alamat_surat_dengan_nama_penerima():
    teks = "Kepada Yth. Bapak Budi Santoso, Direktur Utama PT Contoh Jaya Jalan Melati 2, Jakarta\n"
    assert ContextAnalyzer.parse_alamat_surat(teks) == {
        "nama_representative": "Budi Santoso",
        "jabatan": "Direktur Utama",
        "nama_perusahaan": "PT Contoh Jaya",
        "alamat": "Jalan Melati 2, Jakarta",
    }


def test_tanpa_kepada_yth_tidak_ada_petunjuk():
    assert ContextAnalyzer.parse_alamat_surat("PERJANJIAN KERJA SAMA\nantara PT A dan PT B") == {}


def _kontrak_tanpa_wakil(pk_perusahaan):
    return ContractExtractionSchema.model_validate(
        {
            "Pihak Pertama": {"Nama Perusahaan": "PT Pemesan"},
            "Pihak Kedua": {"Nama Perusahaan": pk_perusahaan},
            "List Item/Barang": _ITEM,
        }
    )


def _ekstraktor_asli_tanpa_preambule():
    ekstraktor = OllamaExtractor.__new__(OllamaExtractor)
    ekstraktor.context_analyzer = ContextAnalyzer()
    return ekstraktor


def test_penerima_surat_mengisi_pihak_kedua_yang_kosong():
    hasil = _kontrak_tanpa_wakil("PT Contoh Jaya")
    _ekstraktor_asli_tanpa_preambule()._reconcile_parties(
        hasil, SURAT, penerima_surat_pihak_kedua=True
    )

    assert hasil.pihak_kedua.jabatan == "Direktur"
    assert hasil.pihak_kedua.alamat.startswith("Jl. Mawar No. 1")
    assert hasil.pihak_pertama.alamat in (None, "")


def test_penerima_surat_perusahaan_lain_tidak_dipakai():
    """Bila LLM menaruh perusahaan lain di Pihak Kedua, alamat surat bukan milik pihak itu."""
    hasil = _kontrak_tanpa_wakil("CV Berbeda Sekali")
    _ekstraktor_asli_tanpa_preambule()._reconcile_parties(
        hasil, SURAT, penerima_surat_pihak_kedua=True
    )

    assert hasil.pihak_kedua.jabatan in (None, "")
    assert hasil.pihak_kedua.alamat in (None, "")


def test_surat_untuk_perorangan_dengan_baris_perihal_tergabung_tidak_menghasilkan_petunjuk():
    """Kasus nyata (SPK perorangan): OCR menggabungkan alamat penerima dengan baris Perihal yang
    menyebut perusahaan lain. Hasil lama: jabatan 'Jawa Barat Perihal : 2031 di'."""
    teks = (
        "Kepada Yth ; Sdr. Budi Contoh Rumah No. 3 RT/RW/001/002, Kel. Mawar, Kota Bandung, "
        "Jawa Barat Perihal : 2031 di PT Contoh Persero Dengan hormat, ketentuan sebagai berikut:\n"
    )
    assert ContextAnalyzer.parse_alamat_surat(teks) == {}


def test_penerima_surat_tidak_dipakai_bila_perusahaan_pihak_kedua_kosong():
    hasil = _kontrak_tanpa_wakil("")
    _ekstraktor_asli_tanpa_preambule()._reconcile_parties(
        hasil, SURAT, penerima_surat_pihak_kedua=True
    )
    assert hasil.pihak_kedua.jabatan in (None, "")


# Jumlah item yang tidak sama dengan subtotal harus menurunkan status setiap harga item.
# Kasus nyata (SPK scan di luar golden): tabel berkelompok dipecah jadi 5 baris dan harga item
# kedua tersalin dari item pertama. Aturan jumlah item sudah memberi peringatan, tetapi hanya
# atas nama "List Item/Barang", sehingga harga per item tetap berstatus bukti_kuat.


def test_jumlah_item_tidak_cocok_menandai_setiap_harga_item():
    from app.document_ir.models import DocumentBlock, DocumentIR, DocumentPage
    from app.evidence.locator import build_field_evidence
    from app.schemas.evidence import FieldStatus

    data = {
        "Nomor Kontrak Kerja": "12/AB/2031",
        "Nama Pekerjaan": "Lisensi",
        "Pihak Pertama": {"Nama Perusahaan": "PT Satu"},
        "Pihak Kedua": {"Nama Perusahaan": "PT Dua"},
        "List Item/Barang": [
            {"volume": 1, "Harga Satuan": 100_000_000, "Jumlah Harga": 100_000_000},
            {"volume": 1, "Harga Satuan": 100_000_000, "Jumlah Harga": 100_000_000},
        ],
        "sub total": 250_000_000,
    }
    laporan = validate_contract(data)
    teks = "Harga 100.000.000 dan 150.000.000. Subtotal 250.000.000. Nomor 12/AB/2031"
    ir = DocumentIR(
        document_id="d",
        file_name="uji.pdf",
        source_engine="uji",
        pages=[
            DocumentPage(
                page_number=1,
                blocks=[
                    DocumentBlock(
                        document_id="d",
                        block_id="b1",
                        page=1,
                        text=teks,
                        reading_order=0,
                        source_engine="uji",
                    )
                ],
            )
        ],
    )
    status = {e.field: e.status for e in build_field_evidence(data, ir, laporan)}

    assert status["List Item/Barang[1].Harga Satuan"] == FieldStatus.REVIEW_REQUIRED
    assert status["List Item/Barang[1].Jumlah Harga"] == FieldStatus.REVIEW_REQUIRED
    assert any(
        "List Item/Barang[1].Jumlah Harga" in i.fields
        for i in laporan.issues
        if i.rule == "items_sum_matches_subtotal"
    )


# Konsiderans kontrak: "Berita Acara Klarifikasi dan Negosiasi Harga <pekerjaan> tanggal 24
# Januari 2025". Kasus nyata: Tanggal Negosiasi kosong karena nama pekerjaan memisahkan kata
# "Negosiasi" dari "tanggal", sementara LLM menaruh tanggal yang sama di Nomor Dokumen.
from app.extractors.reconcile import (  # noqa: E402
    rapikan_dokumen_pendukung,
    saring_syarat_lampiran_bast,
)


def _kontrak_dengan_pendukung(pendukung, **lain):
    return ContractExtractionSchema.model_validate(
        {
            "Pihak Pertama": {"Nama Perusahaan": "PT Pemesan"},
            "Pihak Kedua": {"Nama Perusahaan": "PT Contoh Jaya"},
            "Dokumen Pendukung": pendukung,
            **lain,
        }
    )


BA_NEGO = {
    "Nama Dokumen": "Berita Acara Klarifikasi dan Negosiasi Harga Pengadaan Contoh",
    "Nomor Dokumen": "24 Januari 2025",
    "Tanggal Dokumen": "24 Januari 2025",
}


def test_tanggal_negosiasi_diisi_dari_ba_negosiasi_di_dokumen_pendukung():
    kontrak = _kontrak_dengan_pendukung([BA_NEGO])
    rapikan_dokumen_pendukung(kontrak)
    assert kontrak.tanggal_negosiasi == "24 Januari 2025"


def test_tanggal_yang_masuk_nomor_dokumen_dikosongkan():
    kontrak = _kontrak_dengan_pendukung([BA_NEGO])
    rapikan_dokumen_pendukung(kontrak)
    assert kontrak.dokumen_pendukung[0].nomor_dokumen is None
    assert kontrak.dokumen_pendukung[0].tanggal_dokumen == "24 Januari 2025"


def test_nomor_dokumen_asli_dan_tanggal_negosiasi_llm_dibiarkan():
    pendukung = {**BA_NEGO, "Nomor Dokumen": "12/BA-NEGO/2025"}
    kontrak = _kontrak_dengan_pendukung([pendukung], **{"Tanggal Negosiasi": "20 Januari 2025"})
    rapikan_dokumen_pendukung(kontrak)
    assert kontrak.dokumen_pendukung[0].nomor_dokumen == "12/BA-NEGO/2025"
    assert kontrak.tanggal_negosiasi == "20 Januari 2025"


def test_tujuan_surat_sph_kosong_diisi_dari_kepada_yth():
    """Kasus nyata: OCR menggabungkan Perihal, Lampiran, dan Kepada Yth dalam satu baris."""
    from app.schemas.sph import SPHExtractionSchema

    sph = SPHExtractionSchema.model_validate(
        {
            "Vendor": {"Nama Vendor": "CV Vendor Contoh"},
            "Nomor SPH": "01/SPH/2026",
            "Tanggal SPH": "1 Agustus 2026",
            "Subtotal": 1,
            "Grand Total": 1,
        }
    )
    teks = (
        "Bandung, 05 Juni 2026 No : ABC/P/1 Perihal : Penawaran Lampiran : Spesifikasi "
        "Kepada Yth : PT. Contoh Jaya Abadi\n\nDengan Surat ini kami bermaksud ...\n"
    )
    _ekstraktor_asli_tanpa_preambule()._lengkapi_tujuan_surat(sph, teks)
    assert sph.tujuan_surat == "PT. Contoh Jaya Abadi"


def test_konsiderans_yang_tersalin_ke_syarat_lampiran_bast_dibuang():
    """Kasus nyata (kontrak lisensi): enam surat konsiderans ("Surat Nomor ... perihal ...")
    tersalin utuh ke Syarat Lampiran Wajib BAST, dan akan menjadi checklist lampiran palsu."""
    surat = "Surat Nomor: 01/ABC/2026 tanggal 19 Juni 2026, perihal Permintaan Proposal Contoh"
    kontrak = _kontrak_dengan_pendukung(
        [{"Nama Dokumen": surat}],
        **{"Syarat Lampiran Wajib BAST": [surat, "Asli Berita Acara Serah Terima (BAST)"]},
    )
    rapikan_dokumen_pendukung(kontrak)
    assert kontrak.syarat_lampiran_bast == ["Asli Berita Acara Serah Terima (BAST)"]


def test_syarat_lampiran_kosong_setelah_dibersihkan_menjadi_none():
    surat = "Berita Acara Negosiasi Harga Tanggal 11 Agustus 2026"
    kontrak = _kontrak_dengan_pendukung(
        [{"Nama Dokumen": surat}], **{"Syarat Lampiran Wajib BAST": [surat]}
    )
    rapikan_dokumen_pendukung(kontrak)
    assert kontrak.syarat_lampiran_bast is None


def _syarat_tersaring(daftar):
    kontrak = _kontrak_dengan_pendukung([], **{"Syarat Lampiran Wajib BAST": daftar})
    saring_syarat_lampiran_bast(kontrak)
    return kontrak.syarat_lampiran_bast


def test_lampiran_surat_tagihan_bukan_lampiran_bast():
    """Kasus nyata: LLM menyalin syarat surat tagihan dari pasal Cara Pembayaran karena daftar
    itu memuat kata BAST. Checklist BAST lalu meminta kuitansi dan faktur."""
    tagihan = [
        "Surat Permohonan Bayar",
        "Kwitansi",
        "Faktur/ Invoice",
        "Faktur Pajak",
        "Copy Nota Pesanan ini (termasuk Amendemen apabila ada)",
        "Asli BERITA ACARA SERAH TERIMA (BAST)",
    ]
    assert _syarat_tersaring(tagihan) is None


def test_bast_itu_sendiri_bukan_lampiran_bast():
    """Checklist yang meminta BAST sebagai lampiran BAST tidak pernah bisa lengkap."""
    assert (
        _syarat_tersaring(
            [
                "Asli Berita Acara Serah Terima (BAST) untuk pembayaran bulan pertama",
                "Salinan (copy) BAST untuk pembayaran bulan selanjutnya",
            ]
        )
        is None
    )
    assert _syarat_tersaring(["BAST"]) is None


def test_berita_acara_lain_tetap_menjadi_lampiran_bast():
    """Nota pesanan menyebut BAST beserta penandatangannya, lalu BAUT dan BARD. Yang pertama
    BAST itu sendiri; BAUT dan BARD lampiran yang sesungguhnya dicari."""
    baut = "Berita Acara Uji Terima (BAUT) dan Berita Acara Rekonsiliasi Delivery (BARD)"
    gabungan = "Berita Acara Uji dan Serah Terima Pekerjaan (BAUT & BAST)"
    daftar = [
        "Berita Acara Serah Terima (BAST) dari pihak PT Pemesan dan dari pihak PT Contoh Jaya",
        baut,
        gabungan,
    ]
    assert _syarat_tersaring(daftar) == [baut, gabungan]


def test_surat_konsiderans_yang_ditulis_ulang_tetap_dibuang():
    """Penyaring di rapikan_dokumen_pendukung hanya membuang yang sama persis dengan Dokumen
    Pendukung; versi yang ditulis ulang LLM lolos (kasus nyata: kontrak lisensi)."""
    daftar = [
        "Surat Nomor: 01/ABC/2026 tanggal 19 Juni 2026, perihal Permintaan Proposal Contoh",
        "Berita Acara Negosiasi Harga Tanggal 11 Agustus 2026",
    ]
    assert _syarat_tersaring(daftar) is None


def test_lampiran_yang_tidak_dikenali_dibiarkan_untuk_pm():
    daftar = ["Laporan pekerjaan bulanan", "Surat Jalan Nomor 12/SJ/2026", "Dokumentasi foto"]
    assert _syarat_tersaring(daftar) == daftar


def test_penyaring_lampiran_bast_terpasang_di_ekstraksi_kontrak():
    import inspect

    assert "saring_syarat_lampiran_bast(extracted)" in inspect.getsource(
        OllamaExtractor.extract_contract
    )


# Syarat serah terima: panggilan LLM tersendiri setelah alur utama. Kasus nyata (kontrak
# layanan, 2 Nov 2026): BAUT dan BARD di pasal pemeriksaan tidak pernah terekstrak, sehingga
# setelah penyaring di atas kontrak itu tidak punya satu pun syarat terkait serah terima.
def _serah_terima_dari_llm(monkeypatch, keluaran):
    import json

    ex = OllamaExtractor()
    ex._doc_text, ex._system_prompt = "Berikut teks dokumen kontrak:\n\nPasal 7 ...", "sistem"
    terkirim = {}

    def palsu(messages, fmt=None):
        terkirim.update(messages=messages, fmt=fmt)
        return keluaran if isinstance(keluaran, str) else json.dumps(keluaran)

    monkeypatch.setattr(ex, "_chat", palsu)
    kontrak = _kontrak_dengan_pendukung([])
    ex._lengkapi_syarat_serah_terima(kontrak)
    return kontrak.syarat_serah_terima, terkirim


def test_syarat_serah_terima_satu_elemen_per_klausul_dengan_pasal(monkeypatch):
    baut = (
        "Apabila hasil pekerjaan lengkap dan baik, diterbitkan Berita Acara Uji Terima (BAUT) "
        "yang ditandatangani kedua pihak"
    )
    hasil, terkirim = _serah_terima_dari_llm(
        monkeypatch,
        {
            "Syarat Serah Terima": [
                {"Nomor Pasal": "Pasal 12 ayat (2)", "Isi Klausul": f"  {baut}  "},
                {"Nomor Pasal": "...", "Isi Klausul": "Berdasarkan BAUT diterbitkan BAST"},
            ]
        },
    )
    assert [(k.nomor_pasal, k.isi_klausul) for k in hasil] == [
        ("Pasal 12 ayat (2)", baut),
        (None, "Berdasarkan BAUT diterbitkan BAST"),  # "..." dari template bukan nomor pasal
    ]
    # Dokumen dulu, tugas di akhir: prefix sama dengan panggilan lain (KV-cache Ollama).
    assert terkirim["messages"][1]["content"].startswith(
        "Berikut teks dokumen kontrak:\n\nPasal 7 ..."
    )
    assert terkirim["messages"][1]["content"].endswith(
        OllamaExtractor.SERAH_TERIMA_GROUP["template"]
    )


def test_klausul_berisi_frasa_penolakan_llm_tetap_disimpan(monkeypatch):
    """is_placeholder mencocokkan potongan kalimat; klausul sungguhan wajar memuat "tidak
    ada" atau "tidak ditemukan"."""
    klausul = "Apabila dalam pemeriksaan tidak ditemukan cacat, Pihak Pertama menerbitkan BAPP"
    hasil, _ = _serah_terima_dari_llm(
        monkeypatch, {"Syarat Serah Terima": [{"Nomor Pasal": "5", "Isi Klausul": klausul}]}
    )
    assert [k.isi_klausul for k in hasil] == [klausul]


def test_klausul_kosong_ganda_dan_rusak_dibuang(monkeypatch):
    hasil, _ = _serah_terima_dari_llm(
        monkeypatch,
        {
            "Syarat Serah Terima": [
                {"Nomor Pasal": "...", "Isi Klausul": "..."},
                {"Nomor Pasal": "Butir 4"},  # tanpa Isi Klausul
                "bukan objek",
                {"Nomor Pasal": "Butir 9", "Isi Klausul": "BAUT ditandatangani Manager Contoh"},
                # halaman terpindai dua kali
                {"Nomor Pasal": "Butir 9", "Isi Klausul": "BAUT ditandatangani manager contoh"},
            ]
        },
    )
    assert [k.nomor_pasal for k in hasil] == ["Butir 9"]


def test_dokumen_tanpa_klausul_serah_terima_tetap_kosong(monkeypatch):
    assert _serah_terima_dari_llm(monkeypatch, {"Syarat Serah Terima": None})[0] is None
    assert _serah_terima_dari_llm(monkeypatch, {"Syarat Serah Terima": []})[0] is None


def test_keluaran_serah_terima_rusak_tidak_menggagalkan_dokumen(monkeypatch):
    assert _serah_terima_dari_llm(monkeypatch, '{"Syarat Serah Terima": [{"Isi')[0] is None


def test_panggilan_serah_terima_memakai_grammar_berbatas(monkeypatch):
    _, terkirim = _serah_terima_dari_llm(monkeypatch, {"Syarat Serah Terima": []})
    daftar = terkirim["fmt"]["properties"]["Syarat Serah Terima"]
    isi = daftar["items"]["properties"]["Isi Klausul"]
    assert daftar["maxItems"] and isi["maxLength"] == oc.LONG_TEXT_MAX_CHARS


def test_serah_terima_tidak_mengubah_masukan_pass1_targeted_dan_retry():
    """Field ini kosong sampai panggilannya sendiri. Kalau ikut pass-1 atau hitungan null, ia
    memicu grup targeted di setiap dokumen dan menggeser field lain (AGENTS.md)."""
    from app.extractors.llm_output import slim_schema

    pass1 = slim_schema(ContractExtractionSchema, oc.DETERMINISTIC_FIELDS + oc.PANGGILAN_TERSENDIRI)
    assert "Syarat Serah Terima" not in pass1["properties"]
    data = _kontrak_dengan_pendukung(
        [], **{"Syarat Serah Terima": [{"Isi Klausul": "BAUT"}]}
    ).model_dump(by_alias=True)
    tanpa = {k: v for k, v in data.items() if k != "Syarat Serah Terima"}
    ex = OllamaExtractor()
    assert ex._count_null_fields(data) == ex._count_null_fields(tanpa)
    data["Syarat Serah Terima"] = None
    assert ex._count_null_fields(data) == ex._count_null_fields(tanpa)


def test_serah_terima_terpasang_di_ekstraksi_kontrak_saja():
    import inspect

    kode = inspect.getsource(OllamaExtractor.extract_contract)
    assert kode.index("self._lengkapi_syarat_serah_terima(extracted)") < kode.index(
        "rapikan_syarat_serah_terima(extracted, markdown_text)"
    )
    assert "serah_terima" not in inspect.getsource(OllamaExtractor.extract_sph)


# Saring + lengkapi dari teks dokumen. Kasus nyata (2 Nov 2026): Qwen 7B hanya mengeluarkan
# satu ayat dari pasal pemeriksaan, jadi ayat yang menyebut BARD hilang.
from app.extractors.reconcile import rapikan_syarat_serah_terima  # noqa: E402

PASAL_PEMERIKSAAN = "\n".join(
    [
        "## Pasal 12 PEMERIKSAAN DAN PENERIMAAN PEKERJAAN",
        "",
        "- (1) Pihak Kedua memberitahukan secara tertulis 3 (tiga) Hari Kerja sebelum "
        "menyerahkan hasil Pekerjaan.",
        "- (2) Apabila hasil Pekerjaan lengkap dan baik, diterbitkan Berita Acara Uji Terima "
        "(BAUT) dan Berita Acara Rekonsiliasi Delivery (BARD) yang ditandatangani Manager Contoh.",
        "- (3) Berdasarkan Berita Acara Uji Terima (BAUT) sebagaimana dimaksud ayat (2), "
        "diterbitkan BERITA ACARA SERAH TERIMA (BAST) Pekerjaan.",
        "- (4) Pembayaran dilakukan setelah BAUT dan BAST ditandatangani.",
        "",
        "<!-- PAGE BREAK -->",
        "",
        "## Pasal 13 JAMINAN",
    ]
)


def _rapikan(markdown, *dari_llm):
    kontrak = _kontrak_dengan_pendukung(
        [], **{"Syarat Serah Terima": [dict(k) for k in dari_llm] or None}
    )
    rapikan_syarat_serah_terima(kontrak, markdown)
    return [(k.nomor_pasal, k.isi_klausul) for k in kontrak.syarat_serah_terima or []]


def test_ayat_bard_yang_dilewati_llm_dilengkapi_dari_teks():
    ayat3 = (
        "Berdasarkan Berita Acara Uji Terima (BAUT) sebagaimana dimaksud ayat (2), "
        "diterbitkan BERITA ACARA SERAH TERIMA (BAST) Pekerjaan."
    )
    hasil = _rapikan(PASAL_PEMERIKSAAN, {"Nomor Pasal": "Pasal 12(3)", "Isi Klausul": ayat3})
    assert hasil[0] == ("Pasal 12(3)", ayat3)  # keluaran LLM tidak ditimpa
    assert [r for r, _ in hasil[1:]] == ["Pasal 12 ayat (2)"]  # ayat (3) tidak digandakan
    assert "(BARD)" in hasil[1][1] and hasil[1][1].startswith("(2) Apabila")  # salinan apa adanya


def test_syarat_tagihan_dan_klausul_di_luar_topik_dibuang():
    hasil = _rapikan(
        "",
        {"Nomor Pasal": "6", "Isi Klausul": "Berdasarkan ketentuan sebagai berikut :"},
        {
            "Nomor Pasal": "4.b",
            "Isi Klausul": "Pembayaran dilakukan setelah pekerjaan selesai dibuktikan dengan BAST.",
        },
    )
    assert hasil == []
    # Ayat (4) di pasal pemeriksaan menyebut BAUT, tapi isinya syarat pembayaran.
    assert all("Pembayaran" not in t for _, t in _rapikan(PASAL_PEMERIKSAAN))


def test_bapp_di_pasal_lain_tidak_ditambahkan():
    """Kasus nyata kontrak pengadaan lisensi: BAPP disebut di Definisi, Jangka Waktu, dan
    Kewajiban Mitra. Itu bukan klausul serah terima; LLM yang memutuskan."""
    markdown = (
        "## PASAL 1 DEFINISI\n- b. BAPP (Berita Acara Penerimaan Pekerjaan) adalah pernyataan "
        "tertulis Para Pihak.\n## PASAL 6 JANGKA WAKTU\n- (1) Jangka waktu 30 hari kalender "
        "sampai dengan ditandatanganinya BAPP.\n"
    )
    assert _rapikan(markdown) == []


def test_butir_bast_dan_baut_nota_pesanan_tidak_dianggap_sama():
    """Dua butir penandatangan memakai kalimat yang hampir sama; yang membedakan hanya berita
    acaranya. Nomor butir tidak ditebak (tata letak OCR bisa memindahkannya)."""
    pejabat = (
        "dari pihak Pemesan cq. Manager Contoh atau Pejabat yang memiliki tugas dan tanggung "
        "jawab dalam melaksanakan sebagian atau secara keseluruhan fungsi-fungsi delivery"
    )
    bast = f"a. BERITA ACARA SERAH TERIMA (BAST) {pejabat} dan dari pihak PT Contoh cq. Direktur."
    baut = (
        f"b. Berita Acara Uji Terima (BAUT) dan Berita Acara Rekonsiliasi Delivery (BA Rekon "
        f"Delivery) {pejabat} dan dari pihak PT Contoh cq. Manager Teknik."
    )
    markdown = f"11. Bertindak sebagai penanda tangan Berita Acara :\n   - {bast}\n   - {baut}\n"
    assert _rapikan(markdown, {"Nomor Pasal": "11.a", "Isi Klausul": bast}) == [
        ("11.a", bast),
        (None, baut),
    ]


def test_halaman_berulang_tidak_menggandakan_baris():
    baris = "- BAUT (Berita Acara Uji Terima) & BARD : Manager Contoh TR {} atau pejabat pengganti"
    markdown = "\n".join(baris.format(x) for x in ("I", "1", "|"))
    assert len(_rapikan(markdown)) == 1


def test_serah_terima_bertahap_dilengkapi_dari_pasal_serah_terima():
    ayat = "(2) Serah terima pekerjaan dapat dilakukan secara bertahap per lokasi."
    markdown = f"## Pasal 8 SERAH TERIMA PEKERJAAN\n- {ayat}\n"
    assert _rapikan(markdown) == [("Pasal 8 ayat (2)", ayat)]


def test_kalimat_penugasan_lingkup_dibuang_dari_syarat_serah_terima():
    lingkup = (
        "PIHAK PERTAMA menyerahkan Pengadaan Add-On Contoh kepada PIHAK KEDUA, "
        "sebagaimana PIHAK KEDUA menerima penyerahan pekerjaan tersebut dari PIHAK PERTAMA."
    )
    syarat_asli = (
        "PIHAK KEDUA menerima penyerahan pekerjaan setelah uji terima (BAUT) "
        "dinyatakan lengkap dengan BAST."
    )
    hasil = _rapikan(
        "",
        {"Nomor Pasal": "Pasal 2 ayat (1)", "Isi Klausul": lingkup},
        {"Nomor Pasal": "Pasal 8 ayat (2)", "Isi Klausul": syarat_asli},
    )
    assert hasil == [("Pasal 8 ayat (2)", syarat_asli)]


# Salinan contoh prompt. Kasus nyata (SPH BUT ke yayasan): Tujuan Surat terisi "Kepala Bagian
# Umum Dinas Contoh Kota Semarang" -- persis contoh SPH di prompt, tidak ada di dokumen.
from app.extractors.reconcile import buang_salinan_contoh  # noqa: E402

PROMPT_CONTOH = (
    'Contoh:\nKepada Yth. Kepala Bagian Umum Dinas Contoh Kota Semarang\n"Lokasi": "Semarang"'
)


def _sph_tujuan(tujuan):
    from app.schemas.sph import SPHExtractionSchema

    return SPHExtractionSchema.model_validate(
        {
            "Vendor": {"Nama Vendor": "PT Contoh"},
            "Nomor SPH": "01/SPH/2026",
            "Tanggal SPH": "1 Agustus 2026",
            "Tujuan Surat / Klien": tujuan,
            "Subtotal": 1,
            "Grand Total": 1,
        }
    )


def test_frasa_contoh_prompt_yang_tidak_ada_di_dokumen_dikosongkan():
    sph = _sph_tujuan("Kepala Bagian Umum Dinas Contoh Kota Semarang")
    dibuang = buang_salinan_contoh(sph, "Kepada Yth. Panitia Pengadaan Yayasan Lain", PROMPT_CONTOH)
    assert sph.tujuan_surat is None
    assert dibuang == ["Tujuan Surat / Klien"]


def test_frasa_yang_juga_ada_di_dokumen_dibiarkan():
    sph = _sph_tujuan("Kepala Bagian Umum Dinas Contoh Kota Semarang")
    teks = "Kepada Yth. Kepala Bagian Umum Dinas Contoh Kota Semarang"
    assert buang_salinan_contoh(sph, teks, PROMPT_CONTOH) == []
    assert sph.tujuan_surat == "Kepala Bagian Umum Dinas Contoh Kota Semarang"


def test_nilai_pendek_yang_kebetulan_sama_dengan_contoh_dibiarkan():
    """'Semarang', '12 Bulan', '14 hari kalender' bisa memang benar walau ditulis lain."""
    sph = _sph_tujuan("Semarang")
    assert buang_salinan_contoh(sph, "Dokumen lain", PROMPT_CONTOH) == []


def test_penjaga_salinan_contoh_terpasang_di_ketiga_jenis_dokumen():
    import inspect

    sumber = "".join(
        inspect.getsource(m)
        for m in (
            OllamaExtractor.extract_contract,
            OllamaExtractor.extract_sph,
            OllamaExtractor.extract_bast,
        )
    )
    assert sumber.count("buang_salinan_contoh(") == 3


def test_kelengkapan_pasal_meterai_dokumen_pendukung_permil_dan_daftar_nomor():
    from app.extractors.reconcile import (
        lengkapi_bea_meterai,
        lengkapi_daftar_pasal_kontrak,
        normalisasi_permil_penalti,
        rapikan_dokumen_pendukung,
    )

    kontrak = ContractExtractionSchema.model_validate(
        {
            "Pihak Pertama": {"Nama Perusahaan": "PT PEMBERI CONTOH"},
            "Pihak Kedua": {"Nama Perusahaan": "PT PELAKSANA CONTOH"},
            "Daftar Nomor Kontrak": [
                "01/HK/CONTOH/2026",
                "K. TEL.010222/HK.810/T1R-0D000000/2025",
            ],
            "Persentase Sanksi/Penalti": "1% (satu permil) per hari, maks 5%",
            "Dokumen Pendukung": [
                {
                    "Nama Dokumen": (
                        "Surat TELKOM Nomor : TEL.1421C/LG.210/T1R-0D000000/2024 perihal Penetapan"
                    ),
                    "Nomor Dokumen": None,
                },
                {
                    "Nama Dokumen": "Berita Acara Rapat tanggal 27 Desember 2024",
                    "Nomor Dokumen": "27 Desember 2024",
                },
            ],
        }
    )
    assert kontrak.daftar_nomor_kontrak[1] == "K.TEL.010222/HK.810/T1R-0D000000/2025"

    normalisasi_permil_penalti(kontrak)
    assert kontrak.persentase_penalti == "1‰ (satu permil) per hari, maks 5%"

    rapikan_dokumen_pendukung(kontrak)
    assert kontrak.dokumen_pendukung[0].nomor_dokumen == "TEL.1421C/LG.210/T1R-0D000000/2024"
    assert kontrak.dokumen_pendukung[1].nomor_dokumen is None

    md_pasal = "\n".join(f"## Pasal {i} JUDUL PASAL {i}" for i in range(1, 24))
    md = md_pasal + "\n\nMETERAI\nTEMPEL\nA7F4EAMX368070275\n"
    lengkapi_daftar_pasal_kontrak(kontrak, md)
    assert len(kontrak.daftar_pasal_kontrak) == 23
    assert kontrak.daftar_pasal_kontrak[22].nomor_pasal == "23"

    lengkapi_bea_meterai(kontrak, md)
    assert kontrak.informasi_bea_meterai == "A7F4EAMX368070275"


def test_enrich_item_columns_menolak_spesifikasi_dan_keterangan_redundan(monkeypatch):
    from app.schemas.contract import ItemBarangPekerjaan

    item = ItemBarangPekerjaan.model_validate(
        {
            "Deskripsi Item/Barang/Pekerjaan": "Fortigate 200F",
            "volume": 1.0,
            "unit": "Paket",
            "Harga Satuan": 1000.0,
            "Jumlah Harga": 1000.0,
        }
    )
    ex = OllamaExtractor()
    ex._doc_text = "tabel item"
    ex._system_prompt = "sys"
    monkeypatch.setattr(
        ex,
        "_ask_json",
        lambda *_a, **_k: {
            "rows": [
                {
                    "no": 1,
                    "Spesifikasi": "Paket",
                    "Periode/Durasi": "12",
                    "Keterangan": "Fortigate 200F",
                }
            ]
        },
    )
    ex._enrich_item_columns([item], "deskripsi")
    assert item.spesifikasi is None
    assert item.keterangan is None
    assert item.periode == "12"


def test_enrich_item_columns_melewati_llm_jika_allowed_attrs_sudah_terisi(monkeypatch):
    from app.schemas.contract import ItemBarangPekerjaan

    item = ItemBarangPekerjaan.model_validate(
        {
            "Deskripsi Item/Barang/Pekerjaan": "Fortigate 200F",
            "volume": 1.0,
            "unit": "Paket",
            "Periode/Durasi": "12",
            "Harga Satuan": 1000.0,
            "Jumlah Harga": 1000.0,
        }
    )
    ex = OllamaExtractor()
    ex._doc_text = "tabel item"
    ex._system_prompt = "sys"
    dipanggil = False

    def _gagal(*_a, **_k):
        nonlocal dipanggil
        dipanggil = True
        return {}

    monkeypatch.setattr(ex, "_ask_json", _gagal)
    ex._enrich_item_columns([item], "deskripsi", allowed_attrs=("periode",))
    assert not dipanggil
    assert item.spesifikasi is None
    assert item.keterangan is None


def test_enrich_item_columns_hanya_minta_atribut_dalam_allowed_attrs(monkeypatch):
    from app.schemas.contract import ItemBarangPekerjaan

    item = ItemBarangPekerjaan.model_validate(
        {
            "Deskripsi Item/Barang/Pekerjaan": "Pelatihan IT",
            "volume": 1.0,
            "unit": "Paket",
            "Periode/Durasi": "12",
            "Harga Satuan": 1000.0,
            "Jumlah Harga": 1000.0,
        }
    )
    ex = OllamaExtractor()
    ex._doc_text = "tabel item"
    ex._system_prompt = "sys"
    tasks = []

    def _mock_ask(_sys, _doc, task):
        tasks.append(task)
        return {
            "rows": [
                {
                    "no": 1,
                    "Spesifikasi": "Sertifikasi BNSP",
                    "Keterangan": "seharusnya diabaikan",
                }
            ]
        }

    monkeypatch.setattr(ex, "_ask_json", _mock_ask)
    ex._enrich_item_columns([item], "deskripsi", allowed_attrs=("periode", "spesifikasi"))
    assert len(tasks) == 1
    assert "Spesifikasi" in tasks[0]
    assert "Keterangan" not in tasks[0]
    assert item.spesifikasi == "Sertifikasi BNSP"
    assert item.keterangan is None
