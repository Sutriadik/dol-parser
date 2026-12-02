"""
Unit tests untuk OCR Text Cleaner module.
"""

import os
import sys

import pytest

# Ensure app can be imported
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.parsers.text_cleaner import (
    clean_footer_noise,
    clean_ocr_line,
    clean_ocr_text,
    fix_common_ocr_typos,
    fix_missing_spaces,
    fix_number_formatting,
    normalize_entity_casing,
    normalize_whitespace,
)


class TestFixCommonOCRTypos:
    def test_number_letter_confusion(self):
        assert "Nomor" in fix_common_ocr_typos("Nom0r")
        assert "Oracle" in fix_common_ocr_typos("0racle")
        assert "Oracle" in fix_common_ocr_typos("Oracie")

    def test_mixed_casing_entities(self):
        assert "UNIVERSITAS" in fix_common_ocr_typos("UNIvERsITAs")
        assert "TELKOM" in fix_common_ocr_typos("TELkOM")
        assert "BHAKTI" in fix_common_ocr_typos("BHAKTi")
        assert "TEKNOVASI" in fix_common_ocr_typos("TEKNOvASI")

    def test_huruf_kecil_berbentuk_kapital_di_kata_kapital(self):
        # OCR membaca "W" kapital sebagai "w" karena bentuknya sama; berlaku untuk kata apa pun,
        # bukan hanya yang tercatat di kamus.
        assert fix_common_ocr_typos("PERJANJIAN KERJAsAMA") == "PERJANJIAN KERJASAMA"
        assert fix_common_ocr_typos("SURAT PERNYATAAN JAMINAN KEwAJIBAN") == (
            "SURAT PERNYATAAN JAMINAN KEWAJIBAN"
        )

    def test_huruf_kecil_lain_di_kata_kapital_dibiarkan(self):
        # "a" kecil bentuknya beda dari "A": kemungkinan besar memang ditulis begitu.
        assert fix_common_ocr_typos("model LLaMA dan PPh") == "model LLaMA dan PPh"

    def test_kamus_tidak_memecah_kata_yang_lebih_panjang(self):
        """Dulu "REGIONALI" diganti di tengah kata: "REGIONALISASI" jadi "REGIONAL ISASI"."""
        assert fix_common_ocr_typos("REGIONALISASI") == "REGIONALISASI"
        assert fix_common_ocr_typos("TELKOM REGIONALI") == "TELKOM REGIONAL I"
        assert fix_common_ocr_typos("TELKOMREGIONALI") == "TELKOM REGIONAL I"
        assert fix_common_ocr_typos("LampiranII") == "Lampiran II"
        # Garis bawah markdown (teks miring) bukan bagian kata: "\\w" menganggapnya huruf, jadi
        # baris tanda tangan "_... TELKOM REGIONALI_" sempat tidak diperbaiki.
        assert fix_common_ocr_typos("_NAMA SM TELKOM REGIONALI_") == "_NAMA SM TELKOM REGIONAL I_"

    def test_ejaan_asli_dokumen_tidak_dibetulkan(self):
        """Salah ketik penulis dokumen bukan salah baca OCR. Golden mencatat teks apa adanya
        ("Standart", "Acess"), dan PM membandingkan dengan PDF, bukan dengan kamus."""
        for teks in (
            "Oracle Database Standart Edition 2",
            "Acess Point",
            "Ordering Progam",
            "Procesor 8 core",
            "tersebut diatas",
            "dibawah ini",
        ):
            assert fix_common_ocr_typos(teks) == teks

    def test_rp_bertitik_tidak_digandakan(self):
        assert fix_common_ocr_typos("sebesar Rp. 166.500.000") == "sebesar Rp. 166.500.000"

    def test_pihak_typos(self):
        assert "PIHAK" in fix_common_ocr_typos("PlHAK")
        assert "PIHAK" in fix_common_ocr_typos("PiHAK")

    def test_no_change_on_correct_text(self):
        text = "Nomor Kontrak Kerja Oracle Database"
        assert fix_common_ocr_typos(text) == text


