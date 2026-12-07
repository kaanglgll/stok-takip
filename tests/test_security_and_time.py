"""Güvenlik açıklarının kapandığını ve saat dilimi düzeltmesini doğrular."""

import base64
import sqlite3
from datetime import datetime

from sqlalchemy import create_engine, inspect

from models import SalesHistory
from tests.conftest import AUTH, add_yarn, sell


def test_veritabani_ve_kaynak_kod_disari_acik_degil(api):
    for path in ("/static/stock_tracker.db", "/static/main.py", "/static/.env"):
        assert api.get(path).status_code == 401  # giriş yok
        assert api.get(path, headers=AUTH).status_code == 404  # giriş olsa bile yok


def test_girissiz_islem_yapilamaz(api):
    assert api.get("/products").status_code == 401
    assert api.post("/products", json={"brand": "x", "name": "x", "category": "x"}).status_code == 401
    assert api.get("/docs").status_code == 401
    wrong = {"Authorization": "Basic " + base64.b64encode(b"kasa:yanlis").decode()}
    assert api.get("/products", headers=wrong).status_code == 401
    assert api.get("/products", headers=AUTH).status_code == 200


def test_health_acik_ve_arayuz_sifreyle_acilir(api):
    assert api.get("/health").status_code == 200
    r = api.get("/", headers=AUTH)
    assert r.status_code == 200 and "<html" in r.text.lower()
    assert api.get("/").headers["www-authenticate"].startswith("Basic")


def test_gece_satisi_dogru_gune_yazilir(api, db):
    add_yarn(api, "Alize", "Angora Gold", [("8690001", "55 Beyaz", 10)])
    sale_id = sell(api, "8690001", 1)["id"]
    # Satışı 12 Eylül 21:30 UTC'ye çek = Türkiye saatiyle 13 Eylül 00:30
    db.get(SalesHistory, sale_id).sale_date = datetime(2026, 9, 12, 21, 30)
    db.commit()

    s12 = api.get("/reports/summary?start_date=2026-09-12&end_date=2026-09-12", headers=AUTH).json()
    s13 = api.get("/reports/summary?start_date=2026-09-13&end_date=2026-09-13", headers=AUTH).json()
    assert s12["order_count"] == 0 and s13["order_count"] == 1

    heat = api.get("/reports/hourly-density?start_date=2026-09-13&end_date=2026-09-13", headers=AUTH).json()
    assert heat == [{"day_of_week": 6, "hour": 0, "count": 1}]  # Pazar 00:xx

    details = api.get("/reports/sales-details?start_date=2026-09-13&end_date=2026-09-13", headers=AUTH).json()
    assert details[0]["sale_date"].endswith("Z") or details[0]["sale_date"].endswith("+00:00")


V1_SCHEMA = """
CREATE TABLE products (id INTEGER NOT NULL, brand VARCHAR(100) NOT NULL, name VARCHAR(200) NOT NULL,
    category VARCHAR(100) NOT NULL, PRIMARY KEY (id));
CREATE TABLE product_variants (id INTEGER NOT NULL, product_id INTEGER NOT NULL, barcode VARCHAR(50),
    color_code VARCHAR(50) NOT NULL, stock_quantity INTEGER NOT NULL, min_stock_level INTEGER NOT NULL,
    purchase_price FLOAT NOT NULL, sale_price FLOAT NOT NULL, PRIMARY KEY (id),
    FOREIGN KEY(product_id) REFERENCES products (id) ON DELETE CASCADE);
CREATE UNIQUE INDEX ix_product_variants_barcode ON product_variants (barcode);
CREATE TABLE sales_history (id INTEGER NOT NULL, variant_id INTEGER NOT NULL, quantity INTEGER NOT NULL,
    total_price FLOAT NOT NULL, payment_method VARCHAR(30) NOT NULL, sale_type VARCHAR(30) NOT NULL,
    customer_name VARCHAR(200), sale_date DATETIME NOT NULL, is_synced BOOLEAN NOT NULL, PRIMARY KEY (id),
    FOREIGN KEY(variant_id) REFERENCES product_variants (id) ON DELETE CASCADE);
CREATE INDEX ix_sales_not_synced ON sales_history (is_synced) WHERE is_synced = 0;
INSERT INTO products VALUES (1, 'Marka', 'İp', 'El Örgü İpi');
INSERT INTO product_variants VALUES (1, 1, '8690001', '55 Beyaz', 9, 2, 58, 80);
INSERT INTO sales_history VALUES (1, 1, 1, 80, 'Nakit', 'Perakende', NULL, '2026-09-12 20:49:59', 0);
INSERT INTO sales_history VALUES (2, 1, 2, 160, 'Kredi Kartı', 'Perakende', NULL, '2026-10-03 09:00:08', 1);
"""


def test_eski_v1_veritabani_veri_kaybetmeden_tasinir(tmp_path):
    """v1 şemasıyla oluşturulmuş bir veritabanı yeni şemaya otomatik taşınır."""
    import database

    old = tmp_path / "v1.db"
    con = sqlite3.connect(old)
    con.executescript(V1_SCHEMA)
    con.close()

    eng = create_engine(f"sqlite:///{old.as_posix()}")
    original_engine = database.engine
    database.engine = eng
    try:
        database.init_db()
        database.init_db()  # ikinci çalıştırma sorunsuz olmalı (idempotent)
    finally:
        database.engine = original_engine

    insp = inspect(eng)
    cols = {c["name"] for c in insp.get_columns("product_variants")}
    assert {"stock_version", "synced_version", "wc_product_id", "wc_variation_id"} <= cols
    assert "wc_order_id" in {c["name"] for c in insp.get_columns("sales_history")}
    assert set(insp.get_table_names()) >= {"wc_orders", "sync_state"}

    con = sqlite3.connect(old)
    assert con.execute("select count(*) from sales_history").fetchone()[0] == 2
    # Taşınan varyasyon "siteye gönderilecek" durumda başlar (ilk senkron tüm stoğu yazar)
    assert con.execute("select stock_quantity, stock_version, synced_version from product_variants").fetchone() == (9, 1, 0)
