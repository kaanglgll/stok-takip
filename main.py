"""
Stok Takip Sistemi - FastAPI Backend
=====================================
Yerel ağda çalışan, SQLite tabanlı, yüksek hızlı stok takip API'si.

Başlatmak için (sadece bu bilgisayardan erişim):
    uvicorn main:app --port 8000

Dükkândaki başka cihazlardan (ör. tablet) erişim gerekiyorsa:
    uvicorn main:app --host 0.0.0.0 --port 8000
Her iki durumda da giriş şifresi (.env → POS_USER / POS_PASSWORD) zorunludur.
"""

import logging
from contextlib import asynccontextmanager
from datetime import date

from fastapi import Depends, FastAPI, HTTPException, Query, status
from fastapi.responses import FileResponse
from sqlalchemy import case, func
from sqlalchemy.orm import Session, joinedload, subqueryload

from config import BASE_DIR, settings
from database import get_db, init_db
from models import Product, ProductVariant, SalesHistory, SyncState, WcOrder
from security import BasicAuthMiddleware
from schemas import (
    CriticalStockItem,
    HourlyDensityItem,
    InventoryValuationResponse,
    PaymentTypeItem,
    ProductCreate,
    ProductResponse,
    ProductUpdate,
    ProductVariantCreate,
    ProductVariantResponse,
    ProductVariantUpdate,
    ReportSummaryResponse,
    RevenueTrendItem,
    SaleCreate,
    SaleDetailItem,
    SaleResponse,
    SyncStatusResponse,
    TopSellerItem,
)
from scheduler import start_scheduler, stop_scheduler, sync_job

# ──────────────────────────────────────────────
# Logging yapılandırması
# ──────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s │ %(name)-28s │ %(levelname)-7s │ %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("stock_tracker.api")


# ──────────────────────────────────────────────
# Uygulama yaşam döngüsü (lifespan)
# ──────────────────────────────────────────────
@asynccontextmanager
async def lifespan(app: FastAPI):
    """Uygulama başlatılırken ve kapatılırken çalışacak işlemler."""
    # Başlangıç: Tabloları oluştur ve zamanlayıcıyı başlat
    init_db()
    logger.info("✓ Veritabanı tabloları oluşturuldu/doğrulandı.")
    start_scheduler()
    yield
    # Kapanış: Zamanlayıcıyı durdur
    stop_scheduler()


# ──────────────────────────────────────────────
# FastAPI uygulaması
# ──────────────────────────────────────────────
app = FastAPI(
    title="Stok Takip Sistemi API",
    description=(
        "Yerel ağda çalışan, SQLite tabanlı stok takip sistemi. "
        "Ürün yönetimi, varyasyon takibi, hızlı satış ve "
        "arka planda bulut senkronizasyonu sağlar."
    ),
    version="1.0.0",
    lifespan=lifespan,
)
app.add_middleware(BasicAuthMiddleware, user=settings.pos_user, password=settings.pos_password)


def local_time(column):
    """UTC saklanan zamanı raporlar için Türkiye saatine çevirir (SQLite)."""
    return func.datetime(column, f"{settings.tz_offset_hours:+d} hours")


# ══════════════════════════════════════════════
# ÜRÜN İŞLEMLERİ
# ══════════════════════════════════════════════


@app.post(
    "/products",
    response_model=ProductResponse,
    status_code=status.HTTP_201_CREATED,
    tags=["Ürünler"],
    summary="Yeni ana ürün ekle",
)
def create_product(product: ProductCreate, db: Session = Depends(get_db)):
    """
    Yeni bir ana ürün oluşturur.

    - **brand**: Marka adı
    - **name**: Ürün adı
    - **category**: Kategori
    """
    db_product = Product(**product.model_dump())
    db.add(db_product)
    db.commit()
    db.refresh(db_product)

    logger.info(f"Yeni ürün oluşturuldu: {db_product.name} (#{db_product.id})")
    return db_product


