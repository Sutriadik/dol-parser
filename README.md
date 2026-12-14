# dol-parser: Parser & Ekstraktor Dokumen Project (Open ADE)

Membaca PDF **Kontrak/SPK dan SPH vendor** lalu mengeluarkan data terstruktur yang tertaut
ke kutipan sumbernya, siap masuk NocoDB untuk dikonfirmasi PM. BAST tidak dibaca di sini:
BAST disusun dol-bast-compiler (Network Engineer) dan dirender layanan RPA. Dari kontrak,
dol-parser hanya mengekstrak *aturan* BAST-nya (lampiran wajib, syarat serah terima, boleh
parsial). PDF yang terdeteksi BAST ditolak dengan HTTP 422.

Ini bagian **AI Engineer** dari Delivery Ops Layer, lapisan otomasi yang berdiri di
sebelah MyBhakti, bukan di dalamnya. Dua komponen lain dipegang rekan setim:
n8n/numbering (RPA Engineer) dan evidence/ODK (Network Engineer).

## Kenapa sistem ini ada

Invoice ke pelanggan baru bisa terbit setelah **BAST Pelanggan** diteken. Hari ini BAST sering
terlambat, walaupun barang sudah terpasang dan berfungsi. Sebabnya: data kontrak diketik ulang
di beberapa dokumen, SPH vendor yang formatnya berbeda-beda diketik ulang jadi tabel banding,
dan syarat lampiran dari kontrak baru ketahuan kurang saat BAST mau ditandatangani. Selama
BAST tertahan, uang perusahaan ikut tertahan.

```
Barang terpasang → Evidence & lampiran kontrak → BAST diteken → Invoice → Uang masuk
                    ↑ macet di sini
```

Repo ini menangani bagian hulunya: kontrak dibaca **sekali** di awal proyek, SPH dibaca setiap
penawaran masuk, dan hasilnya disimpan di satu tempat yang bisa dipakai tiga tim. PM tetap
memeriksa setiap field sebelum nilainya dipakai dokumen lain. Dampaknya belum diukur: angka
awal (menit mengetik ulang per SPH, jumlah BAST yang dikembalikan) belum dikumpulkan.

## Teknologi

| Lapisan | Dipakai | Catatan |
|---|---|---|
| Bahasa | Python 3.11 | |
| API | FastAPI + uvicorn | antrian job asinkron, satu dokumen pada satu waktu |
| Parsing PDF | Docling, PyMuPDF | PyMuPDF untuk teks native & profiling |
| OCR | RapidOCR (default) | alternatif: Apple Vision (`mac`), Tesseract |
| LLM | Qwen 2.5 7B (`qwen2.5:7b`) lewat Ollama | jalan lokal, dokumen tidak keluar dari mesin |
| Skema ekstraksi | Pydantic v2 | per jenis dokumen, di `app/schemas/` |
| Skema database | repo `dol-schema`, versi `companion-2026.12.1` | dipasang editable dari folder sebelah |
| Penyimpanan | NocoDB (API v2) | tempat PM mengonfirmasi per field |
| Orkestrasi | n8n | dipegang RPA Engineer, di luar repo ini |

Alur di dalam pipeline:

```
PDF ──> profiling ──> parsing+OCR ──> klasifikasi ──> ekstraksi LLM ──> validasi ──> bukti
                                                                                       │
                   companion_payload (tabel dol-schema) ──> n8n / pusher ──> NocoDB ──┘
                                                                              │
                                                     PM mengonfirmasi per field (Keputusan PM)
```

Bentuk datanya **tidak** didefinisikan di repo ini, melainkan di repo **`dol-schema`**
(folder sejajar). Kamus data berbahasa Indonesia: `../dol-schema/generated/KAMUS_DATA.md`.

---

## Mulai dari sini

