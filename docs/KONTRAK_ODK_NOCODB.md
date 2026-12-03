# Kontrak data ODK Central <-> NocoDB (bukti lapangan)

Menjawab tiga pertanyaan yang selama ini menggantung: **bagaimana ODK tahu baris BoQ mana
yang dibuktikan**, **bagaimana foto dan isian formulir masuk ke tabel**, dan **siapa yang
me-review**. Tabel tujuan: `site_visit`, `evidence_unit`, `evidence_file`, `evidence_rule`
(dol-schema `companion-2026.11.3`). Pemilik formulir dan compiler: Network Engineer; pemilik
penggerak: RPA (n8n). AI Engineer menyediakan bentuk datanya di sini.

## Prinsip

1. **Teknisi memilih, tidak mengetik.** Proyek dan baris BoQ dipilih dari daftar yang
   diunggah n8n ke ODK Central (Entity List / CSV). Nomor seri di-scan barcode.
2. **ODK Central hanya kotak masuk.** Review foto dilakukan PM **di NocoDB**, bukan di
   Central, supaya keputusan ada di satu tempat (kolom `review_status` milik PM).
3. **Berkas tidak disimpan di NocoDB.** Foto diunduh dari Central, disimpan ke object storage
   (MinIO/S3/Drive), dan NocoDB menyimpan `file_url` + `file_sha256`.
4. **Aturan foto adalah data.** `evidence_rule` (Network) menentukan foto apa wajib per
   jenis kegiatan dan jenis bukti; XLSForm membaca pilihan `shot_type` dari sana.

## Alur

```
contract_item / procurement_item (NocoDB)        evidence_rule (Network, NocoDB)
            │ n8n: bangkitkan Entity List                 │ pilihan shot_type
            ▼                                             ▼
   ODK Central: Entity "boq_proyek"  ◀───────  XLSForm dol-odk  ◀── Teknisi (Collect)
            │ n8n/pyODK: tarik kiriman baru (OData, filter submissionDate)
            ▼
   dol-bast-compiler POST /api/v1/evidence/normalisasi
            │ unduh lampiran → object storage → sha256, EXIF, ketajaman, decode barcode
            ▼
   n8n → NocoDB: site_visit → evidence_unit → evidence_file (upsert, insert_order)
            │
            ▼
   PM review di NocoDB (Gallery per unit)  →  view kelengkapan_unit, kesiapan_bast
```

## 1. Entity List `boq_proyek` (NocoDB -> ODK)

Dibangkitkan n8n untuk setiap proyek yang kontraknya `terverifikasi_pm` (atau permintaan
pengadaan berstatus `po_terbit`). Satu baris per baris BoQ.

| Properti Entity | Sumber NocoDB | Contoh |
|---|---|---|
| `label` | `description` + volume + satuan | `Switch 24 port PoE (2 unit)` |
| `project_ref` | `contract.mybhakti_project_ref` | `PRJ-2026-031` |
| `contract_item_id` | `contract_item.id` | `184` |
| `procurement_item_id` | `procurement_item.id` (untuk pengadaan) | `57` |
| `evidence_kind` | `*_item.evidence_kind` (diisi PM) | `perangkat_ber_sn` |
| `activity` | `instalasi` bila kontrak; `pengadaan` bila PO | `instalasi` |

Baris BoQ tanpa `evidence_kind` **tidak** masuk daftar: PM harus mengisinya dulu (ini gerbang
ALUR 1.5). Entity diperbarui setiap kali daftar berubah (pyODK `entities.update`).

## 2. Formulir ODK (`dol-odk`): field yang wajib ada

| Field XLSForm | Tipe | Mengisi kolom |
|---|---|---|
| `project_ref` | `select_one_from_file boq_proyek.csv` (unik per proyek) | `site_visit.mybhakti_project_ref` |
| `activity_type` | select_one (pengadaan/instalasi/pemeliharaan) | `site_visit.activity_type` |
| `site_name`, `pic_name`, `technician_name` | text | `site_visit.*` |
| `location` | geopoint | `site_visit.gps_lat/lon/accuracy_m` |
| `signature_tech`, `signature_pic` | image (signature) | `*_signature_url` |
| **repeat `unit`** | | satu `evidence_unit` per putaran |
| ├ `boq_item` | select_one dari Entity, disaring `project_ref` | `contract_item_id` / `procurement_item_id`, `component_label` |
| ├ `serial_number` | barcode | `evidence_unit.serial_number` |
| ├ `mac_address`, `brand_model` | text | `evidence_unit.*` |
| ├ **repeat `photo`** | | satu `evidence_file` per putaran |
| │ ├ `shot_type` | select_one dari `evidence_rule` (disaring activity + evidence_kind) | `evidence_file.shot_type` |
| │ └ `image` | image | `evidence_file.file_url` (setelah diunggah ke storage) |
| **repeat `site_photo`** | foto per lokasi (jasa, bersama PIC) | `evidence_file` dengan `evidence_unit_id` kosong |
| `document_upload` | file (PDF laporan/BA uji terima) + `requirement_ref` | `evidence_file.shot_type = dokumen/laporan`, `requirement_id` |