@app.get(
    "/products",
    response_model=list[ProductResponse],
    tags=["Ürünler"],
    summary="Ürünleri listele",
)
def list_products(
    category: str | None = Query(None, description="Kategoriye göre filtrele"),
    search: str | None = Query(None, description="Ürün adı veya marka ara"),
    skip: int = Query(0, ge=0, description="Atlanacak kayıt sayısı"),
    limit: int = Query(100, ge=1, le=500, description="Döndürülecek maksimum kayıt"),
    db: Session = Depends(get_db),
):
    """
    Tüm ürünleri varyasyonları ve stok miktarlarıyla birlikte listeler.

    Opsiyonel filtreler:
    - **category**: Belirli bir kategorideki ürünleri getir
    - **search**: Ürün adı veya markada arama yap
    """
    query = db.query(Product).options(subqueryload(Product.variants))

    if category:
        query = query.filter(Product.category == category)
    if search:
        search_term = f"%{search}%"
        query = query.filter(
            (Product.name.ilike(search_term)) | (Product.brand.ilike(search_term))
        )

    products = query.offset(skip).limit(limit).all()
    return products


@app.get(
    "/products/{product_id}",
    response_model=ProductResponse,
    tags=["Ürünler"],
    summary="Ürün detayı getir",
)
def get_product(product_id: int, db: Session = Depends(get_db)):
    """Belirli bir ürünü ID'sine göre varyasyonlarıyla birlikte getirir."""
    product = (
        db.query(Product)
        .options(joinedload(Product.variants))
        .filter(Product.id == product_id)
        .first()
    )
    if not product:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Ürün bulunamadı: #{product_id}",
        )
    return product


@app.put(
    "/products/{product_id}",
    response_model=ProductResponse,
    tags=["Ürünler"],
    summary="Ürün bilgilerini güncelle",
)
def update_product(
    product_id: int,
    product_update: ProductUpdate,
    db: Session = Depends(get_db),
):
    """
    Ana ürün bilgilerini (Marka, Ad, Kategori) günceller.
    Sadece gönderilen alanlar güncellenir.
    """
    db_product = db.query(Product).filter(Product.id == product_id).first()
    if not db_product:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Ürün bulunamadı: #{product_id}",
        )

    update_data = product_update.model_dump(exclude_unset=True)
    if not update_data:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Güncellenecek alan belirtilmedi.",
        )

    for field, value in update_data.items():
        setattr(db_product, field, value)

    db.commit()
    db.refresh(db_product)
    logger.info(f"Ürün güncellendi: #{product_id} → {update_data}")
    return db_product


@app.delete(
    "/products/{product_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    tags=["Ürünler"],
    summary="Ürünü ve tüm varyasyonlarını sil",
)
def delete_product(product_id: int, db: Session = Depends(get_db)):
    """
    Ana ürünü ve cascade mantığıyla ona bağlı tüm varyasyonları siler.
    """
    db_product = (
        db.query(Product)
        .options(joinedload(Product.variants))
        .filter(Product.id == product_id)
        .first()
    )
    if not db_product:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Ürün bulunamadı: #{product_id}",
        )

    variant_count = len(db_product.variants)
    product_name = db_product.name
    db.delete(db_product)
    db.commit()
    logger.info(
        f"Ürün silindi: {product_name} (#{product_id}), "
        f"{variant_count} varyasyon da silindi."
    )
    return None


# ══════════════════════════════════════════════
# VARYASYON İŞLEMLERİ
# ══════════════════════════════════════════════


@app.post(
    "/products/{product_id}/variants",
    response_model=ProductVariantResponse,
    status_code=status.HTTP_201_CREATED,
    tags=["Varyasyonlar"],
    summary="Ürüne yeni varyasyon ekle",
)
def create_variant(
    product_id: int,
    variant: ProductVariantCreate,
    db: Session = Depends(get_db),
):
    """
    Belirli bir ürüne yeni renk varyasyonu ekler.

    - **barcode**: Varyasyona özel barkod (opsiyonel, benzersiz)
    - **color_code**: Renk adı (ör: 55 Beyaz)
    - **stock_quantity**: Başlangıç stok miktarı
    - **min_stock_level**: Minimum stok seviyesi (uyarı eşiği)
    - **purchase_price**: Alış fiyatı
    - **sale_price**: Satış fiyatı
    """
    # Ürünün var olup olmadığını kontrol et
    product = db.query(Product).filter(Product.id == product_id).first()
    if not product:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Ürün bulunamadı: #{product_id}",
        )

    # Barkod benzersizlik kontrolü (varsa)
    if variant.barcode:
        barcode_exists = (
            db.query(ProductVariant)
            .filter(ProductVariant.barcode == variant.barcode)
            .first()
        )
        if barcode_exists:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Bu barkoda sahip bir varyasyon zaten mevcut: {variant.barcode}",
            )

    # Aynı renk kombinasyonu kontrolü
    existing = (
        db.query(ProductVariant)
        .filter(
            ProductVariant.product_id == product_id,
            ProductVariant.color_code == variant.color_code,
        )
        .first()
    )
    if existing:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Bu renk zaten mevcut: {variant.color_code}",
        )

    db_variant = ProductVariant(product_id=product_id, **variant.model_dump())
    db.add(db_variant)
    db.commit()
    db.refresh(db_variant)

    logger.info(
        f"Yeni varyasyon oluşturuldu: Ürün #{product_id} → "
        f"barkod={variant.barcode}, {variant.color_code} "
        f"(stok: {variant.stock_quantity})"
    )
    return db_variant


