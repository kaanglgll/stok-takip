"""
Pydantic şemaları.
API istek/yanıt validasyonu ve serileştirme için kullanılır.
"""

from datetime import datetime, timezone
from typing import Annotated, Optional

from pydantic import AfterValidator, BaseModel, Field


def _as_utc(value: datetime) -> datetime:
    """Veritabanındaki saatler UTC ama saat dilimi bilgisi olmadan saklanıyor.
    Yanıtta '+00:00' ekiyle gönderilir; böylece tarayıcı doğru yerel saati gösterir."""
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


UtcDatetime = Annotated[datetime, AfterValidator(_as_utc)]


# ──────────────────────────────────────────────
# Product Schemas
# ──────────────────────────────────────────────


class ProductCreate(BaseModel):
    """Yeni ürün oluşturma isteği."""

    brand: str = Field(..., min_length=1, max_length=100, examples=["Alize"])
    name: str = Field(..., min_length=1, max_length=200, examples=["Angora Gold"])
    category: str = Field(..., min_length=1, max_length=100, examples=["El Örgü İpi"])


class ProductVariantCreate(BaseModel):
    """Ürüne yeni varyasyon ekleme isteği."""

    barcode: Optional[str] = Field(None, min_length=1, max_length=50, examples=["8690000000001"])
    color_code: str = Field(..., min_length=1, max_length=50, examples=["55 Beyaz"])
    stock_quantity: int = Field(default=0, ge=0, examples=[100])
    min_stock_level: int = Field(default=0, ge=0, examples=[10])
    purchase_price: float = Field(..., gt=0, examples=[49.90])
    sale_price: float = Field(..., gt=0, examples=[99.90])


class ProductUpdate(BaseModel):
    """Ürün güncelleme isteği. Tüm alanlar opsiyoneldir."""

    brand: Optional[str] = Field(None, min_length=1, max_length=100)
    name: Optional[str] = Field(None, min_length=1, max_length=200)
    category: Optional[str] = Field(None, min_length=1, max_length=100)


class ProductVariantUpdate(BaseModel):
    """Varyasyon güncelleme isteği. Tüm alanlar opsiyoneldir."""

    barcode: Optional[str] = Field(None, min_length=1, max_length=50)
    color_code: Optional[str] = Field(None, min_length=1, max_length=50)
    stock_quantity: Optional[int] = Field(None, ge=0)
    min_stock_level: Optional[int] = Field(None, ge=0)
    purchase_price: Optional[float] = Field(None, gt=0)
    sale_price: Optional[float] = Field(None, gt=0)


class ProductVariantResponse(BaseModel):
    """Varyasyon yanıt şeması."""

    id: int
    product_id: int
    barcode: Optional[str] = None
    color_code: str
    stock_quantity: int
    min_stock_level: int
    purchase_price: float
    sale_price: float

    model_config = {"from_attributes": True}


class ProductResponse(BaseModel):
    """Ürün yanıt şeması (varyasyonlarıyla birlikte)."""

    id: int
    brand: str
    name: str
    category: str
    variants: list[ProductVariantResponse] = []

    model_config = {"from_attributes": True}


# ──────────────────────────────────────────────
# Sales Schemas
# ──────────────────────────────────────────────


class SaleCreate(BaseModel):
    """Hızlı satış isteği. Barkod üzerinden varyasyon bulunur."""

    barcode: str = Field(..., min_length=1, max_length=50, examples=["8690000000001"])
    quantity: int = Field(..., gt=0, examples=[2])
    payment_method: str = Field(
        ..., min_length=1, max_length=30, examples=["cash"]
    )
    unit_price: Optional[float] = Field(None, gt=0, description="Opsiyonel birim fiyat (toptan satışlarda elle girilir)")
    sale_type: str = Field(default="Perakende", max_length=30, examples=["Perakende", "Toptan"])
    customer_name: Optional[str] = Field(None, max_length=200, examples=["ABC Tekstil Ltd."])


class SaleResponse(BaseModel):
    """Satış yanıt şeması."""

    id: int
    variant_id: int
    quantity: int
    total_price: float
    payment_method: str
    sale_type: str
    customer_name: Optional[str] = None
    sale_date: UtcDatetime
    is_synced: bool

    model_config = {"from_attributes": True}


# ──────────────────────────────────────────────
# Sync Status Schema
# ──────────────────────────────────────────────


class SyncStatusResponse(BaseModel):
    """Senkronizasyon durumu yanıtı."""

    pending_count: int  # siteye yansımamış satış kaydı
    synced_count: int
    last_sync: Optional[UtcDatetime] = None
    woocommerce_enabled: bool = False
    pending_variants: int = 0  # stoğu siteye gönderilmeyi bekleyen varyasyon
    not_on_site: int = 0  # barkodu sitede bulunamayan varyasyon
    online_orders: int = 0  # içeri alınmış site siparişi
    last_run: Optional[UtcDatetime] = None
    last_error: Optional[str] = None


# ──────────────────────────────────────────────
# Report / Analytics Schemas
# ──────────────────────────────────────────────


class ReportSummaryResponse(BaseModel):
    """Dashboard özet KPI yanıtı: ciro, kâr, sipariş adedi."""

    total_revenue: float
    total_profit: float
    order_count: int


class InventoryValuationResponse(BaseModel):
    """Stok değerlemesi yanıtı: maliyet, beklenen ciro, beklenen kâr."""

    total_cost: float
    expected_revenue: float
    expected_profit: float


class RevenueTrendItem(BaseModel):
    """Gün bazında ciro trendi (çizgi grafik verisi)."""

    date: str
    revenue: float


class PaymentTypeItem(BaseModel):
    """Ödeme tipine göre ciro dağılımı (pasta grafik verisi)."""

    payment_method: str
    revenue: float


class HourlyDensityItem(BaseModel):
    """Haftanın günü × saat bazında işlem yoğunluğu (heatmap verisi)."""

    day_of_week: int
    hour: int
    count: int


class CriticalStockItem(BaseModel):
    """Kritik stok seviyesindeki varyasyonlar."""

    variant_id: int
    product_name: str
    brand: str
    color_code: str
    barcode: Optional[str] = None
    stock_quantity: int
    min_stock_level: int

    model_config = {"from_attributes": True}


class TopSellerItem(BaseModel):
    """En çok satılan ürünler (adet bazında)."""

    product_name: str
    brand: str
    total_quantity: int


class SaleDetailItem(BaseModel):
    """Detaylı satış geçmişi öğesi."""

    sale_date: UtcDatetime
    product_name: str
    color_code: str
    quantity: int
    total_price: float
    payment_method: str
    sale_type: str = "Perakende"
    customer_name: Optional[str] = None

