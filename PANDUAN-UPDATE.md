# KUROWEAR | Pembaruan toko dan pemeriksaan pesanan

## Laptop Windows yang sudah memakai MySQL

1. Hentikan toko dengan Ctrl+C dan tunggu sampai MySQL ikut berhenti. Cadangkan folder proyek lama ke tempat privat, terutama `instance`, `app/static/uploads`, dan `.env` jika ada. Jangan unggah cadangan ke GitHub.
2. Jika kamu mendapat UPDATE-KURO-AUDIT.py, letakkan di folder KUROWEAR lama, sejajar dengan KURO-MYSQL.py. Jalankan perintah pertama di bawah satu kali. Jika kode sudah diperbarui lewat Git, langsung ke perintah kedua.
3. Perintah kedua membuka toko dengan MySQL lama dan menambah tabel shipping_rates jika belum ada. Penanda migrasi lama harus tetap ada. Jangan hapus atau buat ulang folder instance.

```powershell
.\.venv\Scripts\python.exe .\UPDATE-KURO-AUDIT.py
.\.venv\Scripts\python.exe .\KURO-MYSQL.py
```

Jika muncul pesan konflik, hentikan pembaruan. Periksa perbedaan file yang disebutkan sebelum menggabungkannya. Pembaru mencadangkan kode yang diganti di instance/cadangan-kode-... dan tidak mencadangkan database. Setelah berhasil, pindahkan UPDATE-KURO-AUDIT.py ke luar proyek agar tidak ikut di-commit. JALANKAN-LOKAL.cmd membuka SQLite terpisah. Gunakan KURO-MYSQL.py setiap kali membuka toko MySQL.

## Yang perlu dicek setelah pembaruan

Paket sudah mencakup beranda, ongkir dan pembaruan pesanan sebelumnya. Tidak perlu menyalin ulang index.html, menjalankan pembaru lama, atau mengulangi migrasi. Setelah terminal menampilkan PEMBARUAN BERHASIL atau Pembaruan sudah terpasang, buka kembali toko dan tekan Ctrl+F5 di browser. Masuk ulang jika diminta. Muat ulang halaman lama sebelum klik Keluar.

- Coba tombol SHOP, ALL COLLECTION dan foto di beranda. Coba buka keranjang sebelum masuk, lalu login sebagai pembeli.
- Untuk kaos tiga warna, pasangkan foto White, Black, dan Navy ke varian masing-masing di admin. Pilih Navy. Periksa foto di keranjang, checkout dan pesanan baru. Jika tidak ada foto khusus, sistem mencari foto umum. Foto yang sudah tersimpan di pesanan lama tidak ditulis ulang.
- Klik hati dua kali di keranjang. Produk masuk lalu keluar dari wishlist tanpa menghapus isi keranjang. Jika stok berkurang, klik minus untuk menyesuaikan jumlah dengan sisa stok positif.
- Buka halaman admin untuk melihat jumlah bukti yang menunggu verifikasi. Muat ulang untuk memperbarui angka. Coba filter Sedang Dikemas dan pencarian nomor transaksi. Untuk menyembunyikan produk dengan riwayat pesanan, simpan sebagai draft.
- Uji Keluar setelah memilih Ingat Saya. Buka ulang halaman akun untuk memeriksa bahwa login diminta. Lupa kata sandi melalui email memerlukan konfigurasi email dan tidak aktif pada mode laptop bawaan.

## Uji dari dua akun

- Masuk sebagai admin di http://localhost:5052/auth/admin-login. Buka **Tarif Pengiriman**. Masukkan tarif umum per pesanan dalam rupiah tanpa titik. Klik **Tambah kota**, isi nama kota dan tarif khusus, lalu **Simpan tarif**. Nilai awal Rp0 berarti gratis. Tarif khusus Rp0 juga tetap berlaku meskipun tarif umum lebih besar. Untuk menghapus tarif kota, klik Hapus lalu Simpan tarif.
- Masuk sebagai pembeli di http://127.0.0.1:5052/. Isi alamat saat checkout. Penulisan Batam dan Kota Batam dianggap sama. Jika kota tidak cocok dengan daftar, tarif umum berlaku. Periksa nama kota dan alamat lengkap sebelum mengirim. Tarif tidak dihitung berdasarkan berat atau kecamatan.
- Bandingkan subtotal, ongkir, dan total. Ubah kota tujuan ke kota di luar daftar untuk memeriksa tarif umum. Total pesanan lama tetap. Jika tarif berubah saat checkout, muat ulang dan periksa total sebelum melanjutkan.
- Untuk transfer manual, cocokkan mutasi rekening dengan pesanan sebelum menyetujui bukti. Jangan melakukan transfer sungguhan untuk pengujian. Setelah lunas, buka detail pesanan, mulai pengemasan, pilih kurir dan masukkan resi dari bukti kirim. Periksa lagi sebelum menyimpan. Catatan pengiriman terlihat oleh pembeli.
- Pembeli dapat menyalin nomor dari riwayat pesanan dan membukanya di situs kurir. Sistem memeriksa format resi saja. Admin menandai Selesai setelah memastikan paket diterima. Kode lama KW-INT hanya untuk riwayat simulasi.
- Pada laptop, akun admin dengan ID terkecil menjadi pemilik. Buka **Manajemen Akun → Admin** untuk menambah administrator. Pilih ikon mata untuk mengaktifkan atau menonaktifkan admin lain. Konfirmasi memakai kata sandi pemilik. Akun sendiri dilindungi.