@app.put(
    "/variants/{variant_id}",
    response_model=ProductVariantResponse,
    tags=["Varyasyonlar"],
    summary="Varyasyon bilgilerini güncelle",
)
def update_variant(
    variant_id: int,
    variant_update: ProductVariantUpdate,
    db: Session = Depends(get_db),
):
    """
    Varyasyon bilgilerini günceller.
    Sadece gönderilen alanlar güncellenir.
    """
    db_variant = (
        db.query(ProductVariant).filter(ProductVariant.id == variant_id).first()
    )
    if not db_variant:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Varyasyon bulunamadı: #{variant_id}",
        )

    update_data = variant_update.model_dump(exclude_unset=True)
    if not update_data:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Güncellenecek alan belirtilmedi.",
        )

    # Barkod benzersizlik kontrolü (güncelleniyorsa)
    if "barcode" in update_data and update_data["barcode"]:
        existing = (
            db.query(ProductVariant)
            .filter(
                ProductVariant.barcode == update_data["barcode"],
                ProductVariant.id != variant_id,
            )
            .first()
        )
        if existing:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Bu barkoda sahip bir varyasyon zaten mevcut: {update_data['barcode']}",
            )

    for field, value in update_data.items():
        setattr(db_variant, field, value)

    if "barcode" in update_data:
        # Barkod = sitedeki SKU; değiştiyse site eşlemesi yeniden yapılmalı
        db_variant.wc_product_id = None
        db_variant.wc_variation_id = None
    if "stock_quantity" in update_data or "barcode" in update_data:
        db_variant.mark_stock_changed()

    db.commit()
    db.refresh(db_variant)
    logger.info(f"Varyasyon güncellendi: #{variant_id} → {update_data}")
    return db_variant


@app.delete(
    "/variants/{variant_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    tags=["Varyasyonlar"],
    summary="Varyasyonu sil",
)
def delete_variant(variant_id: int, db: Session = Depends(get_db)):
    """Sadece seçili varyasyonu siler."""
    db_variant = (
        db.query(ProductVariant).filter(ProductVariant.id == variant_id).first()
    )
    if not db_variant:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Varyasyon bulunamadı: #{variant_id}",
        )

    color_code = db_variant.color_code
    product_id = db_variant.product_id
    db.delete(db_variant)
    db.commit()
    logger.info(
        f"Varyasyon silindi: #{variant_id} ({color_code}), "
        f"ürün #{product_id}"
    )
    return None


# ══════════════════════════════════════════════
# SATIŞ İŞLEMLERİ
# ══════════════════════════════════════════════


