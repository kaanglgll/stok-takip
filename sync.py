"""
İki yönlü WooCommerce stok senkronizasyonu.

Dükkândaki sistem (bu uygulama) stoğun TEK doğru kaynağıdır.

Her senkron turu iki adımdan oluşur:

1) PULL — siteden gelen siparişleri içeri al
   - Son turdan beri oluşan/değişen siparişler çekilir.
   - processing / completed / on-hold → satır kalemlerindeki SKU'lar (= barkod)
     dükkân stoğundan düşülür, satış geçmişine "Online" olarak yazılır.
   - Daha önce düşülmüş bir sipariş cancelled / refunded / failed olursa
     stok geri eklenir, online satış kaydı silinir.
   - Her sipariş wc_orders tablosunda tutulur; aynı sipariş iki kez düşülmez.
   - İlk çalıştırmada eski siparişler içe ALINMAZ (stok iki kez düşmesin diye).

2) PUSH — dükkân stoğunu siteye yaz
   - Stoğu değişmiş ("kirli") varyasyonların GÜNCEL MİKTARI siteye gönderilir.
     Fark (delta) değil mutlak değer gönderildiği için tekrar denemek güvenlidir.
   - Basit ürünler ve her değişken ürünün varyasyonları toplu (batch) istekle
     güncellenir: 100 varyasyon = 1 istek.
   - Sürüm sayacı: gönderim sırasında yeni bir satış olursa varyasyon kirli
     kalır ve bir sonraki turda tekrar gönderilir. Hiçbir satış kaybolmaz.
   - Başarısız gönderimler kirli kalır, bir sonraki turda tekrar denenir.

Sunucu yükü: bir tur, değişiklik yoksa sadece 1 istek (sipariş kontrolü) yapar.
"""

from __future__ import annotations

import logging
import threading
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from models import ProductVariant, SalesHistory, SyncState, WcOrder
from woocommerce import WooCommerceClient, WooCommerceError

logger = logging.getLogger("stock_tracker.sync")

APPLY_STATUSES = {"processing", "completed", "on-hold"}
REVERT_STATUSES = {"cancelled", "refunded", "failed"}
ORDER_OVERLAP = timedelta(minutes=5)  # saat farkı / aynı saniyede değişen siparişler için pay
INDEX_MAX_AGE = timedelta(minutes=30)  # sitede bulunamayan barkodlar bu aralıkla yeniden aranır

_lock = threading.Lock()


@dataclass
class SyncReport:
    started_at: str = ""
    orders_applied: int = 0
    orders_reverted: int = 0
    pushed: int = 0
    push_failed: int = 0
    not_on_site: list[str] = field(default_factory=list)
    unknown_skus: list[str] = field(default_factory=list)
    oversold: list[str] = field(default_factory=list)
    requests: int = 0
    errors: list[str] = field(default_factory=list)


# ── yardımcılar ───────────────────────────────────────────────


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _parse_wc_date(value: str | None) -> datetime | None:
    """WooCommerce *_gmt alanları: '2026-12-07T10:15:00' (UTC, saat dilimi eki yok)."""
    if not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "")).replace(tzinfo=None)


def _get_state(db: Session, key: str) -> str | None:
    row = db.get(SyncState, key)
    return row.value if row else None


def _set_state(db: Session, key: str, value: str) -> None:
    row = db.get(SyncState, key)
    if row:
        row.value = value
    else:
        db.add(SyncState(key=key, value=value))


# ── PULL: siparişler ──────────────────────────────────────────


def _apply_order(db: Session, order: dict, report: SyncReport) -> None:
    oid = order["id"]
    billing = order.get("billing") or {}
    customer = " ".join(x for x in (billing.get("first_name"), billing.get("last_name")) if x) or None
    sale_date = _parse_wc_date(order.get("date_created_gmt")) or _utcnow()

    for li in order.get("line_items", []):
        sku = (li.get("sku") or "").strip()
        qty = int(li.get("quantity") or 0)
        if not sku or qty <= 0:
            continue
        variant = db.query(ProductVariant).filter(ProductVariant.barcode == sku).first()
        if variant is None:
            report.unknown_skus.append(sku)
            logger.warning(f"Sipariş #{oid}: '{sku}' barkodlu ürün dükkân sisteminde yok, atlandı.")
            continue
        if variant.stock_quantity < qty:
            report.oversold.append(f"#{oid} {sku}")
            logger.warning(
                f"FAZLA SATIŞ: Sipariş #{oid}, barkod {sku}: stok {variant.stock_quantity}, "
                f"sipariş {qty}. Stok eksiye düşüyor; tedarik ya da müşteriye bilgi gerekli."
            )
        # Eksiye düşmesine bilerek izin veriliyor: fazla satış görünür olsun,
        # iptal edilirse geri ekleme simetrik olsun.
        variant.change_stock(-qty)
        total = float(li.get("total") or 0) + float(li.get("total_tax") or 0)
        db.add(
            SalesHistory(
                variant_id=variant.id,
                quantity=qty,
                total_price=round(total, 2),
                payment_method="Online",
                sale_type="Online",
                customer_name=customer,
                sale_date=sale_date,
                is_synced=True,  # zaten siteden geldi
                wc_order_id=oid,
            )
        )
    report.orders_applied += 1
    logger.info(f"Online sipariş #{oid} stoktan düşüldü.")


def _revert_order(db: Session, oid: int, report: SyncReport) -> None:
    sales = db.query(SalesHistory).filter(SalesHistory.wc_order_id == oid).all()
    for s in sales:
        variant = db.get(ProductVariant, s.variant_id)
        if variant is not None:
            variant.change_stock(s.quantity)
        db.delete(s)
    report.orders_reverted += 1
    logger.info(f"Online sipariş #{oid} iptal/iade edildi, stok geri eklendi.")


