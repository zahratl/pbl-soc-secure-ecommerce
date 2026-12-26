import base64
import io
import os
import re

import pytest
from PIL import Image

from app import create_app
from app.config import TestingConfig
from app.extensions import db
from app.models.cart import CartItem
from app.models.customer_address import CustomerAddress
from app.models.manual_transfer import ManualTransfer
from app.models.order import Order
from app.models.product import Product, ProductVariant
from app.models.user import User
from app.services.field_crypto import get_cipher


@pytest.fixture
def store_app(monkeypatch):
    monkeypatch.setenv('KURO_SKIP_CREATE_ALL', '1')
    monkeypatch.setenv('FIELD_ENCRYPTION_KEY', base64.b64encode(os.urandom(32)).decode())
    get_cipher.cache_clear()
    monkeypatch.setattr(TestingConfig, 'RATELIMIT_ENABLED', False, raising=False)
    application = create_app('testing')
    application.config.update(TRANSFER_BANK='Bank Contoh', TRANSFER_ACCOUNT='000123',
                              TRANSFER_HOLDER='Toko Uji', SECRET_KEY='test-only')
    with application.app_context():
        db.create_all()
        for uid in (1, 2, 3):
            db.session.add(User(id=uid, name=f'Pengguna {uid}', email=f'test{uid}@example.org',
                                role='admin' if uid == 3 else 'customer', password_hash='test'))
        db.session.flush()
        db.session.add(CustomerAddress(user_id=1, recipient_name='Pelanggan', city='Batam',
                                       full_address='Jalan Contoh 123', phone='08123456789'))
        product = Product(id=1, sku='KW1', name='Kaus', category='men', subcategory='Tee',
                          price=90000, status='published')
        product.variants = [ProductVariant(id=1, color_name='Hitam', size='M', stock=5)]
        db.session.add(product)
        db.session.flush()
        db.session.add(CartItem(id=1, product_id=1, user_id=1, color_name='Hitam', size='M', quantity=2))
        db.session.commit()
    yield application
    with application.app_context():
        db.session.remove()
        db.drop_all()
    get_cipher.cache_clear()


def browser(app, uid):
    client = app.test_client()
    with app.app_context(), client.session_transaction() as session:
        session['_user_id'] = db.session.get(User, uid).get_id()
        session['_fresh'] = True
    return client


def start(client):
    screen = client.get('/cart/checkout?items=1')
    assert screen.status_code == 200 and b'Bank Contoh' in screen.data
    response = client.post('/cart/transfer', data={'items': '1', 'total': '180000'})
    assert response.status_code == 302 and '/cart/transfer/KW-' in response.location
    assert b'000123' in client.get(response.location).data
    return response.location


def upload(client, url, version=1, color='red', **extra):
    buf = io.BytesIO()
    Image.new('RGB', (40, 50), color).save(buf, 'PNG')
    buf.seek(0)
    return client.post(url, data=dict(proof=(buf, 'transfer.png'), version=version, **extra))


def decision(admin, action='approve', version=2, reason=''):
    return admin.post('/admin/transfers/1/decision',
                      data=dict(action=action, reason=reason, version=version))


def test_reject_resubmit_approve_once(store_app):
    app = store_app
    buyer, admin = browser(app, 1), browser(app, 3)
    url = start(buyer)
    assert upload(buyer, url).status_code == 302
    assert b'Menunggu verifikasi' in buyer.get('/customer/my-profile').data
    assert b'Setujui pembayaran' in admin.get('/admin/transfers').data
    assert b'Lihat verifikasi' in admin.get('/admin/orders/' + url.split('/')[-1]).data
    assert admin.get('/admin/transfers/1/proof').data.startswith(b'\xff\xd8')
    assert decision(admin, 'reject', reason='  ').status_code == 302
    assert decision(admin, 'reject', reason='Nominal terpotong').status_code == 302
    assert b'Nominal terpotong' in buyer.get(url).data
    with app.app_context():
        assert db.session.get(ProductVariant, 1).stock == 5
        assert db.session.get(ManualTransfer, 1).proof_enc.startswith('enc:v1:')
    assert upload(buyer, url, 3, 'blue').status_code == 302
    assert decision(admin, version=2).status_code == 409
    assert decision(admin, version=4).status_code == 302
    assert decision(admin, version=4).status_code == 409
    assert upload(buyer, url, 5).status_code == 409
    assert b'Pembayaran disetujui' in buyer.get(url).data
    assert b'Disetujui' in admin.get('/admin/transfers?state=approved').data
    with app.app_context():
        order = Order.query.one()
        assert order.payment_status == 'paid' and order.paid_at and order.stock_deducted_at
        assert order.transfer.reviewer_id == 3 and not order.transfer.reason
        assert order.payments[0].verified_at and order.total == 180000
        assert db.session.get(ProductVariant, 1).stock == 3
        assert not CartItem.query.count()


def test_private_proof_and_gateway_isolation(store_app):
    app = store_app
    buyer, other = browser(app, 1), browser(app, 2)
    url = start(buyer)
    assert buyer.get(url + '/proof').status_code == 404
    assert upload(buyer, url).status_code == 302
    assert upload(other, url).status_code == 404
    assert other.get(url + '/proof').status_code == 404
    assert other.get(url).status_code == 404
    assert buyer.get(url + '/proof').headers['Cache-Control'] == 'private, no-store'
    assert buyer.get('/admin/transfers/1/proof').status_code == 403
    assert decision(buyer).status_code == 403
    assert buyer.get('/cart/payment-status?order_id=' + url.split('/')[-1]).status_code == 404
    assert buyer.post('/cart/transfer', data=dict(items='1', total=180000)).status_code == 302
    with app.app_context():
        assert Order.query.count() == 1