class TestFixMissingSpaces:
    def test_number_before_capitalized_word(self):
        assert "29 Mei" in fix_missing_spaces("29Mei")
        assert "11 Kedaung" in fix_missing_spaces("11Kedaung")

    def test_lowercase_before_uppercase(self):
        assert "Informasi Universitas" in fix_missing_spaces("InformasiUniversitas")
        assert "Teknologi Informasi" in fix_missing_spaces("TeknologiInformasi")

    def test_rp_formatting(self):
        assert "sebesar Rp." in fix_missing_spaces("sebesarRp.")
        assert "Rp. 174" in fix_missing_spaces("Rp.174")

    def test_period_before_capital(self):
        assert "terlampir. Berdasarkan" in fix_missing_spaces("terlampir.Berdasarkan")

    def test_comma_spacing(self):
        result = fix_missing_spaces("Bandung,40257")
        assert ", " in result

    def test_colon_spacing(self):
        result = fix_missing_spaces("Alamat:Jl.")
        assert ": " in result

    def test_parenthesis_spacing(self):
        assert ") PIHAK" in fix_missing_spaces(")PIHAK")


class TestNormalizeEntityCasing:
    def test_universitas_telkom(self):
        result = normalize_entity_casing("universitas telkom")
        assert "UNIVERSITAS TELKOM" in result

    def test_pihak_pertama_kedua(self):
        result = normalize_entity_casing("pihak pertama memberikan")
        assert "PIHAK PERTAMA" in result

    def test_mixed_input(self):
        result = normalize_entity_casing("Universitas Telkom")
        assert "UNIVERSITAS TELKOM" in result


class TestNormalizeWhitespace:
    def test_multiple_spaces(self):
        assert normalize_whitespace("hello   world") == "hello world"

    def test_trailing_spaces(self):
        assert normalize_whitespace("  hello  ") == "hello"

    def test_multiple_newlines(self):
        result = normalize_whitespace("hello\n\n\n\n\nworld")
        assert result.count("\n") <= 2

    def test_tabs_replaced(self):
        assert normalize_whitespace("hello\tworld") == "hello world"

    def test_indentasi_list_bersarang_dipertahankan(self):
        # Dulu setiap baris di-strip() kiri-kanan: butir "a." di bawah ayat "(1)" kehilangan
        # indentasinya dan sejajar dengan induknya di markdown.
        teks = "- (1) Induk:\n  - a. Anak   satu;\n    - ii. Cucu\n   teks biasa"
        assert normalize_whitespace(teks) == (
            "- (1) Induk:\n  - a. Anak satu;\n    - ii. Cucu\nteks biasa"
        )


class TestFixNumberFormatting:
    def test_trailing_dash_removal(self):
        assert "166.500.000" in fix_number_formatting("166.500.000-")
        assert "166.500.000" in fix_number_formatting("166.500.000–")

    def test_preserve_normal_numbers(self):
        assert fix_number_formatting("166.500.000") == "166.500.000"

    def test_preserve_dash_between_numbers(self):
        # Should NOT remove dash between two numbers (date range)
        result = fix_number_formatting("2026-2027")
        assert result == "2026-2027"


class TestCleanFooterNoise:
    def test_campus_footer_removal(self):
        text = (
            "Main Campus Bangkit Building TelkomUniversity Jl.Telekomunikasi Terusan Buah "
            "BatuBandung 40257 West Java Indonesia www.telkomuniversity.ac.id"
        )
        result = clean_footer_noise(text)
        assert "Main Campus" not in result

    def test_url_standalone_removal(self):
        result = clean_footer_noise("www.telkomuniversity.ac.id")
        assert result.strip() == ""

    def test_preserve_normal_text(self):
        text = "Pihak Pertama memberikan pekerjaan kepada Pihak Kedua"
        assert clean_footer_noise(text) == text


