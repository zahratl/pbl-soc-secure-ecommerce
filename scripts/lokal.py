"""Jalankan KUROWEAR pada laptop dengan SQLite persisten: python -m scripts.lokal"""
import argparse
import base64
import json
import os
from pathlib import Path
import secrets
import sys

from sqlalchemy.exc import SQLAlchemyError

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / 'instance'
DB = DATA / 'kurowear-lokal.db'
KEYS = DATA / 'kunci-lokal.json'
BANK = DATA / 'rekening-lokal.json'


def private_json(path, values):
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8') as fp:
        json.dump(values, fp)


def local_keys():
    DATA.mkdir(mode=0o700, exist_ok=True)
    if not KEYS.exists():
        if DB.exists():
            raise RuntimeError('Kunci lokal hilang. Pulihkan instance/kunci-lokal.json dari cadangan yang sama dengan database.')
        private_json(KEYS, dict(secret=secrets.token_hex(32),
                                field=base64.urlsafe_b64encode(secrets.token_bytes(32)).decode()))
    try:
        keys = json.loads(KEYS.read_text(encoding='utf-8'))
        if len(bytes.fromhex(keys['secret'])) != 32 or not isinstance(keys['field'], str):
            raise ValueError
        return keys['secret'], keys['field']
    except (ValueError, KeyError, TypeError) as exc:
        raise RuntimeError('Berkas kunci rusak. Pulihkan kunci lokal dari cadangan.') from exc


def local_app():
    # Jalankan dalam proses sendiri sebelum mengimpor app.config.
    secret, field = local_keys()
    os.environ.update(
        PYTHON_DOTENV_DISABLED='1', FLASK_ENV='development', FLASK_DEBUG='0',
        TRUSTED_PROXY_COUNT='0', RATELIMIT_STORAGE_URI='memory://',
        SECRET_KEY=secret, FIELD_ENCRYPTION_KEY=field,
        MIDTRANS_CLIENT_KEY='', MIDTRANS_SERVER_KEY='', MIDTRANS_IS_PRODUCTION='False',
        SMTP_HOST='', SMTP_USERNAME='', SMTP_SENDER='', SMTP_APP_PASSWORD='', SMTP_PORT='587',
        RESET_PASSWORD_BASE_URL='http://127.0.0.1:5052',
        TRANSFER_BANK='', TRANSFER_ACCOUNT='', TRANSFER_HOLDER='',
    )
    from app import create_app
    from app.services.field_crypto import get_cipher
    get_cipher.cache_clear()
    get_cipher()
    return create_app('local', local_db=DB)


def configure_transfer(app, edit):
    from app.services.manual_transfer import destination
    if edit:
        details = [input(label).strip() for label in ('Nama bank: ', 'Nomor rekening: ', 'Atas nama: ')]
    elif BANK.exists():
        try:
            details = json.loads(BANK.read_text(encoding='utf-8'))
        except ValueError as exc:
            raise RuntimeError('Periksa rekening lokal dengan python -m scripts.lokal rekening') from exc
    else:
        print('Transfer manual belum aktif. Untuk mengaturnya, jalankan python -m scripts.lokal rekening.')
        return
    if not isinstance(details, list) or len(details) != 3 or not all(isinstance(s, str) for s in details):
        raise RuntimeError('Atur ulang rekening lokal lewat python -m scripts.lokal rekening')
    app.config.update(zip(('TRANSFER_BANK', 'TRANSFER_ACCOUNT', 'TRANSFER_HOLDER'), details))
    if not destination():
        raise RuntimeError('Isi bank (1-30 karakter), nomor rekening (1-40 digit) dan nama (1-120 karakter).')
    if edit:
        from tempfile import NamedTemporaryFile
        with NamedTemporaryFile(dir=DATA, mode='w', encoding='utf-8', delete=False) as f:
            json.dump(details, f)
        os.replace(f.name, BANK)
        print('Rekening lokal tersimpan. Jalankan ulang aplikasi untuk memakai perubahan.')


def run(action):
    app = local_app()
    from app.models.user import User
    from scripts.toko import first_admin
    with app.app_context():
        print('Database SQLite lokal:', DB)
        configure_transfer(app, action == 'rekening')
        if action == 'rekening':
            return
        admin = User.query.filter_by(role='admin').first()
        if action == 'cek':
            print('Tabel tersedia. Admin:', 'sudah ada' if admin else 'belum dibuat')
            return
        if not admin:
            print('Buat admin lokal. Gunakan 12-64 karakter dengan huruf besar, kecil, angka dan simbol @$!%*?&_-#.')
            while True:
                try:
                    first_admin()
                    break
                except RuntimeError as exc:
                    print(exc)
                    if User.query.filter_by(role='admin').first():
                        break
    print('Toko  http://127.0.0.1:5052/\nAdmin http://localhost:5052/auth/admin-login')
    print('Biarkan terminal terbuka. Tekan Ctrl+C untuk berhenti.', flush=True)
    app.run(host='127.0.0.1', port=5052, debug=False, use_reloader=False, load_dotenv=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', nargs='?', default='jalan', choices=['jalan', 'cek', 'rekening'])
    try:
        run(parser.parse_args().action)
    except SQLAlchemyError:
        print('Database lokal gagal dibuka. Periksa izin folder instance dan tutup proses lain yang sedang menulis.', file=sys.stderr)
        return 1
    except (OSError, RuntimeError, EOFError, KeyboardInterrupt) as exc:
        print(str(exc) or 'Dibatalkan.', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
