"""KUROWEAR • MySQL 8.4 untuk laptop. Jalankan dari folder KUROWEAR dengan Python .venv."""
import argparse
from contextlib import contextmanager, closing
from datetime import datetime, timedelta, timezone
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import secrets
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parent
INST = ROOT / 'instance'
BASE = INST / 'mysql-laptop'
DATA = BASE / 'data'
KEYFILE = INST / 'kunci-lokal.json'
SOURCE = INST / 'kurowear-lokal.db'
CONF = BASE / 'akses.json'
CA = BASE / 'ca.pem'
INIT = BASE / 'mulai.sql'
LOG = BASE / 'server.log'
HOST, PORT, WEB = '127.0.0.1', 3317, 5052
NAME = 'kurowear_laptop'
VERSION = 'mysql-8.4.13.1-winx64'
DIGEST = 'b96b13299bd0e74deaf543ae77d7aea5dac57bfae24ae30902d8899912a43382'


def need(condition, message):
    if not condition:
        raise RuntimeError(message)


def digest(path):
    with path.open('rb') as fp:
        return hashlib.file_digest(fp, 'sha256').hexdigest()


def extract(archive):
    need(digest(archive) == DIGEST, 'Unduhan tidak cocok. Paket dihentikan sebelum dijalankan.')
    with tempfile.TemporaryDirectory(dir=BASE) as temp, zipfile.ZipFile(archive) as z:
        for item in z.infolist():
            if item.filename.endswith(('.pdb', '.lib')) or '/include/' in item.filename:
                continue
            z.extract(item, temp)
        (Path(temp) / VERSION).rename(BASE / VERSION)


def executable():
    need(sys.platform == 'win32' and sys.maxsize > 2**32, 'Unduhan otomatis khusus Windows x64.')
    win = Path(os.environ['SystemRoot']) / 'System32'
    need(all((win / lib).exists() for lib in ('MSVCP140.dll','VCRUNTIME140_1.dll','VCRUNTIME140.dll')),
         'Pasang Microsoft Visual C++ Redistributable x64 dari https://aka.ms/vs/17/release/vc_redist.x64.exe lalu ulangi.')
    exe = BASE / VERSION / 'bin' / 'mysqld.exe'
    if exe.exists():
        return exe
    need(shutil.disk_usage(BASE).free > 2_000_000_000, 'Sediakan setidaknya 2 GB ruang kosong untuk MySQL.')
    archive = BASE / (VERSION + '.zip')
    if not archive.exists() or digest(archive) != DIGEST:
        print('Mengunduh MySQL Community Server 8.4 dari mysql.com (281 MB, sekali saja)...')
        errors = []
        for location in ('https://cdn.mysql.com/Downloads/MySQL-8.4/',
                         'https://cdn.mysql.com/archives/mysql-8.4/'):
            try:
                with urllib.request.urlopen(location + archive.name, timeout=90) as resp, archive.open('wb') as out:
                    for chunk in iter(lambda: resp.read(1024 * 1024), b''):
                        out.write(chunk)
                        print(f'\r{out.tell() // 1_000_000} MB', end='', flush=True)
                print()
                if digest(archive) == DIGEST:
                    break
            except OSError as e:
                errors.append(str(e))
        else:
            raise RuntimeError('Unduhan belum lengkap atau versinya berbeda. Periksa internet dan coba lagi. ' + ' '.join(errors))
    print('Memeriksa dan mengekstrak paket resmi ...')
    extract(archive)
    return exe


