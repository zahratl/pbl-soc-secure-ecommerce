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


def test_admin_can_follow_verification_link(store_app):
    from html import unescape
    buyer, admin = browser(store_app, 1), browser(store_app, 3)
    url = start(buyer)
    number = url.rsplit('/', 1)[1]
    for state in ['awaiting', 'review', 'rejected', 'review', 'approved']:
        detail = admin.get('/admin/orders/' + number)
        link = unescape(re.search(r'href="([^"]+)">Lihat verifikasi', detail.text)[1])
        assert 'state=' + state in link
        page = admin.get(link)
        assert page.status_code == 200 and number in page.text
        if state == 'awaiting':
            assert upload(buyer, url).status_code == 302
        elif state == 'rejected':
            assert upload(buyer, url, 3, 'blue').status_code == 302
        elif state == 'review':
            assert 'Setujui pembayaran' in page.text
            if 'value="2"' in page.text:
                assert decision(admin, 'reject', reason='Foto buram').status_code == 302
            else:
                assert decision(admin, version=4).status_code == 302


def test_filter_uses_only_available_sizes(store_app):
    with store_app.app_context():
        db.session.add(ProductVariant(product_id=1, color_name='Hitam', size='XL', stock=0))
        db.session.add(ProductVariant(product_id=1, color_name='Putih', size='M', stock=1))
        db.session.commit()
    for path in ('/men', '/all'):
        assert 'data-kw-sizes="M"' in store_app.test_client().get(path).text


def test_knit_in_collection_filters(store_app):
    with store_app.app_context():
        item = db.session.get(Product, 1)
        item.subcategory, item.category = 'Knit', 'unisex'
        db.session.commit()
    for path in ('/men', '/women', '/all'):
        page = store_app.test_client().get(path+'?category=knit')
        assert 'data-kw-category-checkbox value="Knit" checked' in page.text
        assert 'data-kw-category="Knit"' in page.text


def test_tarif_dan_resi_pesanan(store_app):
    app = store_app
    buyer, admin = browser(app, 1), browser(app, 3)
    assert admin.get('/admin/shipping').status_code == 200
    assert buyer.get('/admin/shipping').status_code == 403
    form = dict(version=0, base_fee='25000', city=['Kota Batam', 'Medan'], fee=['12000', '0'])
    assert admin.post('/admin/shipping', data=form).status_code == 302
    assert 'Kota Batam' in admin.get('/admin/shipping').text
    assert '192000' in buyer.get('/cart/checkout?items=1').text
    buyer.post('/cart/transfer', data=dict(items='1', total=180000))
    with app.app_context():
        assert not Order.query.count()
    url = buyer.post('/cart/transfer', data=dict(items='1', total=192000)).location
    assert 'Rp 12.000' in buyer.get(url).text
    admin.post('/admin/shipping', data=dict(version=1, base_fee='9000'))
    assert upload(buyer, url).status_code == 302
    assert decision(admin).status_code == 302
    path = '/admin/orders/' + url.rsplit('/', 1)[1]
    def change(action, resi=''):
        return admin.post(path+'/update', data=dict(action=action, tracking_number=resi, courier='JNE Express Reguler'))
    assert change('processing').status_code == 302
    assert 'NOMOR RESI KURIR' in admin.get(path).text
    for code in ('', 'KW-INT-123456', 'x y z'):
        change('shipped', code)
        with app.app_context():
            assert Order.query.one().fulfillment_status == 'processing'
    change('shipped', 'uJi-987654')
    assert 'UJI-987654' in admin.get(path).text
    page = buyer.get('/customer/my-profile').text
    assert 'UJI-987654' in page and 'jne.co.id/tracking-package' in page
    change('completed')
    with app.app_context():
        o = Order.query.one()
        assert o.fulfillment_status == 'completed'
        assert (o.subtotal, o.shipping_cost, o.total, o.payments[0].gross_amount) == (180000,12000,192000,192000)
        assert db.session.get(ProductVariant,1).stock == 3