def pull_orders(db: Session, wc: WooCommerceClient, report: SyncReport) -> None:
    cursor_raw = _get_state(db, "orders_cursor")
    if cursor_raw is None:
        _set_state(db, "orders_cursor", _utcnow().isoformat())
        db.commit()
        logger.info("İlk senkron: bu andan önceki site siparişleri içe alınmadı.")
        return

    cursor = datetime.fromisoformat(cursor_raw)
    since = (cursor - ORDER_OVERLAP).strftime("%Y-%m-%dT%H:%M:%S")
    newest = cursor

    for order in wc.orders_modified_after(since):
        oid, status = order["id"], order.get("status", "")
        rec = db.get(WcOrder, oid)
        already_applied = bool(rec and rec.applied)

        if status in APPLY_STATUSES and not already_applied:
            _apply_order(db, order, report)
            applied = True
        elif status in REVERT_STATUSES and already_applied:
            _revert_order(db, oid, report)
            applied = False
        else:
            applied = already_applied

        if rec is None:
            db.add(WcOrder(id=oid, status=status, applied=applied))
        else:
            rec.status, rec.applied, rec.updated_at = status, applied, _utcnow()

        modified = _parse_wc_date(order.get("date_modified_gmt"))
        if modified and modified > newest:
            newest = modified
        db.commit()  # sipariş başına commit: yarıda kesilirse işlenenler kalıcı

    _set_state(db, "orders_cursor", newest.isoformat())
    db.commit()


# ── PUSH: stok ────────────────────────────────────────────────


def _refresh_mapping(db: Session, wc: WooCommerceClient, dirty: list[ProductVariant]) -> None:
    unknown = [v for v in dirty if v.wc_product_id is None]
    missing = [v for v in dirty if v.wc_product_id == 0]
    built_raw = _get_state(db, "sku_index_built_at")
    stale = built_raw is None or _utcnow() - datetime.fromisoformat(built_raw) > INDEX_MAX_AGE
    if not unknown and not (missing and stale):
        return

    logger.info("Sitedeki ürün listesi taranıyor (barkod ↔ ürün eşlemesi)...")
    index = wc.build_sku_index()
    _set_state(db, "sku_index_built_at", _utcnow().isoformat())
    for v in unknown + missing:
        pid, vid = index.get(v.barcode, (0, None))
        v.wc_product_id, v.wc_variation_id = pid, vid
    db.commit()


def push_stock(db: Session, wc: WooCommerceClient, report: SyncReport) -> None:
    dirty = (
        db.query(ProductVariant)
        .filter(
            ProductVariant.stock_version != ProductVariant.synced_version,
            ProductVariant.barcode.isnot(None),
        )
        .all()
    )
    if not dirty:
        return

    _refresh_mapping(db, wc, dirty)
    push_started = _utcnow()

    # Gruplama: basit ürünler tek batch, her değişken ürünün varyasyonları kendi batch'i
    groups: dict[int | None, list[ProductVariant]] = defaultdict(list)
    for v in dirty:
        if not v.wc_product_id:
            report.not_on_site.append(v.barcode)
            continue
        groups[v.wc_product_id if v.wc_variation_id else None].append(v)

    for parent_id, variants in groups.items():
        # Gönderilen sürümü şimdi sabitle (gönderim sırasında gelen satışlar kirli kalsın)
        snapshot = {v.id: v.stock_version for v in variants}
        key = (lambda v: v.wc_variation_id) if parent_id else (lambda v: v.wc_product_id)
        updates = [(key(v), max(0, v.stock_quantity)) for v in variants]
        try:
            results = wc.batch_update_stock(parent_id, updates)
        except WooCommerceError as e:
            report.push_failed += len(variants)
            report.errors.append(str(e))
            logger.error(f"Stok gönderilemedi (tekrar denenecek): {e}")
            continue

        for v in variants:
            err = results.get(key(v))
            if err:
                report.push_failed += 1
                logger.error(f"Barkod {v.barcode} siteye yazılamadı: {err}")
                if "invalid" in err.lower() or "geçersiz" in err.lower():
                    v.wc_product_id, v.wc_variation_id = None, None  # ürün silinmiş olabilir; yeniden eşle
                continue
            v.synced_version = snapshot[v.id]
            report.pushed += 1
            db.query(SalesHistory).filter(
                SalesHistory.variant_id == v.id,
                SalesHistory.is_synced == False,  # noqa: E712
                SalesHistory.sale_date <= push_started,
            ).update({SalesHistory.is_synced: True}, synchronize_session=False)
        db.commit()

    if report.pushed:
        logger.info(f"☁ {report.pushed} varyasyonun stoğu siteye yazıldı.")


# ── giriş noktası ─────────────────────────────────────────────


def run_sync(db: Session, wc: WooCommerceClient) -> SyncReport:
    """Tek bir senkron turu: önce siparişleri al, sonra stoğu gönder."""
    with _lock:
        report = SyncReport(started_at=datetime.now(timezone.utc).isoformat())
        start_requests = wc.request_count
        for step in (pull_orders, push_stock):
            try:
                step(db, wc, report)
            except WooCommerceError as e:
                db.rollback()
                report.errors.append(str(e))
                logger.error(f"Senkron adımı başarısız ({step.__name__}): {e}")
        report.requests = wc.request_count - start_requests

        _set_state(db, "last_run", report.started_at)
        _set_state(db, "last_error", report.errors[-1][:200] if report.errors else "")
        db.commit()
        return report
