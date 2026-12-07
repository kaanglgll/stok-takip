"""
Demo verisi oluşturur: hayali markalar, renkler ve son 30 günün satışları.

Kullanım:
    python seed_demo.py            # stock_tracker.db boşsa doldurur
    python seed_demo.py --force    # var olan veriyi silip yeniden doldurur

Gerçek bir dükkânın verisi değildir; fiyatlar ve markalar uydurmadır.
"""

import os
import random
import sys
from datetime import datetime, timedelta, timezone

os.environ.setdefault("STOCK_TRACKER_TESTING", "1")  # şifre üretmeden çalışsın

from database import Base, SessionLocal, engine, init_db  # noqa: E402
from models import Product, ProductVariant, SalesHistory  # noqa: E402

CATALOG = [
    ("Yumak", "Bebe Soft", "El Örgü İpi", 52, 85,
     ["01 Beyaz", "12 Krem", "45 Pudra", "63 Bebe Mavi", "71 Mint", "88 Lila"]),
    ("Yumak", "Kış Yünü", "El Örgü İpi", 64, 110,
     ["02 Siyah", "18 Antrasit", "27 Bordo", "33 Hardal", "54 Lacivert", "90 Haki"]),
    ("Nakış Evi", "Pamuklu Lif", "El Örgü İpi", 38, 65,
     ["05 Ekru", "21 Mercan", "36 Fıstık Yeşili", "47 Turkuaz", "58 Gül Kurusu"]),
    ("İğne Ucu", "Amigurumi Cotton", "Amigurumi İpi", 29, 49,
     ["10 Beyaz", "14 Sarı", "22 Kırmızı", "39 Kahve", "41 Ten", "66 Gri"]),
    ("Düğmeci", "Ahşap Düğme 20mm", "Tuhafiye", 3, 8, ["Naturel", "Ceviz"]),
    ("Düğmeci", "Metal Fermuar 20cm", "Tuhafiye", 9, 18, ["Siyah", "Gümüş", "Bronz"]),
]

CUSTOMERS = ["Örgü Atölyesi Selin", "Mavi Yumak Kafe", "Hobi Kulübü"]


def main(force: bool) -> None:
    init_db()
    db = SessionLocal()
    if db.query(Product).count() and not force:
        print("Veritabanı boş değil. Yeniden doldurmak için: python seed_demo.py --force")
        return
    if force:
        db.close()
        Base.metadata.drop_all(bind=engine)
        init_db()
        db = SessionLocal()

    rnd = random.Random(42)
    variants = []
    barcode = 8690000100000
    for brand, name, category, buy, sell, colors in CATALOG:
        p = Product(brand=brand, name=name, category=category)
        db.add(p)
        db.flush()
        for color in colors:
            barcode += 1
            v = ProductVariant(
                product_id=p.id, barcode=str(barcode), color_code=color,
                stock_quantity=rnd.randint(0, 40), min_stock_level=5,
                purchase_price=buy, sale_price=sell,
            )
            db.add(v)
            variants.append(v)
    db.flush()

    # Son 30 gün, dükkân saatleri (09:00–20:00 Türkiye saati = 06:00–17:00 UTC)
    today = datetime.now(timezone.utc).replace(tzinfo=None, hour=0, minute=0, second=0, microsecond=0)
    for day in range(30, -1, -1):
        date = today - timedelta(days=day)
        weekend_boost = 1.6 if date.weekday() >= 5 else 1.0
        for _ in range(int(rnd.randint(6, 14) * weekend_boost)):
            v = rnd.choice(variants)
            hour = rnd.choices(range(6, 17), weights=[1, 2, 3, 3, 2, 2, 3, 4, 4, 3, 2])[0]
            when = date + timedelta(hours=hour, minutes=rnd.randint(0, 59))
            kind = rnd.choices(["Perakende", "Toptan", "Online"], weights=[80, 8, 12])[0]
            qty = rnd.randint(5, 20) if kind == "Toptan" else rnd.randint(1, 4)
            unit = v.sale_price * (0.85 if kind == "Toptan" else 1)
            method = "Online" if kind == "Online" else rnd.choice(["Nakit", "Kredi Kartı"])
            db.add(SalesHistory(
                variant_id=v.id, quantity=qty, total_price=round(unit * qty, 2),
                payment_method=method, sale_type=kind,
                customer_name=rnd.choice(CUSTOMERS) if kind == "Toptan" else None,
                sale_date=when, is_synced=True,
            ))
    db.commit()
    print(f"Demo verisi hazır: {len(CATALOG)} ürün, {len(variants)} renk, "
          f"{db.query(SalesHistory).count()} satış.")
    db.close()


if __name__ == "__main__":
    main(force="--force" in sys.argv)
