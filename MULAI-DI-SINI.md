# KUROWEAR di laptop Windows

Ekstrak ZIP ke folder baru. Buka folder KUROWEAR yang berisi file ini di VS Code. Jalankan dari terminal PowerShell atau klik dua kali JALANKAN-LOKAL.cmd di File Explorer.

```powershell
.\JALANKAN-LOKAL.cmd
```

Peluncur menggunakan Python yang sudah terpasang, membuat .venv dan menginstal dependensi saat pertama kali dijalankan. Pastikan internet terhubung saat instalasi. SQLite sudah tersedia di Python. Simpan folder ini untuk pemakaian berikutnya.

1. Saat pertama kali diminta, ketik nama, email, lalu kata sandi admin dua kali. Gunakan 12–64 karakter, termasuk huruf besar, huruf kecil, angka dan satu simbol dari `@$!%*?&_-#`. Karakter kata sandi tidak muncul saat diketik.
2. Biarkan terminal terbuka. Masuk ke [halaman admin](http://localhost:5052/auth/admin-login). Di Produk & Stok, buat produk, isi stok varian, unggah foto dan pilih status terbit. Katalog baru masih kosong.
3. Buka [toko](http://127.0.0.1:5052/) dan [daftar sebagai pembeli](http://127.0.0.1:5052/auth/register) dengan email berbeda. Gunakan alamat di atas supaya sesi admin dan pembeli terpisah.
4. Tekan Ctrl+C di terminal untuk berhenti. Gunakan perintah yang sama dari folder yang sama untuk membuka kembali toko.

## Pembayaran manual bila diperlukan

Hentikan server, lalu jalankan dua perintah ini satu per satu. Perintah pertama meminta nama bank, nomor rekening dan nama pemilik. Gunakan data uji untuk latihan. Jangan transfer uang atau mengunggah bukti asli untuk pengujian.

```powershell
.\JALANKAN-LOKAL.cmd rekening
.\JALANKAN-LOKAL.cmd
```

Setelah rekening diatur, pembeli dapat membuat pesanan dan mengunggah bukti, lalu admin menyetujui atau menolaknya. Mode lokal tidak mengaktifkan Midtrans ataupun pengiriman email.

## Penyimpanan

Database SQLite ada di `instance/kurowear-lokal.db`. Kunci enkripsi dan sesi ada di `instance/kunci-lokal.json`. Data rekening opsional ada di `instance/rekening-lokal.json`. Saat server berhenti, cadangkan seluruh folder `instance` bersama `app/static/uploads` di tempat pribadi. Jangan unggah kedua folder, log, .env atau .venv ke GitHub. Jangan bagikan folder proyek yang sudah berisi data pribadi.

Jika peluncur CMD tidak bisa dijalankan, gunakan PowerShell dari folder yang sama. Dua perintah pertama hanya untuk persiapan pertama kali.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m scripts.lokal
```

Gunakan `.\.venv\Scripts\python.exe -m scripts.lokal cek` untuk membuat tabel lokal jika belum ada dan mengeceknya. Untuk produksi atau penilaian MySQL, gunakan prosedur terpisah di README-KURO.md. Perintah scripts.toko dan wsgi.py tetap memerlukan koneksi MySQL/MariaDB dengan TLS. Mode lokal hanya untuk laptop. Tidak ada sinkronisasi otomatis ke srv-db.
