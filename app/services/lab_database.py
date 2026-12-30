"""Koneksi MySQL KUROWEAR. Pemeriksaan awal tidak mengubah skema atau data."""
import os
from pathlib import Path

from cryptography.exceptions import InvalidTag
from sqlalchemy import event, inspect, select
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import ArgumentError

from app.extensions import db
from app.services.field_crypto import decrypt_field, get_cipher


def database_url(env):
    raw = env.get('DATABASE_URL', '').strip()
    try:
        if raw:
            url = make_url(raw)
        else:
            url = URL.create('mysql+pymysql', username=env.get('DB_USER'),
                             password=env.get('DB_PASSWORD'), host=env.get('DB_HOST'),
                             port=int(env.get('DB_PORT') or 3306), database=env.get('DB_NAME'))
    except (ArgumentError, ValueError) as exc:
        raise RuntimeError('Periksa format DATABASE_URL atau DB_PORT.') from exc
    if (url.drivername != 'mysql+pymysql' or not url.host or not url.database
            or not url.username or not url.password or (url.port is not None and not 0 < url.port <= 65535)):
        raise RuntimeError('Lengkapi DATABASE_URL MySQL atau DB_HOST, DB_NAME, DB_USER, DB_PASSWORD.')
    if set(url.query) - {'charset'}:
        raise RuntimeError('Gunakan MYSQL_CA_FILE untuk TLS. URL hanya mendukung opsi charset.')
    return url.update_query_dict({'charset': 'utf8mb4'})


def configure_mysql(app):
    url = database_url(os.environ)
    secret = app.config.get('SECRET_KEY') or ''
    if len(secret) < 32 or secret.lower().startswith('ganti_'):
        raise RuntimeError('Gunakan SECRET_KEY aplikasi yang kuat, minimal 32 karakter.')
    get_cipher()
    ca = Path(os.environ.get('MYSQL_CA_FILE') or '~/.kurowear/certs/mysql-ca.pem').expanduser()
    if not ca.is_file():
        raise RuntimeError('Sertifikat CA MySQL belum tersedia. Periksa MYSQL_CA_FILE.')
    app.config.update(
        SQLALCHEMY_DATABASE_URI=url,
        SQLALCHEMY_ENGINE_OPTIONS={
            'pool_pre_ping': True, 'pool_recycle': 1800, 'hide_parameters': True,
            'connect_args': {'ssl_ca': str(ca), 'ssl_verify_cert': True,
                             'ssl_verify_identity': True, 'connect_timeout': 10}
        },
    )


def require_tls(connection, record):
    with connection.cursor() as cur:
        cur.execute("SHOW SESSION STATUS LIKE 'Ssl_cipher'")
        status = cur.fetchone()
        if not status or not status[1]:
            raise RuntimeError('Koneksi database tidak menggunakan TLS.')
        record.info['tls_cipher'] = status[1]


def install_tls_check():
    event.listen(db.engine, 'connect', require_tls)


def check_schema(*, allow_missing_transfer=False, allow_missing_rates=False):
    inspector = inspect(db.engine)
    tables = set(inspector.get_table_names())
    required = set(db.metadata.tables)
    if allow_missing_transfer:
        required.discard('manual_transfers')
    if allow_missing_rates:
        required.discard('shipping_rates')
    missing = required - tables
    if missing:
        raise RuntimeError('Tabel belum tersedia: ' + ', '.join(sorted(missing)))
    problems = []
    for name in sorted(tables.intersection(db.metadata.tables)):
        model = db.metadata.tables[name]
        actual = {c['name']: c for c in inspector.get_columns(name)}
        for column in set(model.c.keys()) - actual.keys():
            problems.append(f'{name}.{column} belum ada')
        for column in actual.keys() - set(model.c.keys()):
            desc = actual[column]
            if not desc['nullable'] and desc['default'] is None and not desc.get('autoincrement'):
                problems.append(f'{name}.{column} wajib diisi tetapi tidak ada di model')
    if problems:
        raise RuntimeError('Skema berbeda. ' + ', '.join(sorted(problems)))
    # Check one existing encrypted field without displaying its contents.
    for name, field in [('orders', 'recipient_name'), ('customer_addresses', 'phone'),
                        ('customer_profiles', 'phone'), ('customer_profiles', 'birth_date')]:
        column = db.metadata.tables[name].c[field + '_enc']
        sample = db.session.scalar(select(column).where(column.is_not(None)).limit(1))
        if sample is not None:
            try:
                decrypt_field(sample, field=f'{name}.{field}')
            except (InvalidTag, ValueError, UnicodeError) as exc:
                raise RuntimeError('Data lama tidak dapat dibaca. Periksa FIELD_ENCRYPTION_KEY tim.') from exc
            break
    return 'manual_transfers' in tables