**Prasyarat:** Python 3.11, [Ollama](https://ollama.com/download), ±6 GB ruang disk, dan
repo `dol-schema` di folder sejajar (`../dol-schema`).

```bash
python3.11 -m venv .venv311
make pasang                   # requirements.txt + pip install -e ../dol-schema

ollama pull qwen2.5:7b        # ~4.7 GB
ollama serve                  # biarkan jalan di terminal terpisah

cp .env.example .env          # lalu isi OPENADE_API_KEY dan kredensial NocoDB
```

### Proses satu dokumen

```bash
.venv311/bin/python run.py "dokumen.pdf"
```

Menghasilkan tiga berkas di `storage/outputs/`:

| Berkas | Isi | Dibaca oleh |
|---|---|---|
| `parsing/*.parse.md` | markdown hasil parsing | manusia |
| `parsing/*.parse.json` | blok + bounding box per halaman | debugging |
| `extraction/*.extract.json` | nilai field + bukti + skor | manusia, eval, `scripts/companion.py` |

Lalu ke NocoDB (setelah base dibuat, lihat [docs/SETUP_NOCODB.md](docs/SETUP_NOCODB.md)):

```bash
.venv311/bin/python scripts/companion.py --map storage/outputs/extraction/dokumen.extract.json
.venv311/bin/python scripts/companion.py --push storage/outputs/companion/dokumen.companion.json --dry-run
```

### Jalankan sebagai service

```bash
make serve            # http://localhost:8000/docs
curl -s localhost:8000/health | python -m json.tool
```

`status: "degraded"` = storage siap tapi Ollama mati.

---

## Dipanggil dari n8n

**Pakai `POST /api/v1/jobs`, bukan `/api/v1/process-all`.** Satu dokumen butuh 160–313
detik; endpoint sinkron akan timeout di n8n.

```bash
curl -X POST localhost:8000/api/v1/jobs \
  -H "X-API-Key: $OPENADE_API_KEY" \
  -F "file=@dokumen.pdf" \
  -F "callback_url=https://n8n.internal/webhook/abc"
# -> 202 {"job_id":"job-xxx","document_id":"doc-xxx","status":"queued"}
```

`document_id` adalah sidik isi berkas (sha256), dikembalikan **sebelum** dokumen diproses,
dan **sama dengan kunci baris Dokumen di NocoDB** (`content_hash`). Kirim PDF yang sama dua
kali → baris yang sama diperbarui, bukan baris kembar. Rangkaian node lengkapnya:
**[docs/INTEGRASI_N8N.md](docs/INTEGRASI_N8N.md)**.

### Alur ujung ke ujung

```mermaid
flowchart TB
    PDF["PDF Kontrak / SPK / SPH"] --> N8N["n8n"]
    N8N -- "POST /api/v1/jobs" --> API["FastAPI<br/>dol-parser"]
    API -- "202: job_id, document_id" --> N8N

    subgraph pipeline ["Pipeline, 160–313 detik per dokumen"]
        P1["Profiling"] --> P2["Docling + RapidOCR"]
        P2 --> P3["Klasifikasi"]
        P3 --> P4["Ekstraksi LLM<br/>qwen2.5:7b"]
        P4 --> P5["Validasi aturan bisnis"]
        P5 --> P6["Bukti per field"]
        P6 --> P7["Pemeta companion<br/>ke tabel dol-schema"]
    end

    API --> P1
    P7 -- "callback: companion_payload" --> N8N
    N8N -- "POST /api/v2/tables/.../records" --> DB[("NocoDB")]
    P7 -. "jalur alternatif: NOCODB_PUSH_ENABLED=1<br/>validate_payload dari dol-schema" .-> DB
    DB --> PM["PM mengonfirmasi per field"]
```

dol-schema ikut di dua titik. Pemeta companion memakai nama tabel & kolomnya untuk menyusun
`companion_payload`, dan `build_companion_payload()` menjalankan `validate_payload` serta gerbang
mutu `app/companion/mutu.py` (di samping pemeriksaan ulang pada `NOCODB_PUSH_ENABLED=1` dan
`scripts/companion.py --push`) sebelum payload dikembalikan ke API/n8n. Untuk validasi di luar
Python (n8n `ajv` maupun compiler BAST), `dol-schema` juga menyediakan `generated/payload.schema.json`
(JSON Schema draft 2020-12).

---

## Aturan yang ditegakkan kode ini

1. **Hasil ekstraksi tidak pernah otomatis dipakai.** Nilai sistem (Hasil Ekstraksi) dan
   keputusan PM (Keputusan PM) adalah tabel terpisah; pipeline ditolak bila mencoba menulis
   ke tabel PM. Dokumen hilir hanya memakai nilai yang dikonfirmasi PM (view
   `nilai_terverifikasi` di dol-schema, dibaca langsung oleh compiler/n8n).
2. **Dokumen yang sudah mulai diperiksa PM tidak ditimpa.** Pusher menolak mengirim ulang
   dokumen yang sudah punya Keputusan PM, kecuali diminta (`--timpa-yang-direview`).
3. **Tidak ada nilai karangan.** Nilai yang tidak terbaca dikirim kosong; tidak ada kota,
   penandatangan, atau hasil uji bawaan. Sistem juga tidak menghitung nilai yang tidak
   tertulis di dokumen (mis. PPN dari total − subtotal).
4. **MyBhakti tidak pernah disentuh.** Klien/Vendor/Proyek/PO hanya kolom rujukan
   `mybhakti_*_ref` yang diisi n8n: pipeline tidak pernah mengirimnya, supaya isian n8n
   tidak terhapus saat proses ulang.
5. **Baseline diukur sebelum apa pun diubah.** `eval/` membandingkan hasil terhadap golden
   set; golden yang belum dikoreksi manusia tidak ikut dihitung.

### Status bukti per field

Setiap field keluar dengan status yang menyatakan **seberapa kuat buktinya di dokumen**,
bukan apakah nilainya benar. Persetujuan tetap milik PM.

| Di pipeline | Tampil di NocoDB | Artinya | Prioritas review |
|---|---|---|---|
| `AUTO_VERIFIED` | `bukti_kuat` | ditemukan persis di dokumen, lolos semua aturan | rendah; **harga tetap wajib dicek** |
| `AUTO_ACCEPTED` | `bukti_cukup` | bukti kuat tapi tidak persis | rendah |
| `REVIEW_REQUIRED` | `perlu_dicek` | bukti lemah, atau ada aturan yang memberi peringatan | sedang |
| `UNSUPPORTED` | `tidak_ada_di_dokumen` | **nilai tidak ditemukan di satu blok pun** | **tertinggi** |
| `CONFLICT` | `bertentangan` | melanggar aturan konsistensi | tinggi |
| `MISSING` | `kosong` | tidak terisi | - |

`bukti_kuat` memeriksa **keberadaan**, bukan **peran**: nomor kontrak yang salah tetap
`bukti_kuat` bila nomor lain di dokumen kebetulan sama. Karena itu namanya tidak memakai
kata "terverifikasi".

Di samping status, dua angka pendamping ikut masuk NocoDB (sejak `companion-2026.10.5`):

- **Skor Keyakinan** per field (0–1): gabungan skor bukti, mutu teks sumber, dan hasil
  aturan validasi. Dipakai untuk mengurutkan antrean PM; tidak menentukan status.
- **Mutu Pembacaan** per dokumen (`buruk`/`cukup`/`baik`/`sangat_baik`): nilai mutu dari
  laporan *confidence* Docling. Ikut menilai layout, jadi ini petunjuk, bukan ukuran salah
  baca: PDF digital yang teksnya utuh pernah bernilai `cukup`.

Sejak `companion-2026.10.6` setiap field juga membawa **Alasan Status**: pesan aturan yang
membuat field itu ditandai, misalnya subtotal + PPN yang tidak sama dengan total. Dulu
alasannya hanya ada di Catatan Validasi dokumen, jadi PM harus membuka tabel lain untuk tahu
kenapa satu baris di antreannya berstatus `perlu_dicek`.

### Pemeriksaan yang tidak bergantung pada LLM

Tiga pemeriksaan ini menangkap kesalahan yang tidak terlihat dari skor bukti, karena bukti
dicari di teks yang sama dengan yang dibaca LLM.

- **Teks tersembunyi.** Profiler membandingkan render halaman sebelum dan sesudah teksnya
  dihapus. Teks yang tidak mengubah satu piksel pun tidak terlihat oleh PM (ditimpa kotak,
  warnanya sama dengan latar, atau di luar halaman). Teks itu dibuang dari salinan PDF yang
  dibaca parser, lalu PM mendapat peringatan di Catatan Validasi. Kasus nyata: SPH vendor
  yang baris PPN dan totalnya ditimpa kotak putih; sebelumnya Grand Total terisi angka yang
  tidak tampak di halaman. Dari 107 PDF contoh, 4 berkas memuat teks seperti ini.
- **Bacaan kedua untuk identifier di halaman scan.** Nomor dokumen, NPWP, dan rekening yang
  berstatus `bukti_kuat`/`bukti_cukup` dibaca ulang oleh Tesseract dari potongan gambarnya.
  Bila hasilnya berbeda, status turun ke `perlu_dicek` dan bacaan Tesseract ditulis di Alasan
  Status. Nilainya tidak pernah diganti. Nominal tidak ikut diperiksa: Tesseract membaca
  tabel bergaris dengan buruk, dan nominal sudah dijaga aturan aritmetika serta terbilang.
- **Wakil kedua pihak.** Bila nama perwakilan Pihak Pertama dan Pihak Kedua mirip dan
  jabatannya sama, keempat field itu ditandai. Pola ini muncul saat blok tanda tangan dua
  kolom diratakan OCR dan penandatangannya tertukar.

### Membaca tabel harga

Item diambil dari tabel markdown secara deterministik; LLM tidak mengetik ulang tabel. Pola
yang sudah ditangani, semuanya dari dokumen nyata:

- **Sel harga gabungan.** Satu item bisa punya beberapa sub-baris (misalnya tiga kode
  produk) dengan satu sel harga yang digabung. Docling menyalin sel itu ke setiap sub-baris,
  jadi harganya terhitung berkali-kali. Sub-baris yang nomor dan harga satuannya sama
  disatukan, tetapi hanya bila jumlahnya kemudian cocok dengan nominal yang tertulis di
  dokumen: subtotal, atau total yang sudah termasuk PPN 10–12%.
- **Salinan tabel.** Bundel kontrak sering memuat tabel harga yang sama dua-tiga kali. Yang
  dipakai satu salinan yang jumlahnya cocok dengan nominal tertulis.
- **Kolom yang mirip.** "Total Qty" adalah volume, bukan harga. Baris bertulisan `Free` atau
  `0` adalah item bernilai nol, bukan judul kelompok. Baris Jumlah, GRAND TOTAL, dan PPN
  bukan item.
- **Baris yang tidak lengkap.** Baris bernomor dengan volume tapi tanpa harga adalah item
  tanpa harga, bukan judul kelompok. Baris bernomor yang berharga tetap dihitung walau
  uraiannya tidak terbaca; uraiannya dikosongkan untuk diisi PM. Dua nominal yang tertempel
  OCR dalam satu sel (`5.000.00050.000.000`) dipisah ke harga satuan dan jumlah; di luar
  tabel, angka dengan grup ribuan rusak dianggap tidak terbaca.
- **Subtotal salah kolom.** Baris Subtotal di tabel bulanan bisa memuat dua angka (kolom
  bulanan dan kolom total). Bila LLM mengambil angka yang jumlahnya tidak sama dengan item,
  subtotal diganti angka lain di baris yang sama yang cocok dengan jumlah item.

Belum tertangani: tabel yang terpotong atau hilang saat parsing. Aturan jumlah item
menandai kasus ini, jadi harga item dan subtotalnya muncul sebagai `perlu_dicek`.

---

## Peta kode

| Folder | Isi |
|---|---|
| `app/ingestion/` | profiling PDF: scan atau teks native, perlu OCR atau tidak |
| `app/parsers/` | Docling, tabel, pembersih teks, render markdown |
| `app/document_ir/` | representasi antara yang seragam untuk semua parser |
| `app/services/` | klasifikasi dokumen, orkestrasi pipeline, antrian job |
| `app/extractors/` | prompt & klien Ollama, ekstraktor deterministik (tanggal, angka) |
| `app/schemas/` | skema Pydantic **ekstraksi** per jenis dokumen (bukan skema database) |
| `app/validation/` | aturan bisnis (mis. subtotal + PPN = grand total) |
| `app/evidence/` | menautkan tiap field ke kutipan & bounding box asalnya |
| `app/companion/` | pemeta hasil ekstraksi kontrak & SPH → tabel dol-schema, pusher NocoDB |
| `eval/` | harness akurasi terhadap `eval/golden/` |
| `scripts/` | `companion.py` (payload & push), `nocodb_setup.py` (base & cek), `cek_ocr.py` (mesin OCR yang hidup), `buat_golden.py` (rangka golden) |

---

## Pengembangan

```bash
.venv311/bin/pip install -r requirements-dev.txt
make test                     # seluruh tes
make eval                     # akurasi vs golden set
make cek-nocodb               # sambungan & tableId NocoDB
make cek-skema                # tabel NocoDB vs dol-schema, kolom per kolom
make cek-rahasia              # pindai kredensial sebelum push
```

### Memilih mesin OCR

```bash
OCR_ENGINE=tesseract .venv311/bin/python run.py "dokumen.pdf"
```

Pilihan: `rapidocr` (default), `mac`, `tesseract`, `auto`.
Default sengaja `rapidocr`, bukan `mac`: Apple Vision hanya ada di macOS, jadi akurasi
yang diukur dengannya tidak bisa ditepati server Linux.

Mesin yang jalan selalu mesin yang diminta. Bila mesin itu gagal, pipeline berhenti dengan
pesan galat; tidak ada pengalihan otomatis ke mesin lain. Tesseract tetap dipanggil untuk
bacaan kedua identifier di halaman scan (lihat di atas), apa pun mesin utamanya. Itu
verifikasi, bukan cadangan: nilai yang diekstrak tetap dari mesin yang diminta. Tanpa biner
`tesseract`, langkah itu dilewati dan `run_info.ocr_kedua` menyebutnya. Untuk memakai mesin
lain pada satu dokumen:

```bash
OCR_ENGINE=tesseract .venv311/bin/python run.py "dokumen.pdf"
```

Jalur PaddleOCR dibuang Des 2026: di Mac ~30 detik/halaman dan RAM hingga 11 GB, dan hanya
pernah dipakai untuk 2 foto eviden. Kodenya ada di riwayat git (`85d7065`).

### Menambah golden document

```bash
.venv311/bin/python run.py "dokumen_baru.pdf"
.venv311/bin/python scripts/buat_golden.py "dokumen_baru.pdf"   # rangka untuk dikoreksi
# koreksi nilainya dengan tangan terhadap PDF asli, hapus "belum_dikoreksi", lalu:
make eval
```

Golden mencatat yang **terlihat** di halaman PDF, termasuk salah ketik penulis dokumen. Bila
golden dibuat dari keluaran sistem lain (mis. Landing AI), tambahkan `"turunan_dari":
"landingai"` supaya perbandingan antar-sistem tidak memihak.

### Membandingkan dengan sistem lain

```bash
.venv311/bin/python -m eval.run_eval --banding-sistem "Hasil Extract Landing AI"
```

Perintah ini menilai dol-parser dan keluaran sistem lain dengan golden yang sama, lalu
memisahkan field intrinsik (nomor, nama, angka) dari field konvensi (seberapa panjang klausul
dikutip, catatan yang mana). Field konvensi mengikuti prompt dol-parser, jadi sistem lain bisa
kalah di sana tanpa salah membaca. Golden rangka dan golden turunan tidak ikut dihitung. Nama
berkas yang berbeda dari nama golden dipetakan lewat `_peta.json` di folder itu.

---

## Keamanan

- **`.env` tidak pernah di-commit.** Repo ini publik. Rujukannya `.env.example`.
- **Data klien tidak pernah masuk git**: `sample_pdfs/`, `storage/outputs/`,
  `eval/golden/`, `storage/data_project_*.json` semuanya di-ignore.
- **Isi `OPENADE_API_KEY`** sebelum service dijangkau dari luar localhost. Di server, pakai
  `OPENADE_ENV=production`: tanpa API key server menolak naik, `callback_url` dibatasi ke
  `CALLBACK_ALLOWED_HOSTS`, dan galat 500 tidak membocorkan isi exception.

---

## Dokumentasi lain

| Dokumen | Isi |
|---|---|
| [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md) | **ada yang error?** mulai dari sini |
| [docs/SETUP_NOCODB.md](docs/SETUP_NOCODB.md) | membuat base NocoDB dari dol-schema & mengirim data |
| [docs/INTEGRASI_N8N.md](docs/INTEGRASI_N8N.md) | rangkaian node n8n → FastAPI → NocoDB |
| `../dol-schema/docs/WORKSHOP_SKEMA.md` | keputusan skema yang masih terbuka (bertiga) |

---

## Batas yang disengaja

- **Satu dokumen pada satu waktu.** Docling/Ollama berebut CPU yang sama.
- **Status job di memori.** Restart uvicorn menghilangkan job berjalan.
- **Integritas NocoDB dijaga pengirim.** Tabel yang dibuat lewat API NocoDB tidak punya
  UNIQUE/FK/CHECK; validator dol-schema dan pusher yang menjaganya. Constraint sungguhan
  hanya ada bila memakai `schema.sql` di PostgreSQL.
- **Ini pengisian formulir dengan bantuan AI, bukan review kontrak.**
