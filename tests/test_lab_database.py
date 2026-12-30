import pytest

from app import create_app
from app.extensions import db
from app.models.user import User
from app.services.lab_database import check_schema, database_url
from scripts.toko import first_admin


@pytest.fixture
def store():
    application = create_app('testing')
    with application.app_context():
        db.create_all()
        yield
        db.session.remove()
        db.drop_all()


@pytest.mark.parametrize('env', [
    {}, {'DATABASE_URL': 'sqlite:///example.db'},
    {'DATABASE_URL': 'mysql+pymysql://a:b@host/shop?ssl_disabled=1'},
    {'DATABASE_URL': 'mysql+pymysql://a:b@host'},
])
def test_no_implicit_fallback(env):
    with pytest.raises(RuntimeError):
        database_url(env)


def test_database_fields_preserve_special_characters():
    url = database_url(dict(DB_HOST='host', DB_PORT='3307', DB_NAME='store', DB_USER='app',
                            DB_PASSWORD='pass:#@/$'))
    assert url.host == 'host' and url.port == 3307 and url.password == 'pass:#@/$'
    assert url.query['charset'] == 'utf8mb4'


def test_check_does_not_create_missing_table(store):
    db.metadata.tables['manual_transfers'].drop(db.engine)
    assert not check_schema(allow_missing_transfer=True)
    with pytest.raises(RuntimeError, match='manual_transfers'):
        check_schema()


def test_first_admin_is_created_only_once(store, monkeypatch):
    answers = iter(['Admin Toko', 'OWNER@example.org'])
    monkeypatch.setattr('builtins.input', lambda *_: next(answers))
    monkeypatch.setattr('scripts.toko.getpass', lambda *_: 'OnlyForTests-45')
    first_admin()
    with pytest.raises(RuntimeError, match='Admin sudah ada'):
        first_admin()
    user = User.query.one()
    assert user.email == 'owner@example.org' and user.role == 'admin'
    assert user.check_password('OnlyForTests-45') and user.password_hash != 'OnlyForTests-45'


def test_existing_customer_is_preserved(store, monkeypatch):
    buyer = User(name='Buyer', email='buyer@example.org', role='customer')
    buyer.set_password('OnlyForTests-80')
    db.session.add(buyer)
    db.session.commit()
    answers = iter(['Admin', 'BUYER@example.org'])
    monkeypatch.setattr('builtins.input', lambda *_: next(answers))
    with pytest.raises(RuntimeError, match='sudah digunakan'):
        first_admin()
    assert User.query.one().role == 'customer'