@app.post(
    "/sales",
    response_model=SaleResponse,
    status_code=status.HTTP_201_CREATED,
    tags=["Satışlar"],
    summary="Hızlı satış işlemi",
)
def create_sale(sale: SaleCreate, db: Session = Depends(get_db)):
    """
    Hızlı satış işlemi gerçekleştirir.

    Bu endpoint milisaniyeler içinde tamamlanır:
    1. Barkod ile varyasyonu bulur
    2. Varyasyonun stok miktarını düşürür
    3. Satış geçmişine kayıt ekler (is_synced=False)
    4. Herhangi bir dış API çağrısı yapmaz

    - **barcode**: Satılacak varyasyonun barkodu
    - **quantity**: Satış miktarı
    - **payment_method**: Ödeme yöntemi (cash, card, vb.)
    - **unit_price**: Opsiyonel birim fiyat (toptan satışlarda elle girilir)
    - **sale_type**: Satış tipi (Perakende / Toptan)
    - **customer_name**: Müşteri / firma adı (toptan satışlar için)
    """
    # Barkod ile varyasyonu getir
    variant = (
        db.query(ProductVariant)
        .filter(ProductVariant.barcode == sale.barcode)
        .with_for_update()  # Eşzamanlı erişimlerde tutarlılık sağlar
        .first()
    )
    if not variant:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Bu barkoda sahip varyasyon bulunamadı: {sale.barcode}",
        )

    # Stok kontrolü
    if variant.stock_quantity < sale.quantity:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"Yetersiz stok. Mevcut: {variant.stock_quantity}, "
                f"İstenen: {sale.quantity}"
            ),
        )

    # Birim fiyat: frontend'den geldiyse onu kullan, yoksa varyasyonun satış fiyatı
    effective_unit_price = sale.unit_price if sale.unit_price is not None else variant.sale_price

    # Toplam fiyat hesapla
    total_price = effective_unit_price * sale.quantity

    # Stok düşür (atomik) ve varyasyonu siteye gönderilecek olarak işaretle
    variant.change_stock(-sale.quantity)

    # Satış kaydı oluştur
    db_sale = SalesHistory(
        variant_id=variant.id,
        quantity=sale.quantity,
        total_price=total_price,
        payment_method=sale.payment_method,
        sale_type=sale.sale_type,
        customer_name=sale.customer_name,
        is_synced=False,
    )
    db.add(db_sale)
    db.commit()
    db.refresh(db_sale)

    logger.info(
        f"Satış tamamlandı: Barkod={sale.barcode}, Varyant #{variant.id}, "
        f"Tip: {sale.sale_type}, Miktar: {sale.quantity}, "
        f"Birim Fiyat: {effective_unit_price:.2f} TL, Toplam: {total_price:.2f} TL "
        f"(Kalan stok: {variant.stock_quantity})"
    )
    return db_sale


# ══════════════════════════════════════════════
# SENKRONİZASYON DURUMU
# ══════════════════════════════════════════════


@app.get(
    "/sync/status",
    response_model=SyncStatusResponse,
    tags=["Senkronizasyon"],
    summary="Senkronizasyon durumunu getir",
)
def get_sync_status(db: Session = Depends(get_db)):
    """Bekleyen ve tamamlanmış senkronizasyon sayılarını döndürür."""
    pending = db.query(SalesHistory).filter(SalesHistory.is_synced == False).count()  # noqa: E712
    synced = db.query(SalesHistory).filter(SalesHistory.is_synced == True).count()  # noqa: E712

    last_synced_record = (
        db.query(SalesHistory)
        .filter(SalesHistory.is_synced == True)  # noqa: E712
        .order_by(SalesHistory.sale_date.desc())
        .first()
    )

    pending_variants = (
        db.query(ProductVariant)
        .filter(
            ProductVariant.stock_version != ProductVariant.synced_version,
            ProductVariant.barcode.isnot(None),
            func.coalesce(ProductVariant.wc_product_id, -1) != 0,
        )
        .count()
    )
    not_on_site = db.query(ProductVariant).filter(ProductVariant.wc_product_id == 0).count()
    state = {row.key: row.value for row in db.query(SyncState).all()}

    return SyncStatusResponse(
        pending_count=pending,
        synced_count=synced,
        last_sync=last_synced_record.sale_date if last_synced_record else None,
        woocommerce_enabled=settings.woocommerce_enabled,
        pending_variants=pending_variants,
        not_on_site=not_on_site,
        online_orders=db.query(WcOrder).filter(WcOrder.applied == True).count(),  # noqa: E712
        last_run=state.get("last_run") or None,
        last_error=state.get("last_error") or None,
    )


@app.post(
    "/sync/trigger",
    tags=["Senkronizasyon"],
    summary="Manuel senkronizasyon tetikle",
)
def trigger_sync():
    """Zamanlayıcıyı beklemeden manuel olarak senkronizasyonu tetikler."""
    if not settings.woocommerce_enabled:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="WooCommerce ayarlı değil (.env → WC_URL, WC_CONSUMER_KEY, WC_CONSUMER_SECRET).",
        )
    report = sync_job()
    if report is None:
        raise HTTPException(status_code=500, detail="Senkron çalıştırılamadı, konsol loglarına bakın.")
    return {
        "orders_applied": report.orders_applied,
        "orders_reverted": report.orders_reverted,
        "pushed": report.pushed,
        "push_failed": report.push_failed,
        "not_on_site": report.not_on_site,
        "unknown_skus": report.unknown_skus,
        "oversold": report.oversold,
        "requests": report.requests,
        "errors": report.errors,
    }