class TestCleanOCRText:
    """Integration tests for the full cleaning pipeline."""

    def test_full_pipeline(self):
        dirty = "Nom0r : 123/ABC11/ABC-SET/2026 sebesarRp.166.500.000- UNIvERsITAs TELkOM"
        result = clean_ocr_text(dirty)

        assert "Nomor" in result
        assert "sebesar Rp." in result
        assert "166.500.000" in result
        assert "UNIVERSITAS TELKOM" in result

    def test_missing_spaces_in_pipeline(self):
        dirty = "29Mei 2026 InformasiUniversitas TeknologiInformasi"
        result = clean_ocr_text(dirty)

        assert "29 Mei" in result
        assert "Informasi Universitas" in result

    def test_empty_string(self):
        assert clean_ocr_text("") == ""
        assert clean_ocr_text(None) is None

    def test_clean_text_unchanged(self):
        clean = "Nomor Kontrak : 123/ABC11/ABC-SET/2026"
        result = clean_ocr_text(clean)
        # Should not significantly alter already clean text
        assert "123/ABC11/ABC-SET/2026" in result


class TestCleanOCRLine:
    def test_single_line(self):
        dirty = "Nom0r : 123/ABC11/ABC-SET/2026"
        result = clean_ocr_line(dirty)
        assert "Nomor" in result

    def test_whitespace_collapse(self):
        result = clean_ocr_line("hello   world   test")
        assert result == "hello world test"

    def test_empty_string(self):
        assert clean_ocr_line("") == ""
        assert clean_ocr_line(None) is None


class TestStripInvisibleAndControlChars:
    def test_strip_zero_width_chars(self):
        # Teks dengan zero-width space, ZWNJ, ZWJ, BOM
        dirty = "SURAT\u200b PERJANJIAN\u200c KERJASAMA\ufeff"
        assert clean_ocr_text(dirty) == "SURAT PERJANJIAN KERJASAMA"

    def test_strip_ascii_control_chars(self):
        # Karakter non-printable seperti \x00, \x07, \x1b
        dirty = "Klausul \x001 \x1bPembayaran"
        assert clean_ocr_text(dirty) == "Klausul 1 Pembayaran"


