"""
Arka plan görev yöneticisi.
APScheduler kullanarak periyodik bulut senkronizasyonunu yönetir.
"""

import logging
from datetime import datetime, timezone

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.interval import IntervalTrigger
from sqlalchemy.orm import Session

from database import SessionLocal
from models import SalesHistory

logger = logging.getLogger("stock_tracker.scheduler")

# Modül düzeyinde scheduler instance'ı
scheduler = BackgroundScheduler(
    job_defaults={
        "coalesce": True,       # Kaçırılan işleri birleştir
        "max_instances": 1,     # Aynı anda sadece 1 instance çalıştır
        "misfire_grace_time": 300,  # 5 dakika tolerans
    }
)


def sync_to_cloud():
    """
    Senkronize edilmemiş satış kayıtlarını bulut veritabanına gönderir.

    Şimdilik sadece is_synced=False olan kayıtları bulup konsola yazdırır
    ve is_synced=True olarak günceller.

    İleride buraya Supabase/PostgreSQL entegrasyon kodları eklenecektir.
    """
    db: Session = SessionLocal()
    try:
        # Senkronize edilmemiş kayıtları getir
        unsynced_records = (
            db.query(SalesHistory)
            .filter(SalesHistory.is_synced == False)  # noqa: E712
            .all()
        )

        if not unsynced_records:
            logger.info("✓ Senkronize edilecek yeni kayıt bulunamadı.")
            return

        count = len(unsynced_records)
        logger.info(f"☁ {count} adet senkronize edilmemiş kayıt bulundu.")

        for record in unsynced_records:
            # ──────────────────────────────────────────────────────────
            # TODO: İleride buraya Supabase/PostgreSQL gönderim kodları
            #       eklenecektir. Örnek:
            #
            #   supabase.table("sales_history").insert({
            #       "variant_id": record.variant_id,
            #       "quantity": record.quantity,
            #       "total_price": record.total_price,
            #       "payment_method": record.payment_method,
            #       "sale_date": record.sale_date.isoformat(),
            #   }).execute()
            # ──────────────────────────────────────────────────────────
            logger.info(
                f"  → Buluta gönderiliyor... "
                f"(Satış #{record.id}, "
                f"Varyant #{record.variant_id}, "
                f"Miktar: {record.quantity}, "
                f"Toplam: {record.total_price:.2f} TL)"
            )

            # Kaydı senkronize edildi olarak işaretle
            record.is_synced = True

        db.commit()
        logger.info(
            f"✓ {count} kayıt başarıyla senkronize edildi. "
            f"[{datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')}]"
        )

    except Exception as e:
        db.rollback()
        logger.error(f"✗ Senkronizasyon hatası: {e}", exc_info=True)
    finally:
        db.close()


def start_scheduler():
    """Arka plan zamanlayıcısını başlatır."""
    scheduler.add_job(
        sync_to_cloud,
        trigger=IntervalTrigger(hours=1),
        id="cloud_sync_job",
        name="Bulut Senkronizasyonu",
        replace_existing=True,
    )
    scheduler.start()
    logger.info("⏰ Arka plan zamanlayıcısı başlatıldı. Bulut senkronizasyonu her saat başı çalışacak.")


def stop_scheduler():
    """Arka plan zamanlayıcısını durdurur."""
    if scheduler.running:
        scheduler.shutdown(wait=False)
        logger.info("⏰ Arka plan zamanlayıcısı durduruldu.")
