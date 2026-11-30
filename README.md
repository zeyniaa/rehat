# Medika

Ruang uji baseline surat sakit, berdiri di luar Simpul. Dashboard bernama **Rehat**
memakai palet Ocean teal dengan tombol jingga dan aksen kuning, latar putih
dengan gradasi lembut, font Inter lokal,
dan UI berbahasa Inggris. Folder
proyek dan API tetap Medika. Dokumen, ringkasan model, dan teks bacaan tetap
ditampilkan apa adanya, tanpa diterjemahkan oleh frontend.

## Baseline saat ini

- Model: **qwen-38**, model multimodal yang tersedia pada layanan existing Simpul.
- Alur: preprocessing & render PDF lokal → `qwen-38` (vision `image_url`) → 12 pemeriksaan aturan Python → kesimpulan boolean `passed` (`True` / `False`).
- Fine-tuning belum digunakan. Model baru dan fine-tuning ditunda.
- DeepSeek tidak tersedia pada daftar model layanan saat integrasi diperiksa.
  Pemakaian qwen-38 dipilih langsung oleh pengguna.
- Tidak ada pengajuan cuti, perubahan HR, atau penyalinan tabel pegawai.

Jawaban model diberi batas 8192 token, termasuk penalaran dan JSON akhir. Jika
layanan menandai jawaban terpotong, permintaan dicoba ulang satu kali dengan
batas 16384 token memakai gambar dan prompt yang sama. Respons yang tetap
terpotong dicatat sebagai kegagalan proses, bukan keputusan terhadap surat.

## Menjalankan

Python 3.10+ diperlukan. Lingkungan proyek dapat memakai virtual environment:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
./scripts/start.sh
```

Pemasangan terisolasi dapat menyimpan arsip dependensi di `.runtime/`.
Saat mulai, arsip dipulihkan ke cache disk lokal dengan pemeriksaan checksum;
cache dapat dipulihkan lagi setelah pembersihan `/tmp` tanpa mengunduh ulang.
`scripts/start.sh` mendukung arsip server maupun virtual environment. Alamat default adalah
`http://127.0.0.1:8096` pada server. Untuk perangkat lain, gunakan penerusan port
melalui koneksi server yang sudah diautentikasi. Jangan membuka port secara publik.

Proses terpisah dapat dinyalakan dengan `python3 scripts/start_service.py`.
PID dan log berada di `runtime/`. Ini bukan layanan otomatis saat reboot.

Detail pemasangan, alamat jaringan, dan pengelolaan proses disimpan dalam
konfigurasi privat masing-masing lingkungan. Jalankan satu proses pemilik runtime;
jangan menjalankan helper proses terpisah bersamaan dengan process manager.

Konfigurasi model dibaca **di server**. Isi `MEDIKA_MODEL_URL`,
`MEDIKA_MODEL_API_KEY`, dan `MEDIKA_MODEL_NAME` melalui environment atau `.env`
lokal yang diabaikan Git. Sebagai alternatif, `MEDIKA_SIMPUL_ENV` dapat menunjuk
berkas konfigurasi provider privat berisi `MODEL_URL` dan `MODEL_API_KEY`.
Tanpa pengaturan tersebut, fallback provider memakai `.env.provider` di folder
proyek. Tidak ada path mesin tertentu yang dibundel dalam source.
Lihat `.env.example` untuk nama pengaturan tanpa nilai rahasia.

`MEDIKA_ACCESS_TOKEN` dapat digunakan untuk koneksi antara reverse proxy dan
backend. Kredensial, alamat provider, dan token tersebut tidak dikirim ke browser.

## Menggunakan dashboard

1. Pilih **Add file** atau letakkan satu JPG, PNG, atau PDF. Maksimal 10 MB dan
   tiga halaman PDF. Pemeriksaan langsung berjalan.
2. Lihat **Check result** untuk keputusan boolean dan skor dari server.
   Tampilan tidak menghitung ulang kriteria, skor, atau ambang kelulusan.
   Hasil ditampilkan sebagai **Passed checks** atau **Did not pass checks**, dengan
   ringkasan Qwen serta temuan per parameter pada **What informed this result**.
   Parameter wajib dan pendukung menampilkan status serta poin dari server.
3. Gunakan tab **Check result** dan **Extracted text** untuk membaca hasil atau
   teks asli dengan tinggi panel penuh. Logo, nama file, dan tindakan berada
   dalam satu baris atas. Pratinjau dokumen tetap di sebelah kiri pada desktop.
4. Pada ponsel, gunakan tab **Document**, **Check result**, dan **Extracted text**.
   Halaman mengikuti ukuran layar; cukup isi panel yang bergulir. Gunakan
   **New file** untuk file lain atau **Delete
   result** untuk menghapus unggahan dan hasil melalui konfirmasi.