def test_tarif_ganda_dan_tarif_lama_ditolak(store_app):
    from app.models.shipping_rates import shipping_fee, ShippingRates
    admin = browser(store_app, 3)
    for amount in ['-1', '10000001', '3.00', '2e3']:
        assert admin.post('/admin/shipping', data=dict(version=0, base_fee=amount)).status_code == 400
    form = dict(version=0, base_fee='10000', city=['Batam', ' KOTA   BATAM '], fee=['0','9000'])
    assert admin.post('/admin/shipping',data=form).status_code == 400
    form.update(city=['Medan','Batam'])
    admin.post('/admin/shipping',data=form)
    admin.post('/admin/shipping',data=dict(version=0,base_fee='100'))
    with store_app.app_context():
        assert shipping_fee({'city':'kota medan'}) == 0
        assert shipping_fee({'city':' BATAM '}) == 9000
        assert shipping_fee({'city':'Padang'}) == 10000
        assert db.session.get(ShippingRates,1).version == 1
    result = browser(store_app,1).post('/cart/save-address', json=dict(recipient_name='Andi', phone='12345678',
                                          full_address='Jalan Bunga',city='Padang'))
    assert result.json['shipping_cost'] == 10000


def test_midtrans_ongkir(store_app, monkeypatch):
    store_app.config.update(MIDTRANS_SERVER_KEY='fake', MIDTRANS_CLIENT_KEY='fake', MIDTRANS_IS_PRODUCTION=False)
    from app.blueprints.cart import routes
    admin, buyer = browser(store_app, 3), browser(store_app, 1)
    admin.post('/admin/shipping',data=dict(version=0,base_fee='15000'))
    seen = []
    def fake_token(number, total, details, customer):
        seen.append((total,details))
        return 'testtoken',None
    monkeypatch.setattr(routes,'request_midtrans_snap_token',fake_token)
    page = buyer.get('/cart/payment-snap?items=1')
    assert 'Rp 15.000' in page.text and 'Rp 195.000' in page.text
    url = '/cart/create-snap-token'
    assert buyer.post(url,json=dict(items='1',total=180000)).status_code == 409
    assert buyer.post(url,json=dict(items='1',total=195000)).status_code == 200
    assert seen[0][0] == sum(i['quantity']*i['price'] for i in seen[0][1]) == 195000
    assert seen[0][1][-1]['id'] == 'SHIPPING'


@pytest.mark.parametrize('laptop', [True,False])
def test_pemilik_kelola_admin(store_app, laptop):
    app=store_app
    app.config.update(LAPTOP=laptop, KURO_OWNER_ID='3' if not laptop else '')
    with app.app_context():
        db.session.get(User,3).set_password('KataSandi123!')
        db.session.commit()
    owner=browser(app,3)
    assert 'Tambah administrator' in owner.get('/admin/users?tab=admin').text
    url='/admin/users/admin/create'
    form=dict(owner_password='KataSandi123!',password='AdminBaru123!',repeat='AdminBaru123!',
              name='Admin Baru',email='baru@example.org')
    assert owner.post(url,data=form).status_code==302
    with app.app_context():
        other=User.query.filter_by(email='baru@example.org').one()
        assert other.role=='admin' and other.check_password(form['password'])
        oid=other.id
    admin=browser(app,oid)
    target=f'/admin/users/admin/{oid}/status'
    data=dict(active='0',owner_password='KataSandi123!')
    assert owner.post('/admin/users/admin/3/status',data=data).status_code==403
    assert admin.post('/admin/users/admin/3/status',data=data).status_code==403
    assert admin.post(url,data=form).status_code==403
    assert 'Nonaktifkan admin' in owner.get('/admin/users?tab=admin&selected='+str(oid)).text
    owner.post(target,data=dict(active='0',owner_password='salah'))
    assert admin.get('/admin/users').status_code==200
    owner.post(target,data=data)
    assert admin.get('/admin/users').status_code==302
    owner.post(target,data=dict(data,active='1'))
    with app.app_context():
        assert db.session.get(User,oid).is_active
    app.config.update(LAPTOP=False,KURO_OWNER_ID='')
    assert owner.post(target,data=data).status_code==403


