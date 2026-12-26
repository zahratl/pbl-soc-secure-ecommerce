> Untuk menjalankan toko di Windows dengan database lokal, ikuti [MULAI-DI-SINI.md](MULAI-DI-SINI.md).

# KURO • Versi database lab

Kode aplikasi berjalan di host web yang diberi akses ke MySQL/MariaDB di srv-db. Tidak perlu menginstal database di laptop. Versi ini memakai akun yang tersimpan, tidak mengisi produk atau pengguna contoh, dan tidak membuat ulang database saat aplikasi dimulai. Python 3.12 digunakan pada pengujian. Jika proyek lama masih aktif, simpan detail produk dan file aslinya sebelum menutup terminal. Data yang hanya ada di memori tidak otomatis berpindah.

## Menghubungkan aplikasi ke lab

1. Jalankan di srv-web atau komputer pengembang yang memang diizinkan terhubung ke srv-db. Jika lab memisahkan jaringan, gunakan host aplikasi dan jalur resmi tim. Tidak perlu membuka port database ke internet atau menyalin kredensial produksi ke laptop.
2. Pertahankan konfigurasi privat dan database tim. Untuk instalasi baru, gunakan .env.example sebagai acuan dan isi .env hanya pada mesin yang berwenang. Gunakan nama host sesuai sertifikat, akun layanan dengan hak yang diperlukan, serta sertifikat CA MySQL tim. MYSQL_CA_FILE boleh menunjuk lokasi file CA dengan path absolut. DATABASE_URL, jika terisi, diprioritaskan atas DB_HOST, DB_PORT, DB_NAME, DB_USER, DB_PASSWORD. Opsi URL yang diterima hanya charset. Jika password berisi karakter khusus, lebih mudah memakai kolom DB_* dan tanda kutip tunggal di .env.
3. SECRET_KEY minimal 32 karakter. FIELD_ENCRYPTION_KEY harus berupa kunci asli tim 32 byte dalam Base64 agar data lama dapat dibaca. Jangan buat ulang atau mengirim kunci ke chat. Gunakan FLASK_ENV=development hanya untuk akses lokal. Pada server gunakan FLASK_ENV=production dan HTTPS.
4. Siapkan salinan pengembangan dengan skema yang sama untuk pengujian perubahan. Foto memakai app/static/uploads. Pertahankan penyimpanan persisten direktori tersebut saat mengganti aplikasi atau container. Cadangkan database, berkas unggahan, dan kunci secara aman sebelum perubahan skema.

### Pemeriksaan awal

Di PowerShell dari folder berisi requirements.txt, jalankan perintah ini untuk lingkungan pengembangan yang diberi akses. Di Linux gunakan python dari virtual environment proyek.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m scripts.toko cek
```

Perintah cek hanya membaca database. Perintah memeriksa TLS, nama tabel dan kolom, jumlah admin aktif, serta satu sampel kolom lama yang dienkripsi jika tersedia. Ini tidak menjamin semua baris dan constraint sesuai. Jika tabel inti belum ada atau kolom berbeda, hentikan proses dan tinjau skema dengan pengelola srv-db. Aplikasi memerlukan skema KUROWEAR versi dev dengan kolom terenkripsi. Tidak ada migrasi otomatis dari database lain.

### Menyiapkan tabel dan akun bila diperlukan

* Bila **hanya** tabel manual_transfers yang belum ada, setelah backup minta pengelola menjalankan `python -m scripts.toko siapkan-transfer` memakai akun migrasi dengan hak CREATE. Pastikan tujuan benar dan masukkan nama database untuk mengonfirmasi. Tidak ada penghapusan tabel lama. Jalankan kembali `python -m scripts.toko cek` dengan akun layanan.
* Jika sudah ada admin, gunakan akun tersebut. Jika belum ada satu pun admin, pengelola dapat menjalankan `python -m scripts.toko admin` pada host yang berwenang. Masukkan nama, email, dan kata sandi dua kali. Kata sandi minimal 12 karakter dengan huruf besar, huruf kecil, angka, dan simbol. Kata sandi tidak tampil di terminal. Perintah menolak menimpa admin, mengaktifkan kembali admin nonaktif, atau menaikkan hak akun pelanggan.
* Isi TRANSFER_BANK, TRANSFER_ACCOUNT (hanya angka) dan TRANSFER_HOLDER di konfigurasi privat untuk menyediakan transfer manual. Checkout menyimpan tujuan rekening saat transaksi dibuat. Admin harus mencocokkan bukti dengan mutasi bank. Stok baru dikurangi saat pembayaran disetujui. Bukti terakhir disimpan terenkripsi di manual_transfers.

### Menjalankan dan memeriksa data

Untuk akses laptop yang diizinkan, gunakan `.\.venv\Scripts\python.exe -m scripts.toko jalan`. Buka http://127.0.0.1:5051/ untuk pelanggan dan http://localhost:5051/auth/admin-login untuk admin. Pelanggan dapat mendaftar sendiri. Untuk produksi, gunakan Gunicorn pada srv-web dengan konfigurasi server tim, bukan server pengembangan ini.

Periksa bahwa akun yang sama, data produk, foto, dan status pesanan masih tersedia setelah memulai ulang aplikasi pada database pengembangan. Periksa bukti transfer, alasan penolakan, unggah ulang, persetujuan dan pengurangan stok satu kali. Perintah `python -m pytest -q` menjalankan tes terisolasi. Jangan mengarahkan konfigurasi testing ke database tim.

## Batas rilis

Paket ini ditujukan untuk peninjauan tim. Koneksi srv-db tim belum diverifikasi. Midtrans pada alur checkout lama masih memakai endpoint Sandbox, ongkir masih nol, dan resi masih berupa kode internal. Jangan memasukkan kunci Midtrans produksi atau menerima uang pelanggan pada versi ini. Tinjau perubahan tersebut secara terpisah sebelum membuka transaksi nyata.
