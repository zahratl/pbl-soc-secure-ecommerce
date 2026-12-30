"""Bagikan toko pembeli KUROWEAR lewat Cloudflare Tunnel yang dikelola dari laptop.
Sesudah cloudflared tunnel login, jalankan siapkan sekali. Gunakan jalan untuk membuka konektor.
Jalankan di terminal kedua saat KURO-MYSQL.py sudah berjalan. Ctrl+C untuk menutup.
"""
import ipaddress
import json
import os
from pathlib import Path
from uuid import UUID
import tempfile
import queue
import runpy
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time

ROOT = Path(__file__).resolve().parent
LOOPBACK = '127.0.0.1'
DOMAIN = 'kurowears.my.id'
PORT = 5053
NAME = 'kurowear-laptop'
CF = Path.home()/'.cloudflared'
STATE = CF/'kurowears.my.id-laptop.uuid'
COOKIE = '__Host-kuro_visit'
FORM = """<!doctype html><html lang="id"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Akses sementara | KURO WEAR</title>
<style>
*{box-sizing:border-box}body{margin:0;display:grid;place-items:center;min-height:100svh;background:#f3f1e9;color:#191919;font:16px/1.5 system-ui}
main{background:white;padding:clamp(24px,6vw,46px);width:min(92%,430px);border:1px solid #ddd9cb}
b{font-size:24px;letter-spacing:-1px}h1{font-size:23px;margin-top:32px}p{color:#595959}label{font-weight:600}
input,button{font:inherit;width:100%;padding:12px;margin-top:10px;border:1px solid #999}
button{background:#840000;color:white;border:0;font-weight:600;cursor:pointer}strong{color:#840000}</style>
<main><b>KURO</b><h1>Akses sementara ke toko</h1>
<p>Masukkan kode dari pemilik toko. Gunakan data uji dan jangan transfer uang.</p>
{error}
<form action="/_kuro_masuk" method="post" autocomplete="off">
<label for="code">Kode akses</label>
<input id="code" name="code" type="password" maxlength="48" required autocomplete="off" autocapitalize="none" spellcheck="false">
<button>Buka toko</button></form></main></html>"""


def ready(port):
    try:
        with socket.create_connection((LOOPBACK, port), 1):
            return True
    except OSError:
        return False


def shop():
    source = ROOT/'KURO-MYSQL.py'
    folder = ROOT/'instance'/'mysql-laptop'
    if not all(f.is_file() for f in (source, folder/'akses.json', folder/'ca.pem', ROOT/'instance'/'kunci-lokal.json')):
        raise SystemExit('Letakkan file di folder KUROWEAR lama yang sudah berhasil memakai MySQL, sejajar dengan KURO-MYSQL.py.')
    os.chdir(ROOT)
    sys.path.insert(0, str(ROOT))
    module = runpy.run_path(str(source))
    if not ready(module['WEB']):
        raise SystemExit(r'Buka terminal pertama. Jalankan .\.venv\Scripts\python.exe .\KURO-MYSQL.py dan biarkan aktif.')
    cfg = json.loads((folder/'akses.json').read_text(encoding='utf8'))
    if not cfg.get('ready'):
        raise SystemExit('Migrasi MySQL belum selesai. Tunnel tidak dibuka.')
    # Reuse the database connection settings and field key, never run setup or migration.
    app = module['app_for_mysql'](cfg)
    from app.services.lab_database import check_schema
    from scripts.lokal import configure_transfer
    with app.app_context():
        check_schema()
        configure_transfer(app, False)
    return app