def certificates():
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID, ExtendedKeyUsageOID
    now = datetime.now(timezone.utc)
    issuer = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'KUROWEAR local CA')])
    ca_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = serialization.Encoding.PEM
    for is_ca, k, path in [(True, ca_key, CA), (False, key, BASE / 'server.pem')]:
        subject = issuer if is_ca else x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'localhost')])
        cert = (x509.CertificateBuilder().issuer_name(issuer).subject_name(subject)
                .serial_number(x509.random_serial_number()).public_key(k.public_key())
                .not_valid_before(now - timedelta(days=1)).not_valid_after(now + timedelta(days=1825))
                .add_extension(x509.BasicConstraints(ca=is_ca, path_length=None), True)
                .add_extension(x509.SubjectKeyIdentifier.from_public_key(k.public_key()), False)
                .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), False)
                .add_extension(x509.KeyUsage(True, False, not is_ca, False, False, is_ca, is_ca, False, False), True))
        if not is_ca:
            cert = (cert.add_extension(x509.SubjectAlternativeName([
                x509.IPAddress(ipaddress.ip_address(HOST)), x509.DNSName('localhost')]), False)
                .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), False))
        path.write_bytes(cert.sign(ca_key, hashes.SHA256()).public_bytes(pem))
    (BASE / 'server-key.pem').write_bytes(key.private_bytes(
        pem, serialization.PrivateFormat.TraditionalOpenSSL, serialization.NoEncryption()))


def prepare():
    need(KEYFILE.is_file(), 'Kunci lokal belum ditemukan. Gunakan folder KUROWEAR lama yang berisi instance/kunci-lokal.json.')
    if not CONF.exists():
        need(not busy(PORT), 'Port 3317 sudah digunakan. Hentikan aplikasi lain yang memakai port ini terlebih dahulu.')
        need(not DATA.exists(), 'Data MySQL sudah ada tetapi akses.json hilang. Pulihkan cadangan, jangan timpa.')
        need(SOURCE.is_file() and SOURCE.stat().st_size > 0, 'SQLite tidak ditemukan. Pindahkan skrip ke folder KUROWEAR yang dipakai sebelumnya.')
        certificates()
        values = {k: secrets.token_hex(24) for k in ['setup', 'shop', 'session']}
        values['key_id'] = digest(KEYFILE)
        with CONF.open('x', encoding='utf8') as fp:
            json.dump(values, fp)
    cfg = json.loads(CONF.read_text(encoding='utf8'))
    need(cfg['key_id'] == digest(KEYFILE), 'Kunci SQLite telah berubah. Pulihkan kunci yang sesuai dengan MySQL ini.')
    need(all(len(cfg[k]) == 48 and len(bytes.fromhex(cfg[k])) == 24 for k in ('setup','shop','session')),
         'Konfigurasi MySQL lokal rusak.')
    if cfg.get('ready'):
        need((DATA / 'auto.cnf').exists(), 'Data MySQL hilang. Pulihkan folder instance dari cadangan.')
    return cfg


def setup_sql(cfg):
    # MySQL creates root with a random, expired password during --initialize.
    return f"""CREATE DATABASE IF NOT EXISTS {NAME} CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_as_cs;
CREATE DATABASE IF NOT EXISTS kuro_state;
CREATE USER IF NOT EXISTS 'kw_setup'@'127.0.0.1' IDENTIFIED BY '{cfg['setup']}' REQUIRE SSL;
CREATE USER IF NOT EXISTS 'kw_shop'@'127.0.0.1' IDENTIFIED BY '{cfg['shop']}' REQUIRE SSL;
GRANT SHUTDOWN ON *.* TO 'kw_setup'@'127.0.0.1';
GRANT CREATE, REFERENCES, INDEX, SELECT, INSERT ON {NAME}.* TO 'kw_setup'@'127.0.0.1';
GRANT CREATE, SELECT, INSERT ON kuro_state.* TO 'kw_setup'@'127.0.0.1';
GRANT SELECT, INSERT, UPDATE, DELETE ON {NAME}.* TO 'kw_shop'@'127.0.0.1';
"""


def busy(port):
    with socket.socket() as s:
        s.settimeout(.3)
        return s.connect_ex((HOST, port)) == 0


def connect(cfg):
    import pymysql
    return pymysql.connect(host=HOST, port=PORT, user='kw_setup', password=cfg['setup'],
        database=NAME, ssl_ca=str(CA), ssl_verify_cert=True, ssl_verify_identity=True,
        connect_timeout=3, read_timeout=8, autocommit=True)


