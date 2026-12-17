# NocoDB di atas PostgreSQL (keputusan workshop 4a)

**Keputusan:** data Delivery Ops Layer disimpan di **PostgreSQL** yang dibuat dari
`dol-schema/generated/schema.sql`; NocoDB membacanya sebagai **sumber data eksternal** dan
menjadi layar PM. Bukan NocoDB murni.

**Kenapa.** Tabel yang dibuat lewat API NocoDB hanya punya kolom: tidak ada UNIQUE, CHECK, FK,
dan tidak ada VIEW. Dua jaminan inti sistem ini adalah view: `nilai_terverifikasi` (dokumen
hilir hanya memakai nilai yang diputuskan PM) dan `kesiapan_bast` (BAST hanya dirender bila
semua syarat terpenuhi). Keduanya baru ada di PostgreSQL. Sumber data eksternal PostgreSQL
tersedia di NocoDB Community Edition (`catatan-nocodb/nocodb-edisi-harga-batasan.md`).

## Apa yang berubah dibanding NocoDB murni

| Hal | NocoDB murni (sampai 10.7) | PostgreSQL + NocoDB eksternal |
|---|---|---|
| Membuat tabel | `make buat-base` lewat API meta | `psql -f schema.sql`, lalu NocoDB *Meta Sync* |
| UNIQUE / FK / CHECK | tidak ada; dijaga pusher | ditegakkan database |
| View verifikasi & gerbang BAST | tidak ada | ada; tampil di NocoDB sebagai tabel baca-saja |
| Relasi antar tabel | Link dibuat skrip | NocoDB membaca FK dan menampilkannya sebagai Link |
| Judul kolom Indonesia | dibuat skrip | **perlu diterapkan** (lihat Langkah 4) |
| Hapus baris anak basi | pusher | pusher (sama), ON DELETE dari FK ikut menjaga |
| Backup | ekspor NocoDB | `pg_dump` biasa |

## Langkah

1. **Jalankan PostgreSQL + NocoDB**

   ```bash
   cp .env.example .env            # bila belum; isi POSTGRES_PASSWORD
   docker compose -f docker-compose.yml -f docker-compose.postgres.yml up -d postgres nocodb
   ```

2. **Muat skema** (aman diulang: `CREATE TABLE IF NOT EXISTS`, `CREATE OR REPLACE VIEW`)

   ```bash
   docker compose -f docker-compose.postgres.yml exec -T postgres \
       psql -U dol -d dol -v ON_ERROR_STOP=1 < ../dol-schema/generated/schema.sql
   ```

   Tabel usulan (BAST, `schema_usulan.sql`) **jangan** dimuat sampai disepakati bersama RPA.

3. **Sambungkan NocoDB ke database `dol`**: Base baru -> *Data Sources* -> *New Data
   Source* -> PostgreSQL -> host `postgres`, port `5432`, database `dol`, user `dol`. Pilih
   *Meta Sync*. Semua tabel dan view muncul; view bersifat baca-saja (tepat: PM tidak boleh
   mengubah hasil perhitungan).

4. **Terapkan judul Indonesia & tampilan PM.** Pada sumber eksternal, judul kolom = nama
   teknis (`contract_number`), padahal pusher dan PM memakai judul (`Nomor Kontrak`). Jalankan:

   ```bash
   python scripts/nocodb_setup.py --apply-labels "Nama Base" --dry-run  # pratinjau dulu
   python scripts/nocodb_setup.py --apply-labels "Nama Base"            # terapkan judul + cetak NOCODB_TABLE_IDS
   python scripts/nocodb_setup.py --compare-schema                      # pastikan tidak ada selisih
   make buat-tampilan                                                   # Beranda PM, Antrean PM, grid verifikasi
   ```

   `--apply-labels` hanya mengubah judul tampilan NocoDB (`title` & `description`), tanpa
   mengubah nama fisik tabel/kolom di PostgreSQL, dan aman diulang.

5. **Arahkan pusher.** `.env`: `NOCODB_URL`, `NOCODB_API_TOKEN`, `NOCODB_BASE_ID`,
   `NOCODB_TABLE_IDS` dari `python scripts/nocodb_setup.py --list-tables`. Pusher tetap
   menulis lewat API NocoDB (bukan langsung ke PostgreSQL), supaya webhook, komentar, dan
   audit NocoDB tetap berjalan, dan supaya hanya ada **satu jalur tulis**.

6. **Uji jalur penuh**: `make uji-jobs FILE=sample_pdfs/<SPH>.pdf DOC_TYPE=sph`, lalu
   `psql -U dol -d dol -c "select * from document_review_status;"`.

## Aturan yang kini dijaga database, bukan kode

- `document.content_hash` UNIQUE: dokumen yang sama tidak pernah dobel.
- `(sph_id, line_no)` UNIQUE: pengiriman ulang memperbarui baris, tidak menambah.
- `field_review` hanya ditulis PM: FK `ON DELETE RESTRICT` dari keputusan ke baris rincian
  mencegah mesin menghapus baris yang sudah diputuskan.
- `kesiapan_bast.status = 'siap'` adalah satu-satunya syarat n8n memanggil render BAST.

## Pemulihan

- Skema berubah (versi dol-schema naik): muat ulang `schema.sql` (idempoten untuk tabel &
  view; kolom baru pada tabel yang sudah ada perlu `ALTER TABLE`, dicatat di CHANGELOG
  dol-schema), lalu *Meta Sync* di NocoDB.
- Backup: `docker compose -f docker-compose.postgres.yml exec -T postgres pg_dump -U dol dol > dol-$(date +%F).sql`.