## Empat fitur pesanan

Paket ini mencakup pembaruan ongkir, resi dan admin sebelumnya. Bisa langsung dipasang sesudah migrasi MySQL tanpa menjalankan pembaru lama. Saat selesai, pindahkan juga UPDATE-KURO.py lama ke luar folder proyek jika ada.

1. Di riwayat pesanan atau halaman transfer, klik **Batalkan pesanan** hanya jika belum membayar. Tombol berlaku selama bukti pertama belum dikirim. Pesanan yang dibatalkan tetap ada di riwayat dan barang tidak otomatis kembali ke keranjang. Tidak ada pengembalian dana otomatis.
2. Pesanan transfer manual baru memiliki waktu 24 jam dari checkout untuk mengunggah bukti pertama. Halaman transfer menampilkan hitung mundur dan waktu WIB. Bukti yang sedang diverifikasi dan yang perlu diperbaiki tidak terkena batas ini. Pesanan lama tanpa tenggat juga tetap berlaku. Jika sudah membayar tetapi melewati batas, hubungi toko dengan bukti dan nomor pesanan. Jangan transfer dua kali.
3. **Unduh invoice PDF** tersedia setelah pembayaran lunas di riwayat pemilik pesanan. Nominal diambil dari pesanan saat checkout. Untuk menguji gunakan data pengujian yang jelas, jangan lakukan transfer uang sungguhan.
4. Setelah paket dikirim dan benar-benar diterima, pembeli klik **Pesanan Diterima** di riwayat. Status berubah menjadi Selesai dan ulasan terbuka. Admin tetap dapat menyelesaikan pesanan setelah memverifikasi penerimaan.

Waktu berlaku diperiksa di server saat membuka riwayat, transaksi, atau halaman admin dan ketika mengirim bukti atau pembatalan. Bila tidak ada kunjungan, pencatatan di database menunggu pemeriksaan berikutnya. Untuk pemrosesan berkala di VM, tim dapat menjadwalkan `python -m flask --app wsgi:app expire-transfers` tiap menit dengan konfigurasi server. Jangan jalankan perintah VM itu pada MySQL portabel laptop. Midtrans mengikuti status gateway dan tidak mengikuti batas transfer manual.

## Untuk tim di server

1. Gunakan kode dari branch tim yang sudah ditinjau. Lihat README-KURO.md untuk skema inti, kunci, akun, TLS MySQL dan penyimpanan persisten. Jangan salin isi instance dari Windows ke server.
2. Setelah pencadangan dan pemeriksaan tujuan, jalankan `python -m scripts.toko cek`. Jika manual_transfers belum tersedia, siapkan terlebih dahulu lewat `python -m scripts.toko siapkan-transfer`. Untuk menambah shipping_rates gunakan `python -m scripts.toko siapkan-ongkir`. Gunakan akun migrasi yang diizinkan untuk perintah penambahan tabel. Konfirmasi nama database, kembali ke akun aplikasi dan ulangi pemeriksaan. Skrip ini mengharuskan tabel inti KUROWEAR sudah ada.
3. Di konfigurasi privat server, isi KURO_OWNER_ID dengan ID numerik admin aktif yang disetujui tim. Jika kosong, pengelolaan sesama admin terkunci. Mulai ulang layanan. Atur rekening dan tarif secara terpisah pada database tujuan. Midtrans hanya mendukung Sandbox.
4. Jalankan `python -m pytest -q` di lingkungan pengujian. Untuk FR-011, siapkan bukti aplikasi berjalan pada VM, koneksi MySQL dan akses HTTPS melalui alamat resmi tim. Uji alur pelanggan dan admin setelah layanan dimulai ulang. Tutupi data pribadi, detail rekening, kunci dan kata sandi saat mendokumentasikan hasil.
