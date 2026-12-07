"""İki yönlü WooCommerce senkronu — uçtan uca testler (sahte site ile)."""

from datetime import datetime, timedelta, timezone

from models import ProductVariant, SalesHistory
from sync import run_sync
from tests.conftest import AUTH, add_yarn, sell


def stock(db, vid):
    db.expire_all()
    return db.get(ProductVariant, vid).stock_quantity


def setup_shop(api, store, db, wc):
    """Dükkân: 1 değişken ürün (3 renk) + 1 basit ürün. Site aynı SKU'larla kurulu."""
    ids = add_yarn(api, "Alize", "Angora Gold", [("8690001", "55 Beyaz", 10),
                                                  ("8690002", "515 Mavi", 5),
                                                  ("8690003", "01 Siyah", 1)])
    ids |= add_yarn(api, "Nako", "Pırlanta", [("8690004", "01 Beyaz", 7)])
    store.add_variable(["8690001", "8690002", "8690003"])
    store.add_simple("8690004")
    run_sync(db, wc)  # ilk tur: eşleme + tüm stokları siteye yaz
    return ids


def test_ilk_senkron_tum_stoklari_siteye_yazar(api, store, db, wc):
    setup_shop(api, store, db, wc)
    assert [store.stock_of(s) for s in ("8690001", "8690002", "8690003", "8690004")] == [10, 5, 1, 7]


def test_degisiklik_yoksa_tek_istek(api, store, db, wc):
    setup_shop(api, store, db, wc)
    report = run_sync(db, wc)
    assert report.requests == 1  # sadece "yeni sipariş var mı?"
    assert report.pushed == 0


def test_dukkan_satisi_siteye_yansir(api, store, db, wc):
    ids = setup_shop(api, store, db, wc)
    sell(api, "8690001", 3)
    sell(api, "8690004", 2)
    report = run_sync(db, wc)
    assert report.pushed == 2
    assert store.stock_of("8690001") == 7 and store.stock_of("8690004") == 5
    db.expire_all()
    assert all(s.is_synced for s in db.query(SalesHistory).all())


def test_online_siparis_dukkan_stogundan_duser(api, store, db, wc):
    ids = setup_shop(api, store, db, wc)
    store.place_order(501, [("8690002", 2)])
    report = run_sync(db, wc)
    assert report.orders_applied == 1
    assert stock(db, ids["8690002"]) == 3
    sale = db.query(SalesHistory).filter(SalesHistory.wc_order_id == 501).one()
    assert (sale.sale_type, sale.payment_method, sale.customer_name) == ("Online", "Online", "Ayşe Yılmaz")
    assert store.stock_of("8690002") == 3

    # Aynı sipariş tekrar gelse bile iki kez düşülmez
    report = run_sync(db, wc)
    assert report.orders_applied == 0 and stock(db, ids["8690002"]) == 3


def test_iptal_edilen_siparis_stogu_geri_ekler(api, store, db, wc):
    ids = setup_shop(api, store, db, wc)
    store.place_order(502, [("8690001", 4)])
    run_sync(db, wc)
    assert stock(db, ids["8690001"]) == 6
    store.set_status(502, "cancelled")
    report = run_sync(db, wc)
    assert report.orders_reverted == 1
    assert stock(db, ids["8690001"]) == 10
    assert db.query(SalesHistory).filter(SalesHistory.wc_order_id == 502).count() == 0
    assert store.stock_of("8690001") == 10


def test_ilk_calistirmadan_onceki_eski_siparisler_alinmaz(api, store, db, wc):
    ids = add_yarn(api, "Alize", "Angora Gold", [("8690001", "55 Beyaz", 10)])
    store.add_variable(["8690001"])
    store.place_order(400, [("8690001", 3)], when=datetime.now(timezone.utc) - timedelta(days=30))
    run_sync(db, wc)
    run_sync(db, wc)
    assert stock(db, ids["8690001"]) == 10


def test_son_yumak_iki_kanaldan_satilirsa_gorunur_olur(api, store, db, wc):
    ids = setup_shop(api, store, db, wc)  # 8690003: stok 1
    sell(api, "8690003", 1)  # kasada son yumak satıldı
    store.place_order(503, [("8690003", 1)])  # senkron arası sitede de satıldı
    report = run_sync(db, wc)
    assert report.oversold == ["#503 8690003"]
    assert stock(db, ids["8690003"]) == -1  # eksi stok = fazla satış görünür
    assert store.stock_of("8690003") == 0  # siteye eksi değil 0 yazılır
    crit = api.get("/reports/critical-stock", headers=AUTH).json()
    assert any(c["barcode"] == "8690003" and c["stock_quantity"] == -1 for c in crit)


