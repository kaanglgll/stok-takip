"""
Arka plan görev yöneticisi.
APScheduler ile WooCommerce senkronunu belirli aralıklarla çalıştırır
(varsayılan 60 saniye, SYNC_INTERVAL_SECONDS ile değiştirilebilir).
"""

import logging

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.interval import IntervalTrigger

from config import settings
from database import SessionLocal
from sync import SyncReport, run_sync
from woocommerce import WooCommerceClient

logger = logging.getLogger("stock_tracker.scheduler")

scheduler = BackgroundScheduler(
    job_defaults={
        "coalesce": True,  # Kaçırılan işleri birleştir
        "max_instances": 1,  # Aynı anda sadece 1 instance
        "misfire_grace_time": 60,
    }
)

_client: WooCommerceClient | None = None


def get_client() -> WooCommerceClient | None:
    global _client
    if not settings.woocommerce_enabled:
        return None
    if _client is None:
        _client = WooCommerceClient(
            settings.wc_url, settings.wc_consumer_key, settings.wc_consumer_secret
        )
    return _client


def sync_job() -> SyncReport | None:
    """Zamanlayıcının çağırdığı iş. WooCommerce ayarlı değilse hiçbir şey yapmaz."""
    wc = get_client()
    if wc is None:
        return None
    db = SessionLocal()
    try:
        report = run_sync(db, wc)
        if report.orders_applied or report.orders_reverted or report.pushed or report.errors:
            logger.info(
                f"Senkron: {report.orders_applied} sipariş alındı, "
                f"{report.orders_reverted} iptal, {report.pushed} stok gönderildi, "
                f"{report.requests} istek, {len(report.errors)} hata."
            )
        return report
    except Exception:
        logger.exception("Beklenmeyen senkron hatası")
        return None
    finally:
        db.close()


def start_scheduler():
    if not settings.woocommerce_enabled:
        logger.warning(
            "WooCommerce ayarlı değil (WC_URL / WC_CONSUMER_KEY / WC_CONSUMER_SECRET). "
            "Sistem çevrimdışı modda çalışıyor; satışlar kaydediliyor, site senkronu kapalı."
        )
        return
    scheduler.add_job(
        sync_job,
        trigger=IntervalTrigger(seconds=settings.sync_interval_seconds),
        id="woocommerce_sync",
        name="WooCommerce Senkronu",
        replace_existing=True,
    )
    scheduler.start()
    logger.info(
        f"⏰ WooCommerce senkronu her {settings.sync_interval_seconds} saniyede bir çalışacak "
        f"({settings.wc_url})."
    )


def stop_scheduler():
    if scheduler.running:
        scheduler.shutdown(wait=False)
        logger.info("⏰ Arka plan zamanlayıcısı durduruldu.")