Versi formulir (`form_version`) disimpan ke `site_visit.odk_form_version`: bila aturan evidence
berubah setelah addendum, kiriman lama tetap dinilai dengan aturan saat ia dibuat.

## 3. Pemetaan kiriman -> payload (dibuat compiler, dikirim n8n)

Kunci anti-dobel: `odk_instance_id` (kiriman), `odk_row_id` (baris repeat), dan
(`site_visit_id`, `odk_attachment_name`) untuk berkas. Sinkron ulang = pembaruan.

```json
{
  "site_visit": [{
    "odk_instance_id": "uuid:3f2…", "mybhakti_project_ref": "PRJ-2026-031",
    "contract_id": 12, "activity_type": "instalasi", "site_name": "Dinas X",
    "gps_lat": -6.9147, "gps_lon": 107.6098, "gps_accuracy_m": 4.8,
    "visited_at": "2026-11-20T09:12:00+07:00", "technician_name": "…", "pic_name": "…",
    "odk_form_id": "dol_evidence", "odk_form_version": "2026111401"
  }],
  "evidence_unit": [{
    "_site_visit_ref": "uuid:3f2…", "odk_row_id": "uuid:3f2…/unit[1]",
    "contract_item_id": 184, "component_label": "Switch 24 port PoE",
    "serial_number": "FDO2345X1AB", "auto_check_notes": null
  }],
  "evidence_file": [{
    "_site_visit_ref": "uuid:3f2…", "_evidence_unit_ref": "uuid:3f2…/unit[1]",
    "odk_attachment_name": "1763600000001.jpg", "shot_type": "label_sn",
    "file_url": "s3://dol-evidence/PRJ-2026-031/uuid-3f2/1763600000001.jpg",
    "file_sha256": "…", "mime_type": "image/jpeg", "file_size_bytes": 2310441,
    "taken_at": "2026-11-20T09:05:31+07:00", "exif_lat": -6.9146, "exif_lon": 107.6099,
    "decoded_sn": "FDO2345X1AB", "sharpness_score": 312.4
  }]
}
```

Payload ini divalidasi dengan `dol-schema/generated/payload.schema.json` (ajv di n8n) sebelum
dikirim. Kolom `review_*` **tidak boleh** ada di payload: milik PM.

## 4. Cek otomatis (mesin menandai, PM memutuskan) -> `auto_check_notes`

| Cek | Cara | Catatan |
|---|---|---|
| Kelengkapan foto per unit | view `kelengkapan_unit` | aturan dari `evidence_rule` |
| Buram | `sharpness_score` (variance of Laplacian) di bawah ambang | ambang disepakati Network + PM dari sampel |
| SN cocok | `decoded_sn` (barcode di foto) vs `serial_number` (scan) | deterministik |
| SN unik | `serial_number` sama di unit lain lintas proyek | tanda, bukan tolak |
| Foto dipakai ulang | `file_sha256` sama di dua unit | |
| Lokasi | jarak geopoint ke titik lokasi kontrak > radius | titik di-pin PM sekali per lokasi |
| Tanggal | `taken_at` di luar masa kontrak | peringatan |

## 5. Review PM di NocoDB (Community Edition)

- **Gallery** `Berkas Evidence` per Unit Evidence (Link + Lookup nama komponen & SN).
- **Grid** `Unit Evidence` dengan Rollup jumlah berkas diterima/menunggu/ditolak.
- Tombol **Run Webhook** "Minta foto ulang": n8n membuat tugas untuk teknisi dari unit yang
  `ditolak` beserta `review_note`.
- **Map view** `Kunjungan Lapangan` untuk melihat koordinat kembar.
- Status per PM: satu view terkunci per PM dengan filter nama (filter *current user* berbayar).

## Yang masih harus diputuskan Network Engineer

1. Object storage yang dipakai (MinIO lokal vs Drive) dan siapa yang memegang kredensialnya.
2. Ambang `sharpness_score` dan radius lokasi, dari 20-30 foto contoh.
3. Isi awal `evidence_rule` (usulan ada di `dol-schema/docs/WORKSHOP_SKEMA.md` bagian 2).