class Storefront:
    def __init__(self, app):
        from flask import abort, request
        self.app = app
        self.host = None
        self.code = ''.join(secrets.choice('ABCDEFGHJKLMNPQRSTUVWXYZ23456789') for _ in range(16))
        self.visit = secrets.token_urlsafe(32)
        app.config.update(
            DEBUG=False, TESTING=False, PROPAGATE_EXCEPTIONS=False,
            SECRET_KEY=secrets.token_hex(32), SECRET_KEY_FALLBACKS=None,
            SESSION_COOKIE_SECURE=True, SESSION_COOKIE_HTTPONLY=True,
            SESSION_COOKIE_NAME='__Host-kuro_session', SESSION_COOKIE_PATH='/',
            SESSION_COOKIE_DOMAIN=None, SESSION_COOKIE_SAMESITE='Lax',
            REMEMBER_COOKIE_NAME='__Host-kuro_remember', REMEMBER_COOKIE_SECURE=True,
            REMEMBER_COOKIE_HTTPONLY=True, REMEMBER_COOKIE_SAMESITE='Lax',
            PREFERRED_URL_SCHEME='https', WTF_CSRF_ENABLED=True, WTF_CSRF_SSL_STRICT=True,
            TRUSTED_HOSTS=['localhost'])
        # Validate the matched Flask endpoint before login checks, CSRF and view functions.
        @app.url_value_preprocessor
        def storefront_only(endpoint, values):
            if endpoint is None:
                return
            if endpoint == 'static' or request.blueprint in ('customer', 'shop'):
                return
            if endpoint in ('auth.login', 'auth.logout', 'auth.register', 'auth.forgot_password'):
                return
            if request.blueprint == 'cart' and endpoint not in (
                'cart.payment_snap', 'cart.create_snap_token', 'cart.midtrans_notification', 'cart.payment_status'
            ):
                return
            abort(404)

    def activate(self, host):
        if host != DOMAIN:
            raise ValueError('Nama domain tidak sesuai.')
        self.app.config.update(TRUSTED_HOSTS=[host], RESET_PASSWORD_BASE_URL='https://' + host)
        self.host = host

    def __call__(self, env, start):
        from werkzeug.wrappers import Request, Response
        def headers(status, items, exc_info=None):
            items = [(k, v) for k, v in items if k.lower() not in ('cache-control','referrer-policy')]
            items.extend([('Cache-Control','private, no-store'),('Referrer-Policy','same-origin'),
                          ('X-Robots-Tag','noindex, nofollow, noarchive')])
            return start(status, items, exc_info)
        def respond(resp):
            return resp(env, headers)
        host = self.host
        if not host or env.get('HTTP_HOST','').lower() not in (host, host + ':443'):
            return respond(Response('Alamat tidak sesuai.', status=400))
        origin = 'https://' + host
        if env.get('wsgi.url_scheme') != 'https':
            if env.get('REQUEST_METHOD') in ('GET','HEAD'):
                return respond(Response(status=302, headers={'Location':origin+'/'}))
            return respond(Response('Gunakan HTTPS.', status=403))
        try:
            env['REMOTE_ADDR'] = str(ipaddress.ip_address(env.get('HTTP_CF_CONNECTING_IP','')))
        except ValueError:
            env['REMOTE_ADDR'] = LOOPBACK
        env['HTTP_HOST'] = env['SERVER_NAME'] = host
        env['SERVER_PORT'] = '443'
        req = Request(env)
        if req.method not in ('GET','HEAD','POST'):
            return respond(Response(status=405))
        if req.method == 'POST' and req.headers.get('Origin',origin) != origin:
            return respond(Response('Asal permintaan tidak sesuai.', status=403))
        if not secrets.compare_digest(req.cookies.get(COOKIE,'').encode(), self.visit.encode()):
            error = ''
            if req.method == 'POST':
                if (req.path != '/_kuro_masuk' or req.mimetype != 'application/x-www-form-urlencoded'
                        or not 0 < (req.content_length or 0) <= 256):
                    return respond(Response('Buka ulang halaman utama toko.',status=403))
                if secrets.compare_digest(req.form.get('code','').strip().upper().encode(), self.code.encode()):
                    resp = Response(status=303, headers={'Location':'/'})
                    resp.set_cookie(COOKIE, self.visit, secure=True, httponly=True, samesite='Lax', path='/')
                    return respond(resp)
                error = '<strong>Kode tidak cocok. Periksa terminal kedua.</strong>'
            resp = Response(FORM.replace('{error}', error), status=403 if error else 200, mimetype='text/html')
            resp.headers['Content-Security-Policy'] = "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'; form-action 'self'"
            return respond(resp)
        if req.path == '/_kuro_masuk':
            return respond(Response(status=303, headers={'Location':'/'}))
        return self.app(env, headers)


def cloudflared():
    paths = [os.environ.get('PATH','')]
    for key, sub in [('LOCALAPPDATA', 'Microsoft/WinGet/Links'),('ProgramFiles', 'cloudflared'),
                     ('ProgramFiles(x86)', 'cloudflared')]:
        if os.environ.get(key):
            paths.append(str(Path(os.environ[key])/sub))
    os.environ['NoDefaultCurrentDirectoryInExePath'] = '1'
    path = shutil.which('cloudflared',path=os.pathsep.join(paths))
    if not path or Path(path).resolve().parent == ROOT:
        raise SystemExit('Jalankan winget install --id Cloudflare.cloudflared -e lalu buka ulang VS Code.')
    return path


