"""Uji antarmuka demo dengan aplikasi mini, tanpa jaringan atau kredensial."""
from pathlib import Path
import runpy

import pytest
from flask import Blueprint, Flask
from werkzeug.test import Client

demo = runpy.run_path(str(Path(__file__).resolve().parents[1] / "KURO-TUNNEL.py"))
HOST = demo["DOMAIN"]
URL = "https://" + HOST


@pytest.fixture()
def demo_store():
    app = Flask(__name__)
    shop = Blueprint("shop", __name__)
    shop.add_url_rule("/", "home", lambda: "Katalog uji")
    app.register_blueprint(shop)
    app.add_url_rule("/admin", "admin_page", lambda: "Admin uji")
    gate = demo["Storefront"](app)
    gate.activate(HOST)
    return Client(gate), gate


def test_halaman_awal_demo(demo_store):
    client, _ = demo_store
    response = client.get("/", base_url=URL)
    assert response.status_code == 200
    assert "Akses sementara" in response.text
    assert "Katalog uji" not in response.text
    assert "no-store" in response.headers["Cache-Control"]


def test_kode_berlaku_untuk_toko_saja(demo_store):
    client, gate = demo_store
    response = client.post("/_kuro_masuk", base_url=URL, data={"code": gate.code})
    assert response.status_code == 303
    assert client.get("/", base_url=URL).text == "Katalog uji"
    assert client.get("/admin", base_url=URL).status_code == 404


def test_cek_lokal_tanpa_konektor(monkeypatch, capsys):
    import sys
    import types

    def forbidden(*args, **kwargs):
        pytest.fail("Mode cek tidak boleh menjalankan tunnel")

    monkeypatch.setitem(sys.modules, "waitress", types.SimpleNamespace(create_server=forbidden))
    monkeypatch.setattr(sys, "argv", ["KURO-TUNNEL.py", "cek"])
    main = demo["main"]
    for key, value in {
        "shop": lambda: Flask(__name__),
        "cloudflared": lambda: "cloudflared-uji",
        "ready": lambda port: False,
        "run_shop": forbidden, "saved_id": forbidden, "prepare": forbidden,
    }.items():
        monkeypatch.setitem(main.__globals__, key, value)
    main()
    assert "Tunnel belum dibuka" in capsys.readouterr().out