def shutdown(cfg):
    with connect(cfg) as admin, admin.cursor() as cur:
        cur.execute('SHUTDOWN')


def run_args(exe):
    home = exe.parent.parent
    args = [str(exe), '--no-defaults', '--basedir='+home.as_posix(), '--datadir='+DATA.as_posix(),
            '--secure-file-priv=NULL', '--skip-log-bin', '--mysqlx=OFF']
    if sys.platform == 'win32':
        args += ['--console']
    else:
        args += ['--lc-messages-dir='+(home / 'share/mysql-8.4').as_posix(),
                 '--socket='+(BASE/'k.sock').as_posix()]
    return args


@contextmanager
def server(cfg):
    import pymysql
    proc = None
    if not busy(PORT):
        exe = executable()
        args = run_args(exe)
        with LOG.open('ab') as log:
            if not (DATA / 'auto.cnf').is_file():
                need(not DATA.exists() or not any(DATA.iterdir()), 'Inisialisasi sebelumnya terputus. Periksa server.log di folder mysql-laptop.')
                print('Menyiapkan MySQL baru di laptop...')
                r = subprocess.run(args + ['--initialize'], stdout=log, stderr=log, cwd=BASE)
                need(r.returncode == 0, 'Inisialisasi MySQL gagal. Periksa Visual C++ x64 dan instance/mysql-laptop/server.log.')
            args += ['--bind-address='+HOST, f'--port={PORT}', '--skip-name-resolve',
                     '--require-secure-transport=ON', '--ssl-ca='+CA.as_posix(),
                     '--ssl-cert='+(BASE/'server.pem').as_posix(), '--ssl-key='+(BASE/'server-key.pem').as_posix(),
                     '--max-allowed-packet=64M', '--innodb-buffer-pool-size=128M']
            if not cfg.get('ready'):
                INIT.write_text(setup_sql(cfg), encoding='ascii')
                args += ['--init-file='+INIT.as_posix()]
            proc = subprocess.Popen(args, cwd=BASE, stdout=log, stderr=log,
                creationflags=getattr(subprocess, 'CREATE_NEW_PROCESS_GROUP', 0), start_new_session=os.name!='nt')
    try:
        for _ in range(240):
            need(proc is None or proc.poll() is None, 'MySQL gagal berjalan. Lihat instance/mysql-laptop/server.log.')
            try:
                with connect(cfg) as con, con.cursor() as cur:
                    cur.execute('SELECT VERSION(), DATABASE(), @@server_uuid')
                    ver, dbname, server_id = cur.fetchone()
                    cur.execute("SHOW SESSION STATUS LIKE 'Ssl_cipher'")
                    need(ver.startswith('8.4.') and dbname == NAME and cur.fetchone()[1], 'Server atau TLS tidak sesuai.')
                    need(cfg.get('server_id', server_id) == server_id, 'Identitas server berbeda. Proses dibatalkan.')
                    cfg['server_id'] = server_id
                    print(f'MySQL {ver} | {HOST}:{PORT} | {dbname} | TLS aktif')
                break
            except pymysql.MySQLError as err:
                if not proc or err.args[0] not in (2003, 2013):
                    raise RuntimeError(f'Koneksi lokal gagal ({err.args[0]}). Periksa port {PORT} dan server.log.') from None
                time.sleep(.25)
        else:
            raise RuntimeError('MySQL belum siap. Periksa server.log.')
        INIT.unlink(missing_ok=True)
        yield
    finally:
        if proc and proc.poll() is None:
            try:
                shutdown(cfg)
                proc.wait(timeout=30)
                print('MySQL laptop dihentikan.')
            except (pymysql.MySQLError, OSError, subprocess.TimeoutExpired):
                print('MySQL mungkin masih berjalan. Jalankan kembali dengan opsi stop.')