# ══════════════════════════════════════════════
# RAPORLAR VE ANALİZ
# ══════════════════════════════════════════════


@app.get(
    "/reports/summary",
    response_model=ReportSummaryResponse,
    tags=["Raporlar"],
    summary="Özet KPI verileri",
)
def report_summary(
    start_date: date = Query(..., description="Başlangıç tarihi (YYYY-MM-DD)"),
    end_date: date = Query(..., description="Bitiş tarihi (YYYY-MM-DD)"),
    db: Session = Depends(get_db),
):
    """
    Belirtilen tarih aralığındaki toplam ciro, toplam kâr ve sipariş adedi.
    """
    rows = (
        db.query(
            func.coalesce(func.sum(SalesHistory.total_price), 0).label("revenue"),
            func.coalesce(
                func.sum(
                    SalesHistory.total_price
                    - (ProductVariant.purchase_price * SalesHistory.quantity)
                ),
                0,
            ).label("profit"),
            func.count(SalesHistory.id).label("cnt"),
        )
        .join(ProductVariant, SalesHistory.variant_id == ProductVariant.id)
        .filter(
            func.date(local_time(SalesHistory.sale_date)) >= start_date,
            func.date(local_time(SalesHistory.sale_date)) <= end_date,
        )
        .first()
    )

    return ReportSummaryResponse(
        total_revenue=float(rows.revenue),
        total_profit=float(rows.profit),
        order_count=int(rows.cnt),
    )


@app.get(
    "/reports/inventory-valuation",
    response_model=InventoryValuationResponse,
    tags=["Raporlar"],
    summary="Stok değerlemesi ve potansiyel kâr",
)
def report_inventory_valuation(db: Session = Depends(get_db)):
    """
    Mevcut stoktaki tüm ürünlerin değerlemesini hesaplar.
    Tarih filtresinden bağımsızdır, daima güncel stok durumunu yansıtır.

    - **total_cost**: Raftaki tüm malın toplam maliyeti (alış fiyatı × stok)
    - **expected_revenue**: Tüm mallar satılırsa elde edilecek toplam ciro
    - **expected_profit**: Beklenen toplam kâr (ciro − maliyet)
    """
    rows = db.query(
        func.coalesce(
            func.sum(ProductVariant.stock_quantity * ProductVariant.purchase_price), 0
        ).label("total_cost"),
        func.coalesce(
            func.sum(ProductVariant.stock_quantity * ProductVariant.sale_price), 0
        ).label("expected_revenue"),
    ).first()

    total_cost = float(rows.total_cost)
    expected_revenue = float(rows.expected_revenue)

    return InventoryValuationResponse(
        total_cost=total_cost,
        expected_revenue=expected_revenue,
        expected_profit=expected_revenue - total_cost,
    )


@app.get(
    "/reports/revenue-trend",
    response_model=list[RevenueTrendItem],
    tags=["Raporlar"],
    summary="Gün bazında ciro trendi",
)
def report_revenue_trend(
    start_date: date = Query(..., description="Başlangıç tarihi"),
    end_date: date = Query(..., description="Bitiş tarihi"),
    db: Session = Depends(get_db),
):
    """
    Belirtilen tarih aralığının gün bazında ciro toplamları.
    Çizgi grafik (line chart) için kullanılır.
    """
    rows = (
        db.query(
            func.strftime("%Y-%m-%d", local_time(SalesHistory.sale_date)).label("day"),
            func.sum(SalesHistory.total_price).label("revenue"),
        )
        .filter(
            func.date(local_time(SalesHistory.sale_date)) >= start_date,
            func.date(local_time(SalesHistory.sale_date)) <= end_date,
        )
        .group_by(func.strftime("%Y-%m-%d", local_time(SalesHistory.sale_date)))
        .order_by(func.strftime("%Y-%m-%d", local_time(SalesHistory.sale_date)))
        .all()
    )

    return [RevenueTrendItem(date=r.day, revenue=float(r.revenue)) for r in rows]


