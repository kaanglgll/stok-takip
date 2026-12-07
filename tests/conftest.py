import base64
import os
import sys
import tempfile
from pathlib import Path

# Ayarlar import sırasında okunduğu için ortam değişkenleri en başta kurulur.
_TMP = Path(tempfile.mkdtemp(prefix="stock_tracker_test_"))
os.environ["STOCK_TRACKER_TESTING"] = "1"
os.environ["POS_USER"] = "kasa"
os.environ["POS_PASSWORD"] = "test-sifre"
os.environ["DATABASE_URL"] = f"sqlite:///{(_TMP / 'test.db').as_posix()}"
for k in ("WC_URL", "WC_CONSUMER_KEY", "WC_CONSUMER_SECRET"):
    os.environ.pop(k, None)

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import main  # noqa: E402
from database import Base, SessionLocal, engine, init_db  # noqa: E402
from tests.fake_woocommerce import KEY, SECRET, FakeStore, create_app  # noqa: E402
from woocommerce import WooCommerceClient  # noqa: E402

AUTH = {"Authorization": "Basic " + base64.b64encode(b"kasa:test-sifre").decode()}


@pytest.fixture(autouse=True)
def fresh_db():
    Base.metadata.drop_all(bind=engine)
    init_db()
    yield


@pytest.fixture
def api():
    with TestClient(main.app) as c:
        yield c


@pytest.fixture
def db():
    s = SessionLocal()
    yield s
    s.close()


@pytest.fixture
def store():
    return FakeStore()


@pytest.fixture
def wc(store):
    http = TestClient(create_app(store), base_url="https://dukkan.test")
    return WooCommerceClient("https://dukkan.test", KEY, SECRET, client=http)


def add_yarn(api, brand, name, colors):
    """colors: [(barkod, renk, stok)] → {barkod: varyant_id}"""
    pid = api.post("/products", json={"brand": brand, "name": name, "category": "El Örgü İpi"},
                   headers=AUTH).json()["id"]
    ids = {}
    for barcode, color, stock in colors:
        r = api.post(f"/products/{pid}/variants", headers=AUTH, json={
            "barcode": barcode, "color_code": color, "stock_quantity": stock,
            "min_stock_level": 2, "purchase_price": 58, "sale_price": 80,
        })
        assert r.status_code == 201, r.text
        ids[barcode] = r.json()["id"]
    return ids


def sell(api, barcode, qty=1, method="Nakit"):
    r = api.post("/sales", headers=AUTH, json={"barcode": barcode, "quantity": qty, "payment_method": method})
    assert r.status_code == 201, r.text
    return r.json()