def test_checkout_hanya_metode_tersedia(store_app):
    buyer = browser(store_app, 1)
    store_app.config.update(MIDTRANS_SERVER_KEY='', MIDTRANS_CLIENT_KEY='')
    checkout = '/cart/checkout?items=1'
    page = buyer.get(checkout).text
    assert 'value="manual" checked' in page and 'value="snap"' not in page
    assert buyer.post('/cart/create-snap-token', json=dict(items='1', total=180000)).status_code == 503
    with store_app.app_context():
        assert not Order.query.count()
    store_app.config.update(MIDTRANS_SERVER_KEY='fake', MIDTRANS_CLIENT_KEY='fake', MIDTRANS_IS_PRODUCTION=False)
    assert 'value="snap" checked' in buyer.get(checkout).text
    store_app.config.update(LAPTOP=True)
    assert 'value="snap"' not in buyer.get(checkout).text


def test_pembatalan_hanya_sebelum_bukti(store_app):
    buyer, other = browser(store_app, 1), browser(store_app, 2)
    url = start(buyer)
    path = '/customer/orders/' + url.split('/')[-1] + '/cancel'
    assert 'Batalkan pesanan' in buyer.get(url).text
    assert other.post(path, data={'version': 1}).status_code == 404
    assert buyer.post(path, data={'version': 9}).status_code == 409
    store_app.config['WTF_CSRF_ENABLED'] = True
    assert buyer.post(path, data={'version': 1}).status_code == 400
    token = re.search('name="csrf_token" value="([^"]+)"', buyer.get(url).text)[1]
    form = {'version': 1, 'csrf_token': token}
    assert buyer.post(path, data=form).status_code == 302
    assert buyer.post(path, data=form).status_code == 409
    store_app.config['WTF_CSRF_ENABLED'] = False
    assert upload(buyer, url).status_code == 409
    page = buyer.get(url).text
    assert 'Dibatalkan' in page and '000123' not in page and 'name="proof"' not in page
    assert 'Dibatalkan' in buyer.get('/customer/my-profile').text
    with store_app.app_context():
        o = Order.query.one()
        assert o.payment_status == o.transfer.state == o.payments[0].transaction_status == 'canceled'
        assert db.session.get(ProductVariant, 1).stock == 5


def set_past_deadline(app):
    from datetime import datetime, timedelta, timezone
    with app.app_context():
        order = Order.query.one()
        order.payments[0].expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
        db.session.commit()


@pytest.mark.parametrize('trigger', ['upload', 'admin', 'cli', 'customer'])
def test_batas_pembayaran(store_app, trigger):
    buyer, admin = browser(store_app, 1), browser(store_app, 3)
    url = start(buyer)
    with store_app.app_context():
        o = Order.query.one()
        seconds = (o.payments[0].expires_at - o.created_at).total_seconds()
        assert 86399 <= seconds <= 86410
    assert 'Batas unggah bukti' in buyer.get('/customer/my-profile').text
    set_past_deadline(store_app)
    if trigger == 'admin':
        assert 'Kedaluwarsa' in admin.get('/admin/transfers?state=expired').text
    elif trigger == 'cli':
        runner = store_app.test_cli_runner()
        for n in (1, 0):
            result = runner.invoke(args=['expire-transfers'])
            assert result.exit_code == 0 and result.output.strip().endswith(str(n))
    elif trigger == 'customer':
        assert 'Kedaluwarsa' in buyer.get('/customer/my-profile').text
    else:
        assert upload(buyer, url).status_code == 409
    with store_app.app_context():
        o = Order.query.one()
        assert o.payment_status == o.transfer.state == o.payments[0].transaction_status == 'expired'
        assert not o.transfer.proof_digest and not o.stock_deducted_at
    assert '000123' not in buyer.get(url).text
    assert upload(buyer, url).status_code == 409
    assert 'Pesanan ditutup' in admin.get('/admin/orders/' + url.split('/')[-1]).text


def test_pesanan_lama_tidak_dibatalkan(store_app):
    buyer = browser(store_app, 1)
    url = start(buyer)
    with store_app.app_context():
        Order.query.one().payments[0].expires_at = None
        db.session.commit()
    assert 'Unggah bukti bayar' in buyer.get(url).text
    assert upload(buyer, url).status_code == 302


