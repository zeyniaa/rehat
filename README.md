# Rehat

**Dashboard pemeriksaan surat sakit dengan hasil boolean dan penjelasan berbasis bukti.**

Rehat membantu memeriksa keterbacaan, kelengkapan, konsistensi, dan Integritas AI pada surat sakit. Setiap parameter menjelaskan bukti yang dibaca, aturan yang digunakan, serta pengaruhnya terhadap hasil akhir. Nama folder proyek dan API tetap **Medika**.

> **Status dokumentasi:** visual dan fitur di bawah mencerminkan versi pengembangan terbaru. Pembaruan README ini memublikasikan dokumentasi dan aset visual; perubahan implementasi lainnya dirilis terpisah. Ketersediaan fitur mengikuti versi source yang dijalankan.

![Halaman awal dashboard Rehat](docs/images/dashboard-desktop.jpg)

*Seluruh tangkapan layar memakai dokumen dan respons API rekaan untuk demonstrasi antarmuka. Tidak ada data pasien, dokumen HR, kredensial, atau hasil pemeriksaan pasien sebenarnya.*

## Tampilan dashboard

### Hasil pemeriksaan

Dokumen berada di sebelah kiri, sedangkan keputusan, skor, bukti, dan parameter pemeriksaan berada di sebelah kanan. Tab **Extracted text** menyediakan bacaan dokumen untuk dibandingkan.

![Pratinjau hasil pemeriksaan dengan dokumen rekaan](docs/images/dashboard-result.jpg)

<details>
<summary><strong>Pilihan model dan rincian parameter</strong></summary>

Setelah memilih berkas, pengguna memilih profil model yang diizinkan server sebelum memulai pemeriksaan.

![Pilihan model pemeriksaan](docs/images/dashboard-model-selection.jpg)

Parameter yang lolos maupun gagal menampilkan alasan, aturan, dampak, dan bukti yang dapat dibuka.

![Rincian parameter dan bukti pemeriksaan](docs/images/dashboard-criteria.jpg)

</details>

<details>
<summary><strong>Tampilan ponsel</strong></summary>

Tab **Document**, **Check result**, dan **Extracted text** memisahkan panel pada layar kecil.

<img src="docs/images/dashboard-mobile.jpg" width="320" alt="Tampilan hasil Rehat pada ponsel dengan data rekaan">

</details>

## Fitur utama

| Bagian | Perilaku |
| --- | --- |
| Unggah dokumen | Gambar atau PDF; batas default 10 MB dan 10 halaman PDF/TIFF pada versi pengembangan. |
| Pilihan model | Baseline `qwen-38` dan pembanding lokal `medgemma`, sesuai konfigurasi dan allowlist server. |
| Bukti bacaan | Kutipan, nomor halaman, serta pembanding OCR lokal untuk nama dan tanggal penting. |
| Tanggal dan durasi | Memeriksa kalender, hitungan hari inklusif, dan kesesuaian kutipan. Tanggal selesai dapat dihitung dari tanggal mulai dan durasi. |
| Konteks penerbit | Membedakan alamat fasilitas, tempat penandatanganan, singkatan, dan tingkat wilayah. |
| Referensi fasilitas | Versi pengembangan memakai pencarian live TomTom sebagai sumber utama dan OSM/Nominatim sebagai cadangan. |
| Integritas AI | Detektor lokal Community Forensics dengan pemeriksaan area yang mencakup seluruh halaman. |
| Penjelasan parameter | Alasan, aturan, bukti, dampak terhadap keputusan, dan tindakan perbaikan jika diperlukan. |
| Antarmuka responsif | Pratinjau dokumen, hasil, teks bacaan, dan konfirmasi penghapusan pada desktop maupun ponsel. |

Contoh konteks lokasi: kop **Jakarta Selatan** dan penandatanganan **Jakarta** diterima sebagai penyebutan wilayah khusus–umum. Perbedaan tempat penandatanganan dengan alamat fasilitas diperiksa menurut konteksnya; kedekatan wilayah tidak membuktikan bahwa dua fasilitas merupakan cabang yang sama.

## Arti hasil

| Hasil | Arti |
| --- | --- |
| `passed: true` / `status: pass` | Syarat wajib terpenuhi, skor memenuhi ambang server, dan pemeriksaan AI aktif memenuhi ambangnya. |
| `passed: false` / `status: fail` | Ada syarat wajib yang tidak terpenuhi atau skor belum memenuhi ambang. Penjelasan menunjukkan penyebabnya. |
| `state: failed`, `result: null` | Kegagalan proses, seperti jaringan, timeout, skema respons, atau komponen lokal yang belum siap. Ini bukan keputusan terhadap surat. |

