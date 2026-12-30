"""Periksa peluncur lokal di salinan sementara, jauh dari data pengguna."""
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys


def test_sqlite_lokal_terpisah_dan_persisten(tmp_path):
    root = Path(__file__).resolve().parents[1]
    for folder in ('app', 'scripts'):
        shutil.copytree(root / folder, tmp_path / folder,
                        ignore=shutil.ignore_patterns('static', 'uploads', '__pycache__'))
    (tmp_path / '.env').write_text('FLASK_ENV=production\nSMTP_PORT=invalid\n')
    env = dict(os.environ, DATABASE_URL='mysql+pymysql://invalid', FLASK_ENV='production')
    env.pop('PYTHONPATH', None)

    def check():
        return subprocess.run([sys.executable, '-m', 'scripts.lokal', 'cek'],
                              cwd=tmp_path, env=env, capture_output=True, text=True, timeout=45)

    result = check()
    assert result.returncode == 0, result.stderr
    db_path = tmp_path / 'instance' / 'kurowear-lokal.db'
    keys = tmp_path / 'instance' / 'kunci-lokal.json'
    first = keys.read_bytes()
    assert db_path.exists() and first
    conn = sqlite3.connect(db_path)
    try:
        assert conn.execute('SELECT COUNT(*) FROM users').fetchone() == (0,)
        assert conn.execute('SELECT COUNT(*) FROM products').fetchone() == (0,)
        conn.execute('CREATE TABLE cek_persistensi (id INTEGER)')
        conn.execute('INSERT INTO cek_persistensi VALUES (1)')
        conn.commit()
        assert check().returncode == 0
        assert keys.read_bytes() == first
        assert conn.execute('SELECT id FROM cek_persistensi').fetchone() == (1,)
    finally:
        conn.close()
    keys.rename(tmp_path / 'cadangan.json')
    result = check()
    assert result.returncode != 0 and 'Kunci lokal hilang' in result.stderr
    assert not keys.exists()