class TestPulihkanNamaPenandatangan:
    def test_pulihkan_nama_tertimpa_meterai_dari_mukadimah(self):
        from app.parsers.text_cleaner import pulihkan_nama_penandatangan

        teks = (
            "II. PT CONTOH MAKMUR diwakili secara sah oleh Siti RahmawatiJabatan Direktur "
            "selanjutnya disebut PIHAK KEDUA.\n\n"
            "PIHAK KEDUA\n\n"
            "Siti Rahmabrit\n"
            "Direktur"
        )
        hasil = clean_ocr_text(teks)
        assert "Siti Rahmawati\nDirektur" in hasil
        assert "Rahmabrit" not in hasil

        hasil_simbol = pulihkan_nama_penandatangan(
            "I. PT CONTOH diwakili oleh Siti Rahmawati, Jabatan Direktur.\n\n"
            "MITRA,\nMETERAI\nSITI RAHMAW@TI\nDirektur"
        )
        assert "SITI RAHMAWATI\nDirektur" in hasil_simbol

    def test_kontrol_negatif_orang_berbeda_dan_isi_pasal_tidak_diubah(self):
        from app.parsers.text_cleaner import pulihkan_nama_penandatangan

        teks = (
            "I. PT A diwakili oleh Budi Santoso, Jabatan Direktur.\n"
            "II. PT B diwakili oleh Indra Wijaya, Jabatan Direktur.\n"
            "III. PT C diwakili oleh Bagaskoro, Jabatan Direktur.\n\n"
            "PASAL 5 PEMBAYARAN\n"
            "Pekerjaan dilaksanakan sesuai ketentuan Pasal 5 tentang serah terima.\n\n"
            "PIHAK PERTAMA\nBudi Hartono\nDirektur\n\n"
            "PIHAK KEDUA\nIndra Lestari\nDirektur\n\n"
            "PIHAK KETIGA\nBagastama\nDirektur"
        )
        hasil = pulihkan_nama_penandatangan(teks)
        assert "Budi Hartono" in hasil
        assert "Indra Lestari" in hasil
        assert "Bagastama" in hasil
        assert "Budi Santoso" in hasil

    def test_pakta_integritas_halaman_akhir_memulihkan_ttd_sph_halaman_awal(self):
        from app.parsers.text_cleaner import pulihkan_nama_penandatangan

        teks_label_titik_dua = (
            "Hormat Kami, PT CONTOH TEKNOLOGI\n\n"
            "_Siti Rahmowati Direktur_\n\n"
            "PAKTA INTEGRITAS\n"
            "- Nama : Siti Rahmawati\n"
        )
        assert "_Siti Rahmawati Direktur_" in pulihkan_nama_penandatangan(teks_label_titik_dua)

        teks_kolom_pakta = (
            "Hormat Kami, PT CONTOH TEKNOLOGI\n\n"
            "_Siti Rahmowati Direktur_\n\n"
            "PAKTA INTEGRITAS\n"
            "- Nama\n\n"
            "Jabatan Siti Rahmawati Direktur\n"
        )
        assert "_Siti Rahmawati Direktur_" in pulihkan_nama_penandatangan(teks_kolom_pakta)

    def test_pulihkan_spk_multiline_bast_dan_sph_tanpa_mukadimah(self):
        from app.parsers.text_cleaner import pulihkan_nama_penandatangan

        spk = (
            "Nama\n\n: Andi Wijaya Saputra\n\n"
            "Jabatan\n\n: Direktur Operasional\n\n"
            "PIHAK PERTAMA\n\n"
            "Andi'WijayaSaputra Diektur Operasional\n"
        )
        assert "Andi Wijaya Saputra Diektur Operasional" in clean_ocr_text(spk)

        bast = (
            "Yang bertanda tangan:\n"
            "Nama : Andi Wijaya Saputra\n\n"
            "PIHAK PERTAMA\n"
            "X ANDI WIJAYA SAPUTR/\n"
            "Direktur\n"
        )
        hasil_bast = pulihkan_nama_penandatangan(bast)
        assert "ANDI WIJAYA SAPUTRA\nDirektur" in hasil_bast
        assert "SAPUTR/" not in hasil_bast

        sph = (
            "Hormat Kami, PT CONTOH TEKNOLOGI\n\n"
            "_Siti Rahmawati Direktur_\n\n"
            "Lampiran Harga\n"
            "Hormat Kami, PT CONTOH TEKNOLOGI\n\n"
            "_Siti Rahmafo - U Direktur_\n"
        )
        hasil_sph = pulihkan_nama_penandatangan(sph)
        assert "_Siti Rahmafo - U Direktur_" not in hasil_sph
        assert hasil_sph.count("_Siti Rahmawati Direktur_") == 2

    def test_tanpa_mukadimah_tidak_menimpa_salinan_bersih_dengan_salinan_terpotong(self):
        from app.parsers.text_cleaner import pulihkan_nama_penandatangan

        teks = (
            "Hormat Kami, PT CONTOH TEKNOLOGI\n\n"
            "Siti Rahmawat\nDirektur\n\n"
            "Hormat Kami, PT CONTOH TEKNOLOGI\n\n"
            "Siti Rahmawati\nDirektur\n"
        )
        hasil = pulihkan_nama_penandatangan(teks)
        assert "Siti Rahmawati\nDirektur" in hasil

    def test_normalisasi_simbol_permil_tanpa_mengubah_persen_biasa(self):
        from app.parsers.text_cleaner import fix_number_formatting

        teks = "Denda 1%e (satu permil) per hari dengan batas maksimum 5% dari harga."
        hasil = fix_number_formatting(teks)
        assert "1‰ (satu permil)" in hasil
        assert "5% dari harga" in hasil
        assert "0,5‰ permil" in fix_number_formatting("Denda 0,5% permil per hari.")


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