def backup():
    need(SOURCE.is_file() and SOURCE.stat().st_size > 0, 'Database SQLite sumber tidak ditemukan.')
    folder = Path(tempfile.mkdtemp(prefix='cadangan-'+datetime.now().strftime('%Y%m%d-%H%M%S-'), dir=INST))
    snap = folder / SOURCE.name
    with closing(sqlite3.connect(SOURCE.as_uri() + '?mode=ro', uri=True)) as src, closing(sqlite3.connect(snap)) as dst:
        src.backup(dst)
    for path in (KEYFILE, INST / 'rekening-lokal.json'):
        if path.is_file():
            shutil.copy2(path, folder / path.name)
    uploads = ROOT / 'app/static/uploads'
    if uploads.is_dir():
        shutil.copytree(uploads, folder / 'uploads')
    print('Cadangan pribadi:', folder)
    return snap


def app_for_mysql(cfg):
    keys = json.loads(KEYFILE.read_text(encoding='utf8'))
    os.environ.update(
        PYTHON_DOTENV_DISABLED='1', FLASK_ENV='development', FLASK_DEBUG='0', TRUSTED_PROXY_COUNT='0',
        DATABASE_URL='', DB_HOST=HOST, DB_PORT=str(PORT), DB_NAME=NAME, DB_USER='kw_shop',
        DB_PASSWORD=cfg['shop'], MYSQL_CA_FILE=str(CA), RATELIMIT_STORAGE_URI='memory://',
        SECRET_KEY=cfg['session'], FIELD_ENCRYPTION_KEY=keys['field'],
        TRANSFER_BANK='', TRANSFER_ACCOUNT='', TRANSFER_HOLDER='',
        MIDTRANS_CLIENT_KEY='', MIDTRANS_SERVER_KEY='', MIDTRANS_IS_PRODUCTION='False',
        SMTP_HOST='', SMTP_USERNAME='', SMTP_SENDER='', SMTP_APP_PASSWORD='', SMTP_PORT='587',
        RESET_PASSWORD_BASE_URL=f'http://{HOST}:{WEB}')
    from app import create_app
    from app.services.field_crypto import get_cipher
    get_cipher.cache_clear()
    get_cipher()
    app = create_app('maintenance')
    # In this KUROWEAR version this template flag selects manual-only checkout.
    # The DB engine was already initialized by configure_mysql, with verified TLS.
    app.config.update(TRUSTED_HOSTS=['localhost', HOST])
    app.config['LAPTOP'] = True
    return app


def validate_private(table, row):
    from app.services.field_crypto import decrypt_field
    from cryptography.exceptions import InvalidTag
    for field, value in row.items():
        if field.endswith('_enc') and value is not None:
            context = 'transfer.' + str(row['order_id']) if field == 'proof_enc' else table + '.' + field[:-4]
            try:
                decrypt_field(value, field=context)
            except (InvalidTag, ValueError, UnicodeError):
                raise RuntimeError(f'Kunci tidak sesuai atau data rusak pada {table}.{field}. Impor dibatalkan.') from None


