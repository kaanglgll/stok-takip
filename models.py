"""
SQLAlchemy ORM modelleri.
Ürünler, varyasyonlar ve satış geçmişi için veritabanı şemasını tanımlar.
"""

from datetime import datetime, timezone

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
)
from sqlalchemy.orm import object_session, relationship

from database import Base


class Product(Base):
    """Ana ürün tablosu."""

    __tablename__ = "products"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    brand = Column(String(100), nullable=False)
    name = Column(String(200), nullable=False)
    category = Column(String(100), nullable=False)

    # İlişki: Bir ürünün birden fazla varyasyonu olabilir
    variants = relationship(
        "ProductVariant", back_populates="product", cascade="all, delete-orphan"
    )

    def __repr__(self):
        return f"<Product(id={self.id}, name='{self.name}')>"


class ProductVariant(Base):
    """Ürün varyasyonları tablosu (renk, fiyat, stok bilgileri)."""

    __tablename__ = "product_variants"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    product_id = Column(
        Integer, ForeignKey("products.id", ondelete="CASCADE"), nullable=False
    )
    barcode = Column(String(50), unique=True, nullable=True, index=True)
    color_code = Column(String(50), nullable=False)
    stock_quantity = Column(Integer, nullable=False, default=0)
    min_stock_level = Column(Integer, nullable=False, default=0)
    purchase_price = Column(Float, nullable=False)
    sale_price = Column(Float, nullable=False)

    # ── WooCommerce senkronizasyonu ──
    # Stok her değiştiğinde stock_version artar. Senkron, siteye gönderdiği
    # sürümü synced_version'a yazar. İkisi farklıysa varyasyon "kirli"dir.
    # Sürüm sayacı sayesinde senkron sırasında gelen bir satış kaybolmaz.
    stock_version = Column(Integer, nullable=False, default=1)
    synced_version = Column(Integer, nullable=False, default=0)
    # Sitedeki karşılığı (barkod = WooCommerce SKU). 0 = sitede yok.
    wc_product_id = Column(Integer, nullable=True)
    wc_variation_id = Column(Integer, nullable=True)

    def change_stock(self, delta: int):
        """Stoğu atomik olarak değiştirir ve varyasyonu siteye gönderilecek olarak işaretler.

        UPDATE ... SET stock_quantity = stock_quantity + :delta şeklinde yazılır;
        böylece kasadaki satış ile arka plandaki senkron aynı anda aynı ürüne
        dokunsa bile biri diğerinin yazdığını ezmez.
        """
        cls = type(self)
        self.stock_quantity = cls.stock_quantity + delta
        self.stock_version = cls.stock_version + 1
        # Hemen veritabanına yaz: aynı nesnede art arda iki değişiklik birbirini ezmesin
        session = object_session(self)
        if session is not None:
            session.flush()

    def mark_stock_changed(self):
        """Stok elle (mutlak değerle) değiştirildiğinde sürümü artırır."""
        self.stock_version = type(self).stock_version + 1
        session = object_session(self)
        if session is not None:
            session.flush()

    # İlişkiler
    product = relationship("Product", back_populates="variants")
    sales = relationship(
        "SalesHistory", back_populates="variant", cascade="all, delete-orphan"
    )

    # Composite index: aynı üründe aynı renk tekrar edilemez
    __table_args__ = (
        Index("ix_variant_product_color", "product_id", "color_code", unique=True),
    )

    def __repr__(self):
        return (
            f"<ProductVariant(id={self.id}, barcode='{self.barcode}', "
            f"color='{self.color_code}', stock={self.stock_quantity})>"
        )


class SalesHistory(Base):
    """Satış geçmişi tablosu. Bulut senkronizasyon durumunu da takip eder."""

    __tablename__ = "sales_history"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    variant_id = Column(
        Integer,
        ForeignKey("product_variants.id", ondelete="CASCADE"),
        nullable=False,
    )
    quantity = Column(Integer, nullable=False)
    total_price = Column(Float, nullable=False)
    payment_method = Column(String(30), nullable=False)  # cash, card, etc.
    sale_type = Column(String(30), nullable=False, default="Perakende")  # Perakende / Toptan
    customer_name = Column(String(200), nullable=True)  # Müşteri / firma adı (toptan satışlar)
    sale_date = Column(
        DateTime, nullable=False, default=lambda: datetime.now(timezone.utc)
    )
    is_synced = Column(Boolean, nullable=False, default=False, index=True)
    # Online satışlarda WooCommerce sipariş numarası
    wc_order_id = Column(Integer, nullable=True)

    # İlişki
    variant = relationship("ProductVariant", back_populates="sales")

    # Index: senkronize edilmemiş kayıtları hızlıca bulmak için
    __table_args__ = (
        Index("ix_sales_not_synced", "is_synced", sqlite_where=(~Column("is_synced", Boolean))),
    )

    def __repr__(self):
        return (
            f"<SalesHistory(id={self.id}, variant_id={self.variant_id}, "
            f"qty={self.quantity}, synced={self.is_synced})>"
        )


class WcOrder(Base):
    """İşlenmiş WooCommerce siparişleri (aynı siparişin iki kez düşülmemesi için)."""

    __tablename__ = "wc_orders"

    id = Column(Integer, primary_key=True)  # WooCommerce sipariş numarası
    status = Column(String(30), nullable=False)
    applied = Column(Boolean, nullable=False, default=False)  # stoktan düşüldü mü
    updated_at = Column(DateTime, nullable=False, default=lambda: datetime.now(timezone.utc))


class SyncState(Base):
    """Senkron durum bilgileri (anahtar/değer)."""

    __tablename__ = "sync_state"

    key = Column(String(50), primary_key=True)
    value = Column(String(200), nullable=True)