def child_env():
    allowed = {'SYSTEMROOT','WINDIR','TEMP','TMP','PATH','USERPROFILE','HOME','APPDATA',
               'LOCALAPPDATA','PROGRAMDATA','SYSTEMDRIVE','COMSPEC','PATHEXT','HOMEDRIVE','HOMEPATH'}
    return {k:v for k,v in os.environ.items() if k.upper() in allowed}


def cli(binary, *args):
    # Keep account credentials, SQL settings and cloudflared output out of the console.
    result = subprocess.run([binary, 'tunnel', *args], cwd=CF, env=child_env(), capture_output=True,
                            text=True, encoding='utf-8', errors='replace', timeout=75,
                            stdin=subprocess.DEVNULL)
    if result.returncode:
        if 'create' in args:
            raise SystemExit('Tunnel belum dapat dibuat. Periksa koneksi dan hasil cloudflared tunnel list. Jangan hapus tunnel yang ada.')
        if 'validate' in args:
            raise SystemExit('Konfigurasi tunnel tidak lolos pemeriksaan cloudflared. Periksa versi cloudflared.')
        raise SystemExit('Daftar tunnel tidak dapat dibaca. Periksa internet dan jalankan cloudflared tunnel list untuk melihat kendala.')
    return result.stdout


def find_tunnel(binary):
    raw = cli(binary, 'list', '--name', NAME, '--output', 'json')
    try:
        rows = json.loads(raw) or []
        if not isinstance(rows, list):
            raise ValueError()
        ids = [str(UUID(row['id'])) for row in rows if row.get('name') == NAME]
    except (TypeError, KeyError, AttributeError, ValueError):
        raise SystemExit('Format daftar tunnel tidak dikenali. Periksa cloudflared tunnel list.')
    if len(ids)>1:
        raise SystemExit('Nama tunnel ganda. Periksa cloudflared tunnel list.')
    return ids[0] if ids else None


def check_credentials(uid):
    if not (CF/(uid+'.json')).is_file():
        raise SystemExit('Tunnel sudah ada, namun berkas JSON untuk menjalankannya tidak ada di folder .cloudflared akun Windows ini. Jangan hapus tunnel atau mengirim berkas kunci.')


def prepare(binary):
    if not (CF/'cert.pem').is_file():
        raise SystemExit('Sertifikat tidak ditemukan. Jalankan cloudflared tunnel login dari akun Windows ini.')
    uid = find_tunnel(binary)
    if not uid:
        print('Membuat satu tunnel bernama '+NAME+' tanpa mengubah DNS...',flush=True)
        cli(binary, 'create', NAME)
        for delay in (0, 2, 4):
            time.sleep(delay)
            uid = find_tunnel(binary)
            if uid:
                break
    if not uid:
        raise SystemExit('Nama tunnel belum muncul di Cloudflare. Tunggu sebentar dan jalankan siapkan lagi.')
    check_credentials(uid)
    if STATE.exists():
        if STATE.read_text(encoding='ascii').strip() != uid:
            raise SystemExit('ID tunnel yang tersimpan berbeda. Periksa akun Cloudflare dan tunnel lama sebelum melanjutkan.')
    else:
        with STATE.open('x', encoding='ascii') as f:
            f.write(uid)
    return uid


def saved_id():
    if not STATE.is_file():
        raise SystemExit('Jalankan KURO-TUNNEL.py siapkan dahulu.')
    uid = str(UUID(STATE.read_text(encoding='ascii').strip()))
    check_credentials(uid)
    return uid


def ingress(binary, uid, folder):
    # Only the buyer hostname goes to the guarded Waitress listener.
    # Use a dedicated temporary config. Never modify an existing config.yml.
    filename = Path(folder)/'kurowear.yml'
    cred = (CF/(uid+'.json')).as_posix()
    filename.write_text(
        'tunnel: '+uid+'\ncredentials-file: '+json.dumps(cred, ensure_ascii=False)+
        '\ningress:\n  - hostname: '+DOMAIN+'\n    service: http://127.0.0.1:5053'+
        '\n  - service: http_status:404\n', encoding='utf8')
    cli(binary, '--config', str(filename), 'ingress', 'validate')
    return filename


def watch(proc, events):
    # Do not echo or persist connector output that might contain private information.
    for line in proc.stdout:
        if 'registered tunnel connection' in line.lower():
            events.put('connected')
        elif 'unauthorized' in line.lower() or 'invalid tunnel secret' in line.lower():
            events.put('invalid')
    events.put('closed')