@app.get(
    "/reports/payment-types",
    response_model=list[PaymentTypeItem],
    tags=["Raporlar"],
    summary="Ödeme tipine göre ciro dağılımı",
)
def report_payment_types(
    start_date: date = Query(..., description="Başlangıç tarihi"),
    end_date: date = Query(..., description="Bitiş tarihi"),
    db: Session = Depends(get_db),
):
    """
    Belirtilen tarih aralığındaki Nakit, Kredi Kartı ve Online (site) ciro dağılımı.
    Mock/test 'cash' ve 'card' değerleri Nakit / Kredi Kartı altında birleştirilir.
    """
    norm_payment = case(
        (func.lower(SalesHistory.payment_method).in_(["cash", "nakit"]), "Nakit"),
        (func.lower(SalesHistory.payment_method).in_(["card", "kredi kartı", "kredi karti", "kredi_karti"]), "Kredi Kartı"),
        (func.lower(SalesHistory.payment_method) == "online", "Online"),
        else_=None,
    )

    rows = (
        db.query(
            norm_payment.label("payment_method"),
            func.sum(SalesHistory.total_price).label("revenue"),
        )
        .filter(
            func.date(local_time(SalesHistory.sale_date)) >= start_date,
            func.date(local_time(SalesHistory.sale_date)) <= end_date,
            norm_payment.isnot(None),
        )
        .group_by(norm_payment)
        .all()
    )

    return [
        PaymentTypeItem(payment_method=r.payment_method, revenue=float(r.revenue))
        for r in rows
    ]


@app.get(
    "/reports/hourly-density",
    response_model=list[HourlyDensityItem],
    tags=["Raporlar"],
    summary="Saatlik işlem yoğunluğu",
)
def report_hourly_density(
    start_date: date = Query(..., description="Başlangıç tarihi"),
    end_date: date = Query(..., description="Bitiş tarihi"),
    db: Session = Depends(get_db),
):
    """
    Haftanın günleri ve saatleri bazında toplam işlem yoğunluğu.
    Heatmap görselleştirmesi için kullanılır.
    day_of_week: 0=Pazartesi … 6=Pazar (strftime %w: 0=Pazar → dönüştürülür)
    """
    rows = (
        db.query(
            func.strftime("%w", local_time(SalesHistory.sale_date)).label("dow"),
            func.strftime("%H", local_time(SalesHistory.sale_date)).label("hr"),
            func.count(SalesHistory.id).label("cnt"),
        )
        .filter(
            func.date(local_time(SalesHistory.sale_date)) >= start_date,
            func.date(local_time(SalesHistory.sale_date)) <= end_date,
        )
        .group_by(
            func.strftime("%w", local_time(SalesHistory.sale_date)),
            func.strftime("%H", local_time(SalesHistory.sale_date)),
        )
        .all()
    )

    result = []
    for r in rows:
        # SQLite %w: 0=Sunday. Convert to 0=Monday.
        sqlite_dow = int(r.dow)
        day_of_week = (sqlite_dow - 1) % 7  # Mon=0 … Sun=6
        result.append(
            HourlyDensityItem(
                day_of_week=day_of_week,
                hour=int(r.hr),
                count=int(r.cnt),
            )
        )
    return result


@app.get(
    "/reports/critical-stock",
    response_model=list[CriticalStockItem],
    tags=["Raporlar"],
    summary="Kritik stok uyarıları",
)
def report_critical_stock(db: Session = Depends(get_db)):
    """
    stock_quantity <= min_stock_level olan varyasyonları döndürür.
    Tarih filtresinden bağımsız, anlık stok durumu.
    """
    rows = (
        db.query(
            ProductVariant.id.label("variant_id"),
            Product.name.label("product_name"),
            Product.brand,
            ProductVariant.color_code,
            ProductVariant.barcode,
            ProductVariant.stock_quantity,
            ProductVariant.min_stock_level,
        )
        .join(Product, ProductVariant.product_id == Product.id)
        .filter(ProductVariant.stock_quantity <= ProductVariant.min_stock_level)
        .order_by(ProductVariant.stock_quantity.asc())
        .all()
    )

    return [
        CriticalStockItem(
            variant_id=r.variant_id,
            product_name=r.product_name,
            brand=r.brand,
            color_code=r.color_code,
            barcode=r.barcode,
            stock_quantity=r.stock_quantity,
            min_stock_level=r.min_stock_level,
        )
        for r in rows
    ]