def copy_rows(src, conn, tables):
    import sqlalchemy as sa
    from scripts.migrate_kurowear_sqlite_mysql import adapt
    src.row_factory = sqlite3.Row
    need(src.execute('PRAGMA integrity_check').fetchone()[0] == 'ok', 'Database SQLite rusak.')
    need(src.execute('PRAGMA foreign_key_check').fetchone() is None, 'Ada relasi SQLite yang terputus.')
    names = {r[0] for r in src.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
    # Versi SQLite lama belum mempunyai pengaturan tarif.
    if 'shipping_rates' not in names:
        tables = [t for t in tables if t.name != 'shipping_rates']
    need(names == {t.name for t in tables}, 'Tabel SQLite berbeda dari versi aplikasi ini.')
    need(src.execute("SELECT 1 FROM users WHERE role='admin' AND is_active=1").fetchone(),
         'Admin aktif tidak ada. Periksa folder SQLite yang dipilih.')
    total = 0
    for table in tables:
        cols = {r[1] for r in src.execute(f'PRAGMA table_info("{table.name}")')}
        need(cols == set(table.c.keys()), 'Kolom SQLite berbeda pada tabel ' + table.name)
        need(conn.scalar(sa.select(sa.func.count()).select_from(table)) == 0,
             'Tujuan sudah berisi data. Impor dihentikan tanpa menimpa tabel ' + table.name)
    for table in tables:
        primary = list(table.primary_key.columns)
        count = 0
        for row in src.execute(f'SELECT * FROM "{table.name}"'):
            row = dict(row)
            validate_private(table.name, row)
            values, expected = {}, {}
            for col in table.columns:
                values[col.name], expected[col.name] = adapt(col, row[col.name])
            conn.execute(table.insert().values(values))
            match = sa.and_(*(c == expected[c.name] for c in primary))
            result = conn.execute(sa.select(table).where(match)).mappings().one()
            for name, val in expected.items():
                need(result[name] == val, f'Verifikasi gagal pada {table.name}.{name}. Transaksi dibatalkan.')
            count += 1
        need(count == conn.scalar(sa.select(sa.func.count()).select_from(table)), 'Jumlah data berbeda: '+table.name)
        total += count
        print(f'  {table.name}: {count} baris cocok')
    return total


def migrate(cfg, engine, metadata):
    import sqlalchemy as sa
    from sqlalchemy.dialects.mysql import DATETIME
    need(engine.url.get_backend_name() == 'mysql' and engine.url.host == HOST and
         engine.url.port == PORT and engine.url.database == NAME, 'Tujuan bukan MySQL laptop.')
    dburl = engine.url.set(username='kw_setup', password=cfg['setup'])
    management = sa.create_engine(dburl, hide_parameters=True, poolclass=sa.pool.NullPool,
        connect_args={'ssl_ca':str(CA), 'ssl_verify_cert':True, 'ssl_verify_identity':True, 'connect_timeout':6})
    with management.connect() as conn:
        need(conn.exec_driver_sql('SELECT @@server_uuid').scalar() == cfg['server_id'], 'Identitas server salah.')
        need(conn.exec_driver_sql("SELECT GET_LOCK('kw_laptop_setup', 0)").scalar() == 1, 'Migrasi lain masih berjalan.')
        if not cfg.get('ready'):
            conn.exec_driver_sql('CREATE TABLE IF NOT EXISTS kuro_state.copied (id INT PRIMARY KEY, n INT NOT NULL) ENGINE=InnoDB')
        done = conn.exec_driver_sql('SELECT n FROM kuro_state.copied WHERE id=1').first()
        conn.commit()
        if not done:
            need(not cfg.get('ready'), 'Penanda migrasi hilang. Pulihkan cadangan MySQL.')
            need(not busy(WEB), 'Hentikan server lama dengan Ctrl+C terlebih dahulu.')
            snap = backup()
            # Preserve SQLite microseconds by using DATETIME(6) in the new schema.
            tables = metadata.sorted_tables
            for t in tables:
                t.dialect_options['mysql']['engine'] = 'InnoDB'
                for c in t.columns:
                    if isinstance(c.type, sa.DateTime):
                        c.type = DATETIME(fsp=6)
            metadata.create_all(conn)
            conn.commit()
            with closing(sqlite3.connect(snap.as_uri()+'?mode=ro', uri=True)) as src, conn.begin():
                engines = dict(conn.exec_driver_sql('SELECT TABLE_NAME, ENGINE FROM information_schema.TABLES WHERE TABLE_SCHEMA=DATABASE()').all())
                need(engines == {t.name:'InnoDB' for t in tables}, 'Tabel tujuan berbeda dari skema InnoDB yang diperlukan.')
                total = copy_rows(src, conn, tables)
                need(not busy(WEB), 'Server lama aktif. Tutup lalu ulangi.')
                conn.execute(sa.text('INSERT INTO kuro_state.copied(id,n) VALUES (1,:n)'), {'n':total})
            print(f'MIGRASI BERHASIL: {total} baris dalam {len(tables)} tabel diverifikasi dan disimpan.')
        else:
            # Jalur upgrade untuk laptop yang sudah selesai migrasi.
            metadata.tables['shipping_rates'].create(conn, checkfirst=True)
            conn.commit()
            print('MySQL sudah siap. Data SQLite tidak diimpor ulang.')
        if not cfg.get('ready'):
            cfg['ready'] = True
            tmp = CONF.with_suffix('.tmp')
            tmp.write_text(json.dumps(cfg), encoding='utf8')
            os.replace(tmp, CONF)


def run(action):
    need((ROOT/'scripts/lokal.py').is_file() and (ROOT/'app').is_dir(), 'Letakkan KURO-MYSQL.py di samping JALANKAN-LOKAL.cmd.')
    need(KEYFILE.exists(), 'Buka proyek lama yang berisi instance/kunci-lokal.json dan data SQLite kamu.')
    os.chdir(ROOT)
    os.umask(0o077)
    if action == 'stop':
        need(CONF.exists(), 'MySQL laptop belum dibuat.')
        if busy(PORT):
            shutdown(json.loads(CONF.read_text(encoding='utf8')))
            print('Permintaan penghentian dikirim ke MySQL laptop.')
        else:
            print('MySQL laptop sudah berhenti.')
        return
    if action == 'jalan' or not CONF.exists():
        need(not busy(WEB), 'Port 5052 terpakai. Tekan Ctrl+C di terminal server SQLite lalu ulangi.')
    BASE.mkdir(exist_ok=True)
    cfg = prepare()
    with server(cfg):
        app = app_for_mysql(cfg)
        from app.extensions import db
        from app.services.lab_database import check_schema
        from scripts.lokal import configure_transfer
        with app.app_context():
            engine = db.engine
            migrate(cfg, engine, db.metadata)
            check_schema()
            configure_transfer(app, action == 'rekening')
            with engine.connect() as conn:
                ver, name, account = conn.exec_driver_sql('SELECT VERSION(), DATABASE(), CURRENT_USER()').one()
                print(f'Aplikasi terhubung ke MySQL {ver} | Database {name} | User {account}')
                for t in ('users','products','orders','manual_transfers','product_reviews'):
                    print(t, conn.exec_driver_sql('SELECT COUNT(*) FROM '+t).scalar())
        try:
            if action == 'jalan':
                print('Toko  http://127.0.0.1:5052/\nAdmin http://localhost:5052/auth/admin-login')
                print('Gunakan akun lama. Tekan Ctrl+C untuk berhenti.', flush=True)
                app.run(host=HOST, port=WEB, debug=False, use_reloader=False, load_dotenv=False)
        finally:
            engine.dispose()


def main():
    if sys.version_info < (3, 11):
        print('Gunakan Python 3.11 atau lebih baru dari .venv KUROWEAR.')
        return 1
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('action', nargs='?', default='jalan', choices=['jalan','cek','rekening','stop'])
    try:
        import pymysql
        from sqlalchemy.exc import SQLAlchemyError
    except ModuleNotFoundError:
        print(r'Gunakan .\.venv\Scripts\python.exe .\KURO-MYSQL.py dari folder KUROWEAR yang lama.')
        return 1
    try:
        run(p.parse_args().action)
        return 0
    except KeyboardInterrupt:
        print('Proses dihentikan.')
    except (pymysql.MySQLError, SQLAlchemyError) as exc:
        err = getattr(exc, 'orig', exc)
        print('Gagal memproses MySQL. Kode:', err.args[0] if err.args and isinstance(err.args[0], int) else type(err).__name__)
    except (OSError, RuntimeError, sqlite3.Error, zipfile.BadZipFile) as exc:
        print('Gagal:', exc)
    except (KeyError, ValueError, TypeError) as exc:
        print('Periksa format data dan konfigurasi lokal.', type(exc).__name__)
    print('SQLite asli tetap ada. Jangan menghapus folder instance atau membagikan isi file kunci.')
    return 1


if __name__ == '__main__':
    raise SystemExit(main())
