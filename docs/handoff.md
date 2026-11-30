# Handoff Rehat

## Cakupan

Rehat adalah antarmuka Medika untuk mengunggah dokumen dan memeriksa apakah
isinya memenuhi kriteria surat sakit. Model baseline tetap `qwen-38`;
model baru dan fine-tuning ditunda. Proyek ini tidak menjalankan transaksi HR.

## Arsitektur

- Frontend HTML, CSS, dan JavaScript dengan font Inter serta PDF.js lokal.
- UI berbahasa Inggris; ringkasan model dan OCR mengikuti bahasa dokumen.
- Pemeriksaan otomatis setelah satu file dipilih, dengan hasil dan OCR dalam
  Focus tabs serta pratinjau dokumen terpisah.
- FastAPI menangani antrean, penyimpanan privat, dan adapter model.
- Konfigurasi model ditentukan server, bukan instruksi dalam dokumen.
- Respons model divalidasi; pemeriksaan aturan dan keputusan boolean tetap
  dilakukan backend. Gangguan jaringan/skema terpisah dari keputusan dokumen.
- Penghapusan memakai popup Rehat dengan Cancel, Escape, dan konfirmasi eksplisit.
  Kegagalan hapus tetap mempertahankan hasil agar dapat dicoba kembali.

## Konfigurasi dan data

Konfigurasi lingkungan, alamat layanan, token, akun operasi, dan path pemasangan
berada di berkas atau environment privat. Nama variabel tersedia di `.env.example`;
petunjuk menjalankan proyek tersedia di README. Jangan menambahkan kredensial,
dokumen pegawai, dataset pribadi, runtime, atau cache ke Git.

Fallback konfigurasi provider bersifat relatif terhadap proyek. Integrasi dengan
konfigurasi provider lain harus ditentukan eksplisit melalui environment server.
Perubahan UI tidak membutuhkan perubahan layanan lain.

## Validasi

Tes otomatis mencakup pemeriksaan dokumen, parsing respons provider, validasi
berkas, aturan keputusan, penyimpanan, dan pemisahan error proses dari hasil.
Browser contract memakai API dan dokumen rekaan untuk menguji unggah, Focus tabs,
isi asli, keamanan teks, pemulihan jaringan, serta popup penghapusan.

Gunakan `python3 scripts/bootstrap_runtime.py` untuk menentukan dependensi server,
lalu jalankan tes sesuai README. Pengujian model nyata hanya memakai dokumen
rekaan dan membersihkan hasil yang dibuatnya sendiri.

## Batas

Pemeriksaan isi tidak membuktikan keaslian penerbit, tanda tangan, kondisi pasien,
atau tidak adanya manipulasi. Hasil eksperimen bukan ukuran akurasi final.
Commit dan push hanya dilakukan atas instruksi eksplisit pengguna.