@app.get(
    "/reports/top-sellers",
    response_model=list[TopSellerItem],
    tags=["Raporlar"],
    summary="En çok satılan 5 ürün",
)
def report_top_sellers(
    start_date: date = Query(..., description="Başlangıç tarihi"),
    end_date: date = Query(..., description="Bitiş tarihi"),
    db: Session = Depends(get_db),
):
    """
    Belirtilen tarih aralığında en çok satılan 5 ürün (adet bazında).
    """
    rows = (
        db.query(
            Product.name.label("product_name"),
            Product.brand,
            func.sum(SalesHistory.quantity).label("total_qty"),
        )
        .join(ProductVariant, SalesHistory.variant_id == ProductVariant.id)
        .join(Product, ProductVariant.product_id == Product.id)
        .filter(
            func.date(local_time(SalesHistory.sale_date)) >= start_date,
            func.date(local_time(SalesHistory.sale_date)) <= end_date,
        )
        .group_by(Product.id)
        .order_by(func.sum(SalesHistory.quantity).desc())
        .limit(5)
        .all()
    )

    return [
        TopSellerItem(
            product_name=r.product_name,
            brand=r.brand,
            total_quantity=int(r.total_qty),
        )
        for r in rows
    ]


@app.get(
    "/reports/sales-details",
    response_model=list[SaleDetailItem],
    tags=["Raporlar"],
    summary="Detaylı satış geçmişi",
)
def report_sales_details(
    start_date: date = Query(..., description="Başlangıç tarihi"),
    end_date: date = Query(..., description="Bitiş tarihi"),
    db: Session = Depends(get_db),
):
    """
    Seçili tarih aralığındaki tüm satış işlemlerini detaylı olarak döndürür.
    Tarihe göre azalan (en yeni işlem en üstte) sıralanır.
    """
    norm_payment = case(
        (func.lower(SalesHistory.payment_method).in_(["cash", "nakit"]), "Nakit"),
        (func.lower(SalesHistory.payment_method).in_(["card", "kredi kartı", "kredi karti", "kredi_karti"]), "Kredi Kartı"),
        else_=SalesHistory.payment_method,
    )

    rows = (
        db.query(
            SalesHistory.sale_date,
            Product.name.label("product_name"),
            ProductVariant.color_code,
            SalesHistory.quantity,
            SalesHistory.total_price,
            norm_payment.label("payment_method"),
            SalesHistory.sale_type,
            SalesHistory.customer_name,
        )
        .join(ProductVariant, SalesHistory.variant_id == ProductVariant.id)
        .join(Product, ProductVariant.product_id == Product.id)
        .filter(
            func.date(local_time(SalesHistory.sale_date)) >= start_date,
            func.date(local_time(SalesHistory.sale_date)) <= end_date,
        )
        .order_by(SalesHistory.sale_date.desc())
        .all()
    )

    return [
        SaleDetailItem(
            sale_date=r.sale_date,
            product_name=r.product_name,
            color_code=r.color_code,
            quantity=r.quantity,
            total_price=float(r.total_price),
            payment_method=r.payment_method,
            sale_type=r.sale_type or "Perakende",
            customer_name=r.customer_name,
        )
        for r in rows
    ]


# ══════════════════════════════════════════════
# SAĞLIK KONTROLÜ
# ══════════════════════════════════════════════


@app.get(
    "/health",
    tags=["Sistem"],
    summary="Sağlık kontrolü",
)
def health_check():
    """API'nin çalışıp çalışmadığını kontrol eder."""
    return {"status": "healthy", "version": "1.0.0"}


# ══════════════════════════════════════════════
# FRONTEND (POS ARAYÜZÜ)
# ══════════════════════════════════════════════


@app.get(
    "/",
    include_in_schema=False,
    tags=["Frontend"],
)
def serve_frontend():
    """POS arayüzünü (index.html) sunar."""
    return FileResponse(BASE_DIR / "index.html")


# NOT: Eski sürümdeki `app.mount("/static", StaticFiles(directory="."))` satırı
# proje klasörünün tamamını (veritabanı ve kaynak kod dahil) dışarı açıyordu.
# İleride CSS/JS/görsel gerekirse yalnızca ayrı bir `static/` klasörü açılmalı:
#     app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")