Kebijakan pengembangan `medika-decision-v11` memakai skor administratif **100 poin** dan ambang **80**. Syarat wajib yang gagal tidak dapat ditutupi poin pendukung. Skor tersebut bukan persentase keaslian surat.

Cuplikan struktur hasil:

```json
{
  "passed": true,
  "status": "pass",
  "score": 100,
  "threshold": 80,
  "authenticity": "not_verified"
}
```

Pemeriksaan berbasis teks dan visual belum membuktikan siapa penerbit sebenarnya atau kondisi medis pasien. Fasilitas yang ditemukan pada peta belum membuktikan bahwa fasilitas tersebut menerbitkan surat. QR yang terbaca juga belum sama dengan tanda tangan elektronik terverifikasi. Rehat tidak menjalankan pengajuan izin atau transaksi HR.

## Model dan alur pemeriksaan

| Profil server | Peran |
| --- | --- |
| `qwen-38` | Baseline layanan utama, ditampilkan sebagai **DeepSeek V4.1 Flash (qwen-38)**. |
| `medgemma` | Pembanding lokal **MedGemma 1.5 4B**, memakai `unsloth/medgemma-1.5-4b-it-GGUF` melalui server multimodal yang kompatibel. |

Profil divalidasi oleh server. Browser dan isi dokumen tidak dapat memasukkan URL layanan, kredensial, atau nama model bebas. Fine-tuning belum digunakan.

```mermaid
flowchart LR
    A[Unggah gambar atau PDF] --> B[Kualitas dan render halaman]
    B --> C[Pembacaan oleh profil model]
    C --> D[Validasi kutipan dan tanggal]
    D --> E[OCR lokal dan referensi fasilitas]
    E --> F[Integritas AI lokal]
    F --> G[Aturan dan skor server]
    G --> H[Boolean, alasan, dan bukti]
```

Pada dokumen beberapa halaman, informasi surat utama digabungkan hanya jika konsisten. Lampiran tidak boleh melengkapi pengesahan surat utama. Tanggal terbit tidak otomatis dianggap sebagai tanggal mulai istirahat.

## Referensi fasilitas kesehatan

Implementasi pengembangan terbaru menggunakan **TomTom Search** dan **OSM/Nominatim**. Alur CSV/snapshot pada versi terdahulu bukan alur aktif implementasi tersebut. Cakupan default adalah Indonesia; server dapat membatasinya ke Jabodetabek.

Pencocokan memperhatikan nama, jenis fasilitas, alamat, dan wilayah. Kuota harian aplikasi diatur di server dan tidak menyatakan kuota paket penyedia. Hasil kosong, batas kuota, serta gangguan layanan perlu dibedakan dari klaim bahwa fasilitas tidak ada. Nama pasien, diagnosis, dan gambar surat tidak dipakai sebagai kueri pencarian tempat.