Antarmuka difokuskan pada tambah file dan hasil. Riwayat, ekspor, serta label
penilai masih tersedia di API untuk pengembangan; tidak tampil pada halaman utama.
Logo berada langsung pada latar gradasi dengan animasi masuk ringan. Status
koneksi normal tidak ditampilkan; gangguan layanan tetap diberitahukan.
Halaman awal memakai layout Balanced dengan judul ber-highlight, ilustrasi
surat medis yang lebih besar, dan area unggah dalam dua kolom setara. Kedua
kolom memakai tinggi bersama yang dibatasi agar area unggah tetap proporsional,
termasuk pada layar laptop dan browser dengan skala tampilan lebih besar. Ilustrasi
berulang lembut selama halaman unggah terbuka; preferensi reduced motion perangkat
menonaktifkannya otomatis. Efek pemindaian mengikuti tahap pemrosesan sebenarnya.
Baris langkah statis dan tombol jeda tidak ditampilkan.
Penghapusan dikonfirmasi melalui popup Rehat dengan nama file, tombol Cancel,
dan Delete file. Pembatalan tidak mengirim permintaan hapus; kegagalan hapus
ditampilkan di popup dan hasil tetap tersedia untuk dicoba kembali.
Animasi awal dan penambahan file mengikuti preferensi reduced motion. Persentase
unggah berasal dari transfer sebenarnya; proses model memakai indikator tanpa
persentase dan tidak ditunda untuk memperpanjang animasi.
Pratinjau PDF dirender di browser memakai PDF.js yang disajikan dari proyek ini,
tanpa mengirim dokumen ke penampil eksternal.

Data disimpan privat di `runtime/`, tidak diunggah ke hosting pihak lain. Metadata
pengujian memakai berkas JSON per pengujian dengan penggantian atomik, sehingga
tidak bergantung pada penguncian SQLite di folder jaringan. Satu proses layanan
Medika harus menjadi pemilik runtime ini. Gambar halaman yang telah diproses
dikirim ke layanan model existing (`qwen-38`) di server melalui `image_url`
(tanpa RapidOCR lokal). Tidak ada permintaan font, analitik, atau media eksternal.

## Arti hasil

- `True` (`pass`): seluruh 12 kriteria pemeriksaan terpenuhi (kualitas gambar jelas & utuh, jenis dokumen surat sakit, identitas pasien & penerbit cocok transkrip, ada kutipan sakit, tanggal lengkap & valid di kalender, durasi inklusif konsisten dan ≤ 7 hari, tanggal terbit ±3 hari dari tanggal mulai, terlihat tanda tangan dokter & stempel fasilitas, serta tidak ada keraguan kritis).
- `False` (`fail`): satu atau lebih dari 12 kriteria di atas tidak terpenuhi. Rincian checklist menunjukkan kriteria mana saja yang bernilai `True` atau `False`.
- `failed` adalah **kegagalan proses** (jaringan/timeout/skema), bukan penilaian terhadap surat.

`authenticity=not_verified` dan `tampering=not_assessed` selalu dinyatakan eksplisit.
Tidak ada klaim asli/palsu, diagnosis benar, atau tanda tangan terautentikasi secara hukum.
Hasil tidak mengeksekusi penolakan izin HR.

Kriteria `medika-decision-v2` adalah kriteria eksperimen administratif & visual awal:
- Pemeriksaan Nomor SIP dokter dan deteksi forensik manipulasi piksel belum diaktifkan.
- Periode memakai hitungan inklusif dengan batas wajar `1–7` hari dan jarak tanggal terbit `±3` hari.
- Pencocokan identitas dan kutipan menggunakan teks transkrip dengan normalisasi spasi.

## Evaluasi dan pengembangan berikutnya

Label penilai mengukur kesesuaian dengan kriteria yang sama, bukan keaslian surat.
Hasil baseline ini bukan ukuran akurasi final.
Gunakan kumpulan uji terpisah dan pisahkan dokumen asal/template sebelum melatih model.

Untuk membuat dua contoh rekaan lokal:

```sh
PYTHONPATH="$(python3 scripts/bootstrap_runtime.py)" python3 scripts/generate_samples.py
```

Contoh bertanda data sintetis dapat masuk `needs_review`; ini tidak sama dengan
pemalsuan. Contoh tersebut hanya untuk smoke test, bukan benchmark.

```sh
PYTHONPATH="$(python3 scripts/bootstrap_runtime.py)" PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 python3 -m pytest tests -q
```

`scripts/live_smoke.py` menghubungi baseline nyata dengan contoh rekaan.
Jalankan hanya pada runtime pengujian kosong karena skrip mencatat dua percobaan.
`scripts/browser_qa.py` memeriksa desktop, tablet, dan ponsel.
`scripts/browser_flow.py` memeriksa unggah otomatis hingga hasil nyata dan menghapus
data rekaannya. Tentukan `MEDIKA_QA_URL` ke alamat layanan untuk kedua skrip.
Playwright/browser pengujian tercantum dalam `requirements-dev.txt`.

MCP belum dibuat dalam tahap ini. Fungsi pembacaan, koneksi model, aturan keputusan,
dan penyimpanan sudah terpisah agar dapat dibungkus oleh tim MCP selanjutnya.