def test_invalid_files_and_no_stock(store_app):
    app = store_app
    buyer, admin = browser(app, 1), browser(app, 3)
    url = start(buyer)
    for value in (b'not an image', b'x' * (5 * 1024 * 1024 + 1)):
        buyer.post(url, data={'proof': (io.BytesIO(value), 'a.jpg'), 'version': 1})
        assert buyer.get(url + '/proof').status_code == 404
    assert decision(admin, version=1).status_code == 409
    upload(buyer, url)
    with app.app_context():
        db.session.get(ProductVariant, 1).stock = 1
        db.session.commit()
    assert decision(admin).status_code == 302
    with app.app_context():
        order = Order.query.one()
        assert order.transfer.state == 'review' and order.payment_status == 'pending'
        assert not order.stock_deducted_at
        assert db.session.get(ProductVariant, 1).stock == 1


def test_checkout_config_and_amount(store_app):
    app = store_app
    buyer = browser(app, 1)
    buyer.post('/cart/transfer', data=dict(items='1', total=1))
    app.config['TRANSFER_ACCOUNT'] = ''
    assert b'Belum tersedia' in buyer.get('/cart/checkout?items=1').data
    assert buyer.post('/cart/transfer', data=dict(items='1', total=180000)).status_code == 409
    assert buyer.get('/cart/payment-snap?items=1').status_code == 200
    with app.app_context():
        assert not Order.query.count()


def test_csrf(store_app):
    app = store_app
    app.config['WTF_CSRF_ENABLED'] = True
    buyer = browser(app, 1)
    form = buyer.get('/cart/checkout?items=1')
    token = re.search(rb'name="csrf_token" value="([^"]+)"', form.data)[1].decode()
    payload = dict(items='1', total=180000)
    assert buyer.post('/cart/transfer', data=payload).status_code == 400
    response = buyer.post('/cart/transfer', data=dict(**payload, csrf_token=token))
    assert upload(buyer, response.location).status_code == 400
    assert upload(buyer, response.location, csrf_token=token).status_code == 302


def test_duplicate_receipt_and_report(store_app):
    app = store_app
    buyer, admin = browser(app, 1), browser(app, 3)
    first = start(buyer)
    upload(buyer, first)
    assert decision(admin).status_code == 302
    with app.app_context():
        db.session.add(CartItem(id=1, product_id=1, user_id=1, color_name='Hitam', size='M', quantity=2))
        db.session.commit()
    second = start(buyer)
    assert first != second
    upload(buyer, second)
    assert b'sudah digunakan' in buyer.get(second).data
    assert b'Transfer manual' in admin.get('/admin/orders?view=transactions&status=approved').data
    assert b'Menunggu bukti bayar' in admin.get('/admin/orders').data
    assert b'180.000' in admin.get('/admin/dashboard').data
    with app.app_context():
        assert db.session.get(ManualTransfer, 2).state == 'awaiting'


def test_manual_does_not_duplicate_pending_snap(store_app):
    from app.blueprints.cart.routes import checkout_items, current_address, stage_order
    buyer = browser(store_app, 1)
    with store_app.test_request_context('/cart/create-snap-token'):
        from flask_login import login_user
        login_user(db.session.get(User, 1))
        order, payment = stage_order(checkout_items([1]), current_address(), 180000, 'snap')
        order.payment_status = payment.transaction_status = 'pending'
        payment.snap_token = 'sample'
        db.session.commit()
    result = buyer.post('/cart/transfer', data=dict(items='1', total=180000), follow_redirects=True)
    assert b'Selesaikan pembayaran Midtrans' in result.data
    with store_app.app_context():
        assert Order.query.count() == 1 and CartItem.query.count() == 1


@pytest.mark.parametrize(('image_type', 'filename'), [
    ('JPEG', 'bukti.jpg'),
    ('JPEG', 'bukti.jpeg'),
    ('PNG', 'bukti.png'),
])
def test_proof_formats(store_app, image_type, filename):
    buyer, admin = browser(store_app, 1), browser(store_app, 3)
    url = start(buyer)
    buf = io.BytesIO()
    Image.new('RGB', (120, 160), 'green').save(buf, image_type)
    buf.seek(0)
    response = buyer.post(url, data={'proof': (buf, filename), 'version': 1})
    assert response.status_code == 302
    assert b'Menunggu verifikasi' in buyer.get(url).data
    receipt = admin.get('/admin/transfers/1/proof')
    assert receipt.status_code == 200
    with Image.open(io.BytesIO(receipt.data)) as image:
        assert image.format == 'JPEG' and image.size == (120, 160)
        image.verify()
    assert decision(admin).status_code == 302
    assert b'Pembayaran disetujui' in buyer.get(url).data


def test_reject_animated_png(store_app):
    buyer = browser(store_app, 1)
    url = start(buyer)
    buf = io.BytesIO()
    frames = [Image.new('RGB', (40, 50), c) for c in ('blue', 'green')]
    frames[0].save(buf, 'PNG', save_all=True, append_images=frames[1:], duration=100)
    buf.seek(0)
    buyer.post(url, data={'proof': (buf, 'bukti.png'), 'version': 1})
    assert buyer.get(url + '/proof').status_code == 404
    with store_app.app_context():
        assert db.session.get(ManualTransfer, 1).state == 'awaiting'
