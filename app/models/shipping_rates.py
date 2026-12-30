"""Tarif per pesanan. Ongkir historis disimpan pada orders.shipping_cost."""
import re
import unicodedata

from app.extensions import db


class ShippingRates(db.Model):
    __tablename__ = 'shipping_rates'
    id = db.Column(db.Integer, primary_key=True, autoincrement=False)
    base_fee = db.Column(db.Integer, nullable=False)
    cities = db.Column(db.JSON, nullable=False)
    version = db.Column(db.Integer, nullable=False)
    __mapper_args__ = {'version_id_col': version}
    __table_args__ = (db.CheckConstraint('id = 1 AND base_fee >= 0', name='ck_shipping_base'),)


def city_key(name):
    text = ' '.join(unicodedata.normalize('NFKC', name).casefold().split())
    return text.removeprefix('kota ').strip()


def parse_fee(raw):
    if not re.fullmatch('[0-9]{1,8}', raw) or int(raw) > 10000000:
        raise ValueError('Masukkan angka rupiah utuh dari 0 sampai 10000000 tanpa titik.')
    return int(raw)


def parse_rates(form):
    default = parse_fee(form.get('base_fee', '').strip())
    names, fees = form.getlist('city'), form.getlist('fee')
    if len(names) != len(fees) or len(names) > 500:
        raise ValueError('Periksa daftar kota. Maksimal 500 kota.')
    cities = {}
    seen = set()
    for name, raw in zip(names, fees):
        name = ' '.join(name.split())
        raw = raw.strip()
        if not name and not raw:
            continue
        key = city_key(name)
        if not 2 <= len(key) <= 100 or len(name) > 100 or not any(c.isalpha() for c in key):
            raise ValueError('Isi nama kota yang valid untuk setiap tarif.')
        if key in seen:
            raise ValueError('Nama kota ganda. Setiap kota hanya boleh memiliki satu tarif.')
        seen.add(key)
        cities[name] = parse_fee(raw)
    return default, cities


def shipping_fee(address):
    if not address:
        return 0
    rates = db.session.get(ShippingRates, 1)
    if rates is None:
        return 0
    key = city_key(address['city'])
    return next((fee for city, fee in rates.cities.items() if city_key(city) == key), rates.base_fee)
