"""Kelola koneksi dan admin pertama. Jalankan dengan python -m scripts.toko cek."""
import argparse
from getpass import getpass
import os
import re
import sys

from email_validator import validate_email, EmailNotValidError
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app import create_app
from app.blueprints.auth.forms import PASSWORD_REGEX
from app.extensions import db
from app.models.manual_transfer import ManualTransfer
from app.models.user import User
from app.services.lab_database import check_schema
from app.services.manual_transfer import destination


def first_admin():
    if User.query.filter_by(role='admin').first():
        raise RuntimeError('Admin sudah ada. Akun dan kata sandi lama tidak diubah.')
    name = input('Nama admin: ').strip()
    if not 2 <= len(name) <= 100:
        raise RuntimeError('Nama admin harus 2 sampai 100 karakter.')
    try:
        email = validate_email(input('Email admin: ').strip(), check_deliverability=False).normalized.lower()
    except EmailNotValidError as exc:
        raise RuntimeError('Format email admin tidak sesuai.') from exc
    if len(email) > 120 or User.query.filter(db.func.lower(User.email) == email).first():
        raise RuntimeError('Email terlalu panjang atau sudah digunakan. Akun lama tidak diubah.')
    password = getpass('Kata sandi admin baru (tidak ditampilkan): ')
    if len(password) < 12 or not re.fullmatch(PASSWORD_REGEX, password):
        raise RuntimeError('Gunakan 12-64 karakter dengan huruf besar, kecil, angka dan simbol @$!%*?&_-#.')
    if password != getpass('Ulangi kata sandi: '):
        raise RuntimeError('Kata sandi tidak sama.')
    admin = User(name=name, email=email, role='admin', is_active=True)
    admin.set_password(password)
    db.session.add(admin)
    db.session.commit()
    print('Akun admin permanen berhasil dibuat.')


def run(action):
    app = create_app('maintenance')
    with app.app_context():
        url = db.engine.url
        print(f'Tujuan MySQL/MariaDB = {url.host}:{url.port or 3306}/{url.database}')
        has_table = check_schema(allow_missing_transfer=True, allow_missing_rates=True)
        from app.models.shipping_rates import ShippingRates
        from sqlalchemy import inspect
        if not inspect(db.engine).has_table('shipping_rates'):
            if action == 'siapkan-ongkir':
                if input('Sesudah backup, ketik nama database untuk menambah tabel ongkir: ') != url.database:
                    raise RuntimeError('Dibatalkan. Nama database berbeda.')
                ShippingRates.__table__.create(db.engine, checkfirst=True)
                check_schema(allow_missing_transfer=True)
                print('Tabel shipping_rates dibuat.')
            elif action != 'siapkan-transfer':
                raise RuntimeError('Tabel shipping_rates belum ada. Jalankan siapkan-ongkir dengan akun migrasi.')
        elif action == 'siapkan-ongkir':
            print('Tabel shipping_rates sudah ada.')
        print('TLS terverifikasi. Tabel inti dan kolom yang diperlukan tersedia.')
        print('Admin aktif =', User.query.filter_by(role='admin', is_active=True).count())
        print('Transfer manual =', 'rekening diisi' if destination() else 'belum dikonfigurasi')
        if not has_table:
            if action != 'siapkan-transfer':
                raise RuntimeError('Tabel manual_transfers belum ada. Minta pengelola memeriksa migrasi.')
            if input('Setelah backup, ketik nama database tujuan untuk membuat tabel transfer: ') != url.database:
                raise RuntimeError('Dibatalkan. Nama database berbeda.')
            ManualTransfer.__table__.create(db.engine, checkfirst=True)
            check_schema(allow_missing_rates=True)
            print('Tabel manual_transfers dibuat.')
        elif action == 'siapkan-transfer':
            print('Tabel manual_transfers sudah ada. Tidak ada perubahan.')
        if action == 'admin':
            # Serialize first-admin setup without reserving customer records.
            db.session.rollback()
            with db.engine.connect() as conn:
                lock = 'kuro-admin-' + url.database[:48]
                if conn.scalar(text('SELECT GET_LOCK(:name, 0)'), {'name': lock}) != 1:
                    raise RuntimeError('Pembuatan admin sedang berjalan di sesi lain.')
                try:
                    first_admin()
                finally:
                    conn.execute(text('SELECT RELEASE_LOCK(:name)'), {'name': lock})
        if action == 'cek':
            print('Pemeriksaan selesai. Tidak ada data yang ditulis.')
    if action == 'jalan':
        if os.environ.get('FLASK_ENV') == 'production':
            raise RuntimeError('Gunakan Gunicorn untuk produksi. Perintah jalan hanya untuk laptop.')
        print('Toko http://127.0.0.1:5051/  |  Admin http://localhost:5051/auth/admin-login')
        app.run(host='127.0.0.1', port=5051, debug=False, use_reloader=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['cek', 'siapkan-ongkir', 'siapkan-transfer', 'admin', 'jalan'])
    try:
        run(parser.parse_args().action)
    except SQLAlchemyError as exc:
        code = getattr(getattr(exc, 'orig', None), 'args', (None,))[0]
        detail = {1045: 'Periksa akun layanan atau izin host.', 1049: 'Nama database tidak ditemukan.',
                  1142: 'Hak akses database tidak cukup.', 1062: 'Data sudah ada.',
                  2003: 'Periksa jalur jaringan, nama host, port dan sertifikat CA.',
                  2026: 'Periksa CA dan nama host pada sertifikat.'}.get(code, 'Hubungi pengelola database.')
        print('Operasi database gagal.', detail, file=sys.stderr)
        return 1
    except (RuntimeError, EOFError, KeyboardInterrupt) as exc:
        print(str(exc) or 'Dibatalkan.', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