def test_bukti_review_dan_ditolak_terlindungi(store_app):
    buyer, admin = browser(store_app, 1), browser(store_app, 3)
    url = start(buyer)
    path = '/customer/orders/' + url.split('/')[-1] + '/cancel'
    assert upload(buyer, url).status_code == 302
    set_past_deadline(store_app)
    assert buyer.post(path, data={'version': 2}).status_code == 409
    assert 'Menunggu verifikasi' in buyer.get(url).text
    assert decision(admin, 'reject', reason='Gambar terpotong').status_code == 302
    assert buyer.post(path, data={'version': 3}).status_code == 409
    assert 'Unggah ulang bukti' in buyer.get(url).text
    assert upload(buyer, url, 3, 'blue').status_code == 302
    assert decision(admin, version=4).status_code == 302
    assert 'Lunas' in buyer.get(url).text


def test_invoice_dan_konfirmasi_pemilik(store_app):
    buyer, other, admin = (browser(store_app, uid) for uid in (1, 2, 3))
    url = start(buyer)
    number = url.split('/')[-1]
    base = '/customer/orders/' + number
    pdf, received = base + '/invoice.pdf', base + '/received'
    assert buyer.get(pdf).status_code == 409
    assert buyer.post(received).status_code == 409
    assert upload(buyer, url).status_code == 302
    assert decision(admin).status_code == 302
    assert other.get(pdf).status_code == 404
    assert other.post(received).status_code == 404
    assert admin.get(pdf).status_code == 403
    assert buyer.post(base + '/cancel', data={'version': 3}).status_code == 409
    assert 'Unduh invoice PDF' in buyer.get(url).text
    assert 'Pesanan Diterima' not in buyer.get('/customer/my-profile').text
    with store_app.app_context():
        item = Order.query.one().items[0]
        item.product_name = 'A & B <Kuro> ' + ('X' * 170)
        db.session.commit()
    response = buyer.get(pdf)
    assert response.status_code == 200 and response.data.startswith(b'%PDF')
    assert response.mimetype == 'application/pdf'
    assert 'no-store' in response.headers['Cache-Control']
    assert number in response.headers['Content-Disposition']
    path = '/admin/orders/' + number + '/update'
    assert admin.post(path, data={'action':'processing'}).status_code == 302
    assert buyer.post(received).status_code == 409
    assert admin.post(path, data=dict(action='shipped', courier='SiCepat',
                                      tracking_number='TEST-12345')).status_code == 302
    assert 'Pesanan Diterima' in buyer.get('/customer/my-profile').text
    assert other.post(received).status_code == 404
    assert buyer.post(received).status_code == 302
    assert buyer.post(received).status_code == 409
    assert 'BERI / LIHAT ULASAN' in buyer.get('/customer/my-profile').text
    with store_app.app_context():
        from app.models.shipment import OrderShipment
        o = Order.query.one()
        assert o.fulfillment_status == 'completed' and o.payment_status == 'paid'
        assert OrderShipment.query.one().completed_at is not None
        assert db.session.get(ProductVariant, 1).stock == 3


def photo_file():
    buffer = io.BytesIO()
    Image.new('RGB', (80, 80), 'blue').save(buffer, 'PNG')
    buffer.seek(0)
    return buffer, 'gambar.png'


def test_profil_avatar_dan_status_pelanggan(store_app, tmp_path):
    store_app.static_folder = str(tmp_path)
    buyer, admin = browser(store_app, 1), browser(store_app, 3)
    path = '/customer/my-profile'
    assert buyer.post(path, data=dict(action='upload_avatar', avatar=photo_file())).status_code == 302
    with store_app.app_context():
        filename = db.session.get(User, 1).avatar_path
        assert filename and (tmp_path / filename).is_file()
    assert filename in buyer.get(path).text
    assert buyer.post(path, data=dict(action='delete_avatar')).status_code == 302
    assert not (tmp_path / filename).exists()
    status = '/admin/users/1/toggle-status'
    assert admin.post(status, data=dict(active='0')).status_code == 302
    assert buyer.get(path).status_code == 302
    assert admin.post(status, data=dict(active='1')).status_code == 302
    assert browser(store_app, 1).get(path).status_code == 200