def main():
    if sys.version_info < (3,11):
        raise SystemExit('Gunakan Python dari .venv KUROWEAR.')
    from waitress import create_server
    if sys.argv[1:] not in ([], ['siapkan'], ['jalan'], ['cek']):
        raise SystemExit('Gunakan siapkan, jalan atau cek.')
    action = sys.argv[1] if len(sys.argv)>1 else 'cek'
    binary = cloudflared()
    if ready(PORT):
        raise SystemExit('Port 5053 sedang dipakai. Periksa terminal kedua sebelum memulai.')
    gate = Storefront(shop())
    gate.activate(DOMAIN)
    if action == 'cek':
        print('CEK LOKAL BERHASIL. MySQL terhubung, cloudflared ditemukan, port 5053 tersedia. Tunnel belum dibuka.')
        return
    uid = prepare(binary) if action == 'siapkan' else saved_id()
    with tempfile.TemporaryDirectory(prefix='kurowear-',dir=CF) as folder:
        config = ingress(binary, uid, folder)
        if action == 'siapkan':
            print('TUNNEL SIAP. DNS belum diubah. Konektor belum berjalan.')
            print('Nama tunnel:', NAME)
            print('Target CNAME:',uid+'.cfargotunnel.com')
            print(r'Selanjutnya jalankan .\.venv\Scripts\python.exe .\KURO-TUNNEL.py jalan')
            return
        run_shop(create_server, binary, gate, config, uid)


def run_shop(create_server, binary, gate, config, uid):
    server = create_server(gate, host=LOOPBACK, port=PORT, threads=4,
        trusted_proxy=LOOPBACK, trusted_proxy_count=1, trusted_proxy_headers={'x-forwarded-proto'},
        clear_untrusted_proxy_headers=True, expose_tracebacks=False,
        max_request_body_size=23*1024*1024, channel_timeout=75, asyncore_loop_timeout=1)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    proc = None
    try:
        print('Menghubungkan halaman pembeli ke Cloudflare. Tunggu sebentar...', flush=True)
        proc = subprocess.Popen([binary, 'tunnel', '--config', str(config), '--no-autoupdate', 'run', uid],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding='utf8',
            errors='replace', stdin=subprocess.DEVNULL, env=child_env(), cwd=CF)
        events = queue.Queue()
        threading.Thread(target=watch, args=(proc, events), daemon=True).start()
        linked = False
        until = time.monotonic() + 75
        while time.monotonic() < until and proc.poll() is None:
            try:
                event = events.get(timeout=.4)
            except queue.Empty:
                continue
            if event == 'connected':
                linked = True
                break
            if event == 'invalid':
                raise SystemExit('Kredensial tunnel ditolak. Periksa akun dan tunnel Cloudflare.')
            if event == 'closed':
                break
        if not linked or proc.poll() is not None:
            raise SystemExit('Tunnel belum tersambung. Periksa koneksi internet, tunnel dan versi cloudflared.')
        print('\nKONEKTOR TERSAMBUNG. Periksa rute domain di Cloudflare.\nAlamat toko: https://' + gate.host + '/'
              + '\nTarget CNAME: ' + uid + '.cfargotunnel.com'
              + '\nKode akses: ' + gate.code
              + '\n\nSaat rute dan HTTPS aktif, buka alamat di HP dan ketik kode. Jangan bagikan kode atau tangkapan layar ke publik.'
              + '\nGunakan akun pembeli uji. Pesanan memakai database laptop. Jangan transfer uang.'
              + '\nBiarkan dua terminal tetap terbuka. Ctrl+C di sini menutup tunnel.',flush=True)
        while proc.poll() is None and thread.is_alive():
            time.sleep(4)
            if not ready(5052):
                raise SystemExit('Toko lokal atau MySQL berhenti. Jalankan kembali terminal pertama.')
        raise SystemExit('Koneksi terputus. Jalankan kembali terminal kedua untuk membuka kembali domain.')
    finally:
        gate.host = None
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=6)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
        server.close()
        server.task_dispatcher.shutdown()
        print('Akses tunnel ditutup.')


if __name__ == '__main__':
    try:
        main()
    except KeyboardInterrupt:
        pass
    except subprocess.TimeoutExpired:
        sys.exit('Cloudflare belum merespons. Periksa koneksi dan ulangi langkah terakhir.')
    except ModuleNotFoundError as exc:
        if exc.name == 'waitress':
            sys.exit(r'Jalankan .\.venv\Scripts\python.exe -m pip install waitress==3.0.2')
        sys.exit('Modul belum terpasang: '+str(exc.name)+'. Periksa .venv dan requirements.txt.')
    except Exception as exc:
        print('Tidak dapat membuka toko ('+type(exc).__name__+'). Pastikan terminal pertama menjalankan KURO-MYSQL.py dan toko lokal berfungsi.')
        sys.exit(1)