def test_gonderim_sirasinda_gelen_satis_kaybolmaz(api, store, db, wc, monkeypatch):
    ids = setup_shop(api, store, db, wc)
    sell(api, "8690001", 1)  # stok 9, kirli
    original = wc.batch_update_stock

    def slow_batch(parent, updates):
        result = original(parent, updates)  # siteye 9 yazıldı...
        sell(api, "8690001", 1)  # ...tam o sırada kasada bir satış daha (stok 8)
        return result

    monkeypatch.setattr(wc, "batch_update_stock", slow_batch)
    run_sync(db, wc)
    monkeypatch.setattr(wc, "batch_update_stock", original)
    assert store.stock_of("8690001") == 9  # henüz eski değer
    run_sync(db, wc)  # varyasyon kirli kaldığı için tekrar gönderilir
    assert store.stock_of("8690001") == 8


def test_site_erisilemezse_sonra_tekrar_dener(api, store, db, wc):
    ids = setup_shop(api, store, db, wc)
    sell(api, "8690004", 3)
    store.down = True
    report = run_sync(db, wc)
    assert report.errors and report.pushed == 0
    status = api.get("/sync/status", headers=AUTH).json()
    assert status["pending_variants"] == 1 and status["pending_count"] == 1
    store.down = False
    report = run_sync(db, wc)
    assert report.pushed == 1 and store.stock_of("8690004") == 4


def test_sitede_olmayan_barkod_her_turda_tum_siteyi_taratmaz(api, store, db, wc):
    setup_shop(api, store, db, wc)
    add_yarn(api, "Örsan", "Bebe", [("8690099", "Pembe", 5)])  # sitede yok
    first = run_sync(db, wc)
    assert first.not_on_site == ["8690099"]
    second = run_sync(db, wc)
    assert second.requests == 1  # 30 dk dolmadan site yeniden taranmaz


def test_bilinmeyen_barkodlu_online_siparis_atlanir(api, store, db, wc):
    setup_shop(api, store, db, wc)
    store.add_simple("SADECE-SITEDE", 5)
    store.place_order(504, [("SADECE-SITEDE", 1), ("8690001", 1)])
    report = run_sync(db, wc)
    assert report.unknown_skus == ["SADECE-SITEDE"]
    assert db.query(SalesHistory).filter(SalesHistory.wc_order_id == 504).count() == 1


def test_barkod_degisince_yeniden_eslenir(api, store, db, wc):
    ids = setup_shop(api, store, db, wc)
    store.add_simple("YENI-BARKOD", 0)
    r = api.put(f"/variants/{ids['8690004']}", headers=AUTH, json={"barcode": "YENI-BARKOD"})
    assert r.status_code == 200
    run_sync(db, wc)
    assert store.stock_of("YENI-BARKOD") == 7


def test_kis_yogunlugu_1600_urun_az_istek(api, store, db, wc):
    """40 iplik × 40 renk = 1600 varyasyon; hepsi aynı turda değişse bile istek sayısı makul."""
    from models import Product

    for i in range(40):
        p = Product(brand="Marka", name=f"İp {i}", category="El Örgü İpi")
        db.add(p)
        db.flush()
        skus = [f"{i:02d}{c:02d}" for c in range(40)]
        for sku in skus:
            db.add(ProductVariant(product_id=p.id, barcode=sku, color_code=sku, stock_quantity=20,
                                  min_stock_level=2, purchase_price=50, sale_price=80))
        store.add_variable(skus)
    db.commit()

    first = run_sync(db, wc)
    assert first.pushed == 1600
    # İlk turda sipariş sorgusu yapılmaz (sadece başlangıç noktası kaydedilir):
    # 1 ürün listesi + 40 varyasyon listesi + 40 batch
    assert first.requests == 81

    for k in range(200):  # yoğun bir kış günü: 200 satış
        sell(api, f"{k % 40:02d}{(k * 7) % 40:02d}")
    busy = run_sync(db, wc)
    assert busy.requests <= 41  # 1 sipariş + değişen her iplik için en fazla 1 batch
    # Sitedeki 1600 stoğun tamamı dükkândakiyle birebir aynı olmalı
    db.expire_all()
    local = {v.barcode: v.stock_quantity for v in db.query(ProductVariant).all()}
    assert all(store.stock_of(sku) == qty for sku, qty in local.items())
    assert sum(20 - q for q in local.values()) == 200