def test_katalog_foto_pencarian_dan_keranjang(store_app, tmp_path):
    import json
    store_app.static_folder = str(tmp_path)
    buyer, admin = browser(store_app, 1), browser(store_app, 3)
    form = dict(name='Outer Batam', sku='OUT-123', price='300000', category='men',
                description='Jaket hitam', subcategory='Outer', intent='published',
                variants_payload=json.dumps([dict(color_name='Hitam', color_hex='#181818',
                                                 size='M', stock=10, minimum_stock=2)]))
    assert admin.post('/admin/products/create', data=dict(form, photos=photo_file())).status_code == 302
    with store_app.app_context():
        product = Product.query.filter_by(sku='OUT-123').one()
        pid, original = product.id, product.images[0]
        assert (tmp_path / original).exists()
    path = f'/admin/products/{pid}'
    assert admin.post(path+'/edit', data=dict(form, name='Outer Metropolitan', price='350000',
                                             remove_image=original, photos=photo_file())).status_code == 302
    assert not (tmp_path / original).exists()
    assert 'Outer Metropolitan' in buyer.get('/search?q=Metropol').text
    assert 'Outer Metropolitan' not in buyer.get('/search?q=XYZ000').text
    assert buyer.post('/cart/add', data=dict(product_id=pid, color_name='Hitam', size='M', quantity=1)).status_code == 302
    with store_app.app_context():
        assert db.session.get(Product, pid).price == 350000
        item = CartItem.query.filter_by(product_id=pid).one().id
    url = f'/cart/item/{item}'
    assert buyer.post(url+'/quantity', data=dict(delta=1)).status_code == 302
    with store_app.app_context():
        assert db.session.get(CartItem, item).quantity == 2
    assert buyer.post(url+'/remove').status_code == 302
    assert admin.post(path+'/delete').status_code == 302
    with store_app.app_context():
        assert db.session.get(Product, pid) is None and db.session.get(CartItem, item) is None


def test_laporan_periode_dan_ekspor(store_app):
    from datetime import datetime
    buyer, admin = browser(store_app, 1), browser(store_app, 3)
    url = start(buyer)
    number = url.split('/')[-1]
    upload(buyer, url)
    decision(admin)
    with store_app.app_context():
        order = Order.query.one()
        assert order.payment_status == 'paid'
        order.paid_at = datetime(2026, 2, 1, 17, 10)  # 2 Feb 00.10 WIB
        db.session.commit()
    path = '/admin/reports/sales'
    dates = '?start=2026-02-02&end=2026-02-02'
    assert number in admin.get(path + dates).text
    assert number not in admin.get(path + '?start=2026-02-01&end=2026-02-01').text
    for fmt, header in [('pdf', b'%PDF'), ('xlsx', b'PK')]:
        target = path + '/export/' + fmt + dates
        assert buyer.get(target).status_code == 403
        assert admin.get(target).data.startswith(header)


def test_foto_warna_keranjang_checkout_riwayat(store_app):
    with store_app.app_context():
        p = db.session.get(Product, 1)
        p.images = ['img/putih.png', 'img/navy.png', 'img/general.png']
        p.color_images = {'PUTIH': ['img/putih.png'], 'navy': ['img/navy.png']}
        p.variants[0].color_name = 'Navy'
        p.variants.append(ProductVariant(color_name='Putih', color_hex='#ffffff', size='M', stock=4))
        db.session.get(CartItem, 1).color_name = 'Navy'
        db.session.commit()
    buyer = browser(store_app, 1)
    for path in ['/cart/', '/cart/checkout?items=1']:
        html = buyer.get(path).text
        assert '/static/img/navy.png' in html and '/static/img/putih.png' not in html
    start(buyer)
    assert '/static/img/navy.png' in buyer.get('/customer/my-profile').text
    with store_app.app_context():
        assert Order.query.one().items[0].image_path == 'img/navy.png'


