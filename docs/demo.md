# Persiapan demo KUROWEAR

## Pengujian bersama

Setelah clone, gunakan Python 3.12 di PowerShell dari folder repo. Jangan menyalin data laptop anggota lain. Buat akun uji dan produk melalui [panduan lokal](../MULAI-DI-SINI.md). Hasil uji SQLite tidak membuktikan koneksi MySQL.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pytest -q
```

Untuk uji checkout, siapkan produk seharga Rp129.000. Atur ongkir umum Rp20.000 dan tarif Batam Rp12.000. Pesan dua unit. Total ke Batam harus Rp270.000 dan ke kota tanpa tarif khusus Rp278.000. Gunakan data fiktif. Periksa bahwa total pesanan lama tidak berubah saat tarif baru disimpan.

## MySQL di laptop Windows

Hanya pengelola laptop yang menjalankan langkah ini. Tutup server SQLite dan buat cadangan privat saat toko serta MySQL berhenti. Pertahankan folder instance, kunci data dan foto asli. Jalankan dari proyek Windows yang sudah diinisialisasi dengan SQLite, dengan port 3317 dan 5052 kosong. Pada laptop baru, peluncur mengunduh MySQL dan menyalin data SQLite lokal pada migrasi awal. Pada laptop yang sudah dimigrasi, data SQLite tidak diimpor ulang.

```powershell
.\.venv\Scripts\python.exe .\KURO-MYSQL.py
```

Periksa pesan koneksi MySQL, lalu login dan verifikasi produk, ongkir, pesanan dan invoice setelah restart. Untuk server lab, ikuti [konfigurasi lab](../README-KURO.md).

## Pemeriksaan opsional sebelum demo lewat Cloudflare

Jalankan hanya pada laptop pengelola yang sudah dikonfigurasi untuk domain toko. Biarkan MySQL aktif di terminal pertama. Gunakan terminal kedua dari folder yang sama. Instal cloudflared dari sumber resmi jika diperlukan.

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-demo.txt
.\.venv\Scripts\python.exe .\KURO-TUNNEL.py cek
```

Mode cek tidak membuka konektor. Untuk sesi demo yang diizinkan pada tunnel dan DNS yang sudah dikonfigurasi, pengelola menjalankan `KURO-TUNNEL.py jalan` dengan Python di .venv. Pengunjung memakai kode sementara. Pesanan memengaruhi database laptop. Pakai data uji dan hentikan konektor dengan Ctrl+C setelah demo. Jangan mengunggah kode akses, kredensial, folder .cloudflared atau tangkapan layar yang memuat data pribadi ke GitHub.