Penggunaan server Nominatim publik mengikuti [kebijakan penggunaan Nominatim](https://operations.osmfoundation.org/policies/nominatim/), termasuk batas maksimal satu permintaan per detik untuk seluruh aplikasi, identitas aplikasi, atribusi, dan pembatasan penggunaan berat. Data OSM berasal dari [© OpenStreetMap contributors](https://www.openstreetmap.org/copyright).

## Integritas AI

Detektor memakai [Community Forensics](https://github.com/JeongsooP/Community-Forensics), checkpoint `OwensLab/commfor-model-384`, dan berjalan lokal melalui ONNX Runtime.

- Metode `document-full-coverage-v1` memeriksa tinjauan halaman dan potongan yang bertumpang tindih hingga tepi halaman.
- Skor area cakupan digabungkan sebelum menentukan skor halaman. Skor tertinggi satu area saja tidak otomatis menggagalkan surat.
- Skor dokumen memakai skor halaman tertinggi.
- Dashboard menyediakan halaman, skor, cakupan, dan pratinjau area yang diperiksa.
- Area pemeriksaan belum merupakan bukti lokasi edit atau generasi AI.

**Ambang awal 0,95 masih sementara dan belum dikalibrasi khusus surat sakit Indonesia.** Skor detektor bukan probabilitas pemalsuan. Edit kecil, kompresi, foto ulang, dan generator baru dapat menyebabkan kesalahan.

Gambar hasil render Python dari kode buatan AI dibedakan dari gambar yang pikselnya langsung dihasilkan generator gambar AI. Asal hasil scraping juga perlu diverifikasi sebelum dipakai sebagai label pembanding.

Bobot, manifest integritas, dan cache model disimpan privat di luar Git. Pemasangan detektor pada versi pengembangan memakai `requirements-detector-build.txt` dan `scripts/install_detector.py`; runtime tidak mengunduh bobot atau mengeksekusi kode model jarak jauh.

## Menjalankan proyek

Python **3.10+** diperlukan. Jalankan sesuai versi source yang di-checkout; fitur pratinjau membutuhkan perubahan implementasi terkait.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
cp .env.example .env
```

Isi konfigurasi privat server melalui environment atau `.env`, kemudian jalankan:

```sh
./scripts/start.sh
```

Backend memakai loopback secara default. Gunakan koneksi server atau reverse proxy yang sesuai untuk akses perangkat lain.

| Pengaturan | Kegunaan |
| --- | --- |
| `MEDIKA_MODEL_URL`, `MEDIKA_MODEL_API_KEY`, `MEDIKA_MODEL_NAME` | Layanan pembaca baseline. |
| `MEDIKA_MEDGEMMA_URL`, `MEDIKA_MEDGEMMA_MODEL` | Layanan pembanding lokal, jika diaktifkan. |
| `MEDIKA_ACCESS_TOKEN` | Autentikasi transport antara proxy dan backend. |
| `MEDIKA_MAX_WORKERS`, `MEDIKA_MAX_QUEUE` | Jumlah worker pemrosesan dokumen dan kapasitas antrean unggahan. |
| `MEDIKA_LIVE_DIRECTORY`, `MEDIKA_DIRECTORY_SCOPE` | Aktivasi dan cakupan pencarian fasilitas. |
| `MEDIKA_TOMTOM_API_KEY`, `MEDIKA_TOMTOM_DAILY_LIMIT` | Kredensial privat dan batas permintaan aplikasi. |
| `MEDIKA_AI_DETECTION`, `MEDIKA_AI_THRESHOLD` | Aktivasi dan ambang Integritas AI. |
| `MEDIKA_RUNTIME_DIR` | Lokasi penyimpanan privat. |

Nama pengaturan tambahan tersedia pada `.env.example` di versi implementasi terkait. Jangan menyimpan nilai rahasia dalam source atau mengirimkannya ke browser.

## Pengujian dan evaluasi

Untuk resolusi dependensi server dan pengujian terarah:

```sh
PYTHONPATH="$(python3 scripts/bootstrap_runtime.py)" python3 -m pytest tests -q
```

Contoh rekaan tersedia melalui `scripts/generate_samples.py`. Pengujian browser mencakup perilaku hasil server, keamanan teks, navigasi panel, dan tampilan responsif.

Pada versi pengembangan:

- `scripts/evaluate_integrity.py` menyiapkan manifest privat dan mengevaluasi detektor secara lokal.
- `scripts/calibrate_detector.py` memilih ambang dari kelompok kalibrasi dan melaporkan kelompok uji terpisah.
- `scripts/evaluate_dataset.py` mengevaluasi pipeline pembaca. Proses ini dapat mengirim halaman ke layanan model sesuai konfigurasi; opsi direktori offline tidak mematikan koneksi model.

Label administratif valid/invalid dipisahkan dari asal AI. Dokumen asal, template, dan versi yang mirip dikelompokkan untuk mengurangi kebocoran evaluasi. Kalibrasi memerlukan contoh generasi gambar AI dan pembanding non-AI dengan asal terverifikasi. Kelulusan tes program maupun contoh tampilan bukan ukuran akurasi produksi.

## Penyimpanan dan batas penggunaan

Unggahan, hasil, dataset evaluasi, kredensial, dan cache dependensi disimpan privat serta diabaikan Git. Mode satu operator merupakan default; penggunaan bersama membutuhkan konfigurasi identitas server dan pemisahan akses yang sesuai. Retensi default nonaktif dan tidak menghapus dokumen otomatis.

README dan gambar demonstrasi ini dapat dipublikasikan. Dokumen pasien, data pegawai, konfigurasi privat, serta direktori `runtime/` dan `.runtime/` tidak termasuk aset publik proyek.
