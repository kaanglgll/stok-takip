"""Stok Takip Sistemi - İplik & Tuhafiye API Entegrasyon Testi"""

import json
import time
import requests

BASE = "http://localhost:8000"


def p(label, r):
    print(f"\n{label}: {r.status_code}")
    print(json.dumps(r.json(), indent=2, ensure_ascii=False))


print("=" * 60)
print("STOK TAKİP SİSTEMİ - İPLİK & TUHAFİYE API TESTİ")
print("(lot_number kaldırıldı, min_stock_level varyasyon seviyesinde)")
print("=" * 60)

# 1. Sağlık kontrolü
p("1. GET /health", requests.get(f"{BASE}/health"))

# 2. Ürün oluştur (min_stock_level artık yok)
p("2. POST /products (Alize Angora Gold)", requests.post(f"{BASE}/products", json={
    "brand": "Alize",
    "name": "Angora Gold",
    "category": "El Örgü İpi"
}))

# 3. Varyasyon ekle - 55 Beyaz (barkodlu)
p("3. POST variant (55 Beyaz, barkodlu)", requests.post(
    f"{BASE}/products/1/variants", json={
        "barcode": "8690000000001",
        "color_code": "55 Beyaz",
        "stock_quantity": 100,
        "min_stock_level": 10,
        "purchase_price": 49.90,
        "sale_price": 99.90
    }
))

# 4. Varyasyon ekle - 60 Siyah (barkodlu)
p("4. POST variant (60 Siyah, barkodlu)", requests.post(
    f"{BASE}/products/1/variants", json={
        "barcode": "8690000000002",
        "color_code": "60 Siyah",
        "stock_quantity": 50,
        "min_stock_level": 5,
        "purchase_price": 45.00,
        "sale_price": 89.90
    }
))

# 5. Varyasyon ekle - 681 Pudra (barkodsuz, nullable test)
p("5. POST variant (681 Pudra, barkodsuz)", requests.post(
    f"{BASE}/products/1/variants", json={
        "color_code": "681 Pudra",
        "stock_quantity": 25,
        "min_stock_level": 3,
        "purchase_price": 40.00,
        "sale_price": 79.90
    }
))

# 6. İkinci ürün ekle
p("6. POST /products (Nako Pırlanta)", requests.post(f"{BASE}/products", json={
    "brand": "Nako",
    "name": "Pırlanta",
    "category": "Tığ"
}))

# 7. Ürünleri listele (varyasyonlarda barkod ve min_stock_level görünmeli)
p("7. GET /products (varyasyonlarda min_stock_level var mı?)", requests.get(f"{BASE}/products"))

# 8. Barkod ile hızlı satış (55 Beyaz - 3 adet, nakit)
start = time.perf_counter()
r = requests.post(f"{BASE}/sales", json={
    "barcode": "8690000000001",
    "quantity": 3,
    "payment_method": "cash"
})
elapsed = (time.perf_counter() - start) * 1000
print(f"\n8. POST /sales (barkod ile 3x 55 Beyaz): {r.status_code} ({elapsed:.1f}ms)")
print(json.dumps(r.json(), indent=2, ensure_ascii=False))

# 9. Barkod ile hızlı satış (60 Siyah - 2 adet, kart)
start = time.perf_counter()
r = requests.post(f"{BASE}/sales", json={
    "barcode": "8690000000002",
    "quantity": 2,
    "payment_method": "card"
})
elapsed = (time.perf_counter() - start) * 1000
print(f"\n9. POST /sales (barkod ile 2x 60 Siyah): {r.status_code} ({elapsed:.1f}ms)")
print(json.dumps(r.json(), indent=2, ensure_ascii=False))

# 10. Stok kontrolü
r = requests.get(f"{BASE}/products")
print(f"\n10. Stok güncellendi mi?")
for prod in r.json():
    for v in prod["variants"]:
        vid = v["id"]
        bc = v.get("barcode", "YOK")
        color = v["color_code"]
        stock = v["stock_quantity"]
        min_s = v["min_stock_level"]
        print(f"   Varyant #{vid} (barkod={bc}, {color}): Stok = {stock}, Min = {min_s}")

# 11. Sync durumu
p("11. GET /sync/status", requests.get(f"{BASE}/sync/status"))

# 12. Manuel sync
p("12. POST /sync/trigger", requests.post(f"{BASE}/sync/trigger"))

# 13. Sync sonrası durum
p("13. GET /sync/status (sonrası)", requests.get(f"{BASE}/sync/status"))

# ───── HATA SENARYOLARI ─────

# 14. Yetersiz stok (barkod ile)
p("14. POST /sales (yetersiz stok)", requests.post(
    f"{BASE}/sales", json={"barcode": "8690000000002", "quantity": 999, "payment_method": "cash"}
))

# 15. Geçersiz barkod ile satış
p("15. POST /sales (geçersiz barkod)", requests.post(
    f"{BASE}/sales", json={"barcode": "INVALID_BARCODE", "quantity": 1, "payment_method": "cash"}
))

# 16. Duplicate barkod ile varyasyon ekleme
p("16. POST variant (duplicate barkod)", requests.post(
    f"{BASE}/products/1/variants", json={
        "barcode": "8690000000001",
        "color_code": "999 Krem",
        "stock_quantity": 10,
        "min_stock_level": 2,
        "purchase_price": 30.00,
        "sale_price": 59.90
    }
))

# 17. Aynı renk tekrarı
p("17. POST variant (duplicate renk)", requests.post(
    f"{BASE}/products/1/variants", json={
        "barcode": "8690000000099",
        "color_code": "55 Beyaz",
        "stock_quantity": 10,
        "min_stock_level": 2,
        "purchase_price": 30.00,
        "sale_price": 59.90
    }
))

# 18. Ürün detay
p("18. GET /products/1 (detay)", requests.get(f"{BASE}/products/1"))

print("\n" + "=" * 60)
print("TÜM TESTLER TAMAMLANDI ✓")
print("=" * 60)