def test_tombol_minus_dan_wishlist_keranjang(store_app):
    buyer = browser(store_app, 1)
    url = '/cart/item/1/move-to-wishlist'
    for expected in ('Tersimpan', 'Tambah ke Wishlist'):
        page = buyer.post(url, follow_redirects=True)
        assert page.status_code == 200 and expected in page.text
    with store_app.app_context():
        db.session.get(CartItem, 1).quantity = 8
        db.session.commit()
    assert 'Stok tersisa 5' in buyer.get('/cart/').text
    buyer.post('/cart/item/1/quantity', data=dict(delta=-1))
    with store_app.app_context():
        assert db.session.get(CartItem, 1).quantity == 5
    assert 'Rp 450.000' in buyer.get('/cart/checkout?items=1').text


def test_total_melebihi_kapasitas_database(store_app):
    with store_app.app_context():
        db.session.get(Product, 1).price = 1_500_000_000
        db.session.commit()
    buyer = browser(store_app, 1)
    assert buyer.get('/cart/checkout?items=1').location.endswith('/cart/')
    assert buyer.post('/cart/transfer', data=dict(items='1', total=3000000000)).status_code == 302
    with store_app.app_context():
        assert not Order.query.count() and CartItem.query.count() == 1


def test_admin_filter_transaksi_dan_simpan_riwayat(store_app):
    buyer, admin = browser(store_app, 1), browser(store_app, 3)
    url = start(buyer)
    number = url.split('/')[-1]
    assert admin.post('/admin/products/1/delete').status_code == 302
    with store_app.app_context():
        assert db.session.get(Product, 1)
    buyer.post('/customer/orders/'+number+'/cancel', data={'version': 1})
    assert number in admin.get('/admin/orders?view=transactions&status=cancel&q=LOCAL-1').text
    assert number not in admin.get('/admin/orders?view=transactions&status=expire').text


def test_admin_antrean_pengemasan_dan_tautan(store_app):
    buyer, admin = browser(store_app, 1), browser(store_app, 3)
    url = start(buyer)
    number = url.split('/')[-1]
    upload(buyer, url)
    assert '1 bukti menunggu verifikasi' in admin.get('/admin/dashboard').text
    decision(admin)
    assert '1 bukti menunggu verifikasi' not in admin.get('/admin/dashboard').text
    admin.post('/admin/orders/'+number+'/update', data={'action': 'processing'})
    assert number in admin.get('/admin/orders?status=packing').text
    assert number not in admin.get('/admin/orders?status=processing').text
    for path in ('/', '/women', '/men', '/catalog', '/wishlist', '/product/1'):
        page = buyer.get(path)
        assert page.status_code == 200 and page.text.count('src="/static/js/wishlist.js"') == 1


def test_akses_halaman_utama_sesuai_peran(store_app):
    anon = store_app.test_client()
    admin, buyer = browser(store_app, 3), browser(store_app, 1)
    assert 'href="#"' not in anon.get('/auth/admin-login').text
    for path in ('/admin/dashboard', '/admin/orders', '/admin/transfers', '/admin/users',
                 '/admin/shipping', '/admin/products', '/admin/products/create', '/admin/reports/sales'):
        assert anon.get(path).status_code == 302
        assert buyer.get(path).status_code == 403
        assert admin.get(path).status_code == 200
    for path in ('/cart/', '/cart/checkout', '/customer/my-profile', '/wishlist'):
        assert admin.get(path).status_code == 403
    assert buyer.post('/cart/item/1/quantity', data=dict(delta=1)).status_code == 302
    assert browser(store_app, 2).post('/cart/item/1/remove').status_code == 404
    with store_app.app_context():
        assert db.session.get(CartItem, 1).quantity == 3


def test_pratinjau_toko_admin_tanpa_tombol_pembeli(store_app):
    admin, buyer = browser(store_app, 3), browser(store_app, 1)
    for path in ('/', '/catalog', '/product/1'):
        page = admin.get(path)
        assert page.status_code == 200
        assert 'Kembali ke Dashboard' in page.text
        assert 'aria-label="Keranjang Belanja"' not in page.text
        assert 'aria-label="Wishlist Saya"' not in page.text
        assert 'data-wishlist-product=' not in page.text
        assert 'id="kpdAddCart"' not in page.text
        assert 'aria-label="Keranjang Belanja"' in buyer.get(path).text
    assert 'id="kpdAddCart"' in buyer.get('/product/1').text
