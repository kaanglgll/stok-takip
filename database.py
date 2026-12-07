"""
Veritabanı bağlantı yapılandırması.
SQLite kullanarak yerel dosya tabanlı veritabanı oluşturur.
WAL modu ve optimize edilmiş pragmalar ile yüksek performans sağlar.
"""

import logging

from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.orm import declarative_base, sessionmaker

from config import settings

logger = logging.getLogger("stock_tracker.database")

engine = create_engine(
    settings.database_url,
    connect_args={"check_same_thread": False},
    pool_size=5,
    max_overflow=10,
    pool_pre_ping=True,
)


@event.listens_for(engine, "connect")
def set_sqlite_pragma(dbapi_connection, connection_record):
    """SQLite performans optimizasyonları."""
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.execute("PRAGMA synchronous=NORMAL")
    cursor.execute("PRAGMA cache_size=-64000")  # 64MB cache
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.execute("PRAGMA busy_timeout=5000")
    cursor.close()


SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

Base = declarative_base()


def get_db():
    """FastAPI dependency injection için veritabanı oturumu sağlar."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


# Var olan (eski sürüm) veritabanlarına eklenecek kolonlar.
# create_all() yeni tabloları oluşturur ama var olan tablolara kolon eklemez.
_NEW_COLUMNS = {
    "product_variants": {
        "stock_version": "INTEGER NOT NULL DEFAULT 1",
        "synced_version": "INTEGER NOT NULL DEFAULT 0",
        "wc_product_id": "INTEGER",
        "wc_variation_id": "INTEGER",
    },
    "sales_history": {
        "wc_order_id": "INTEGER",
    },
}


def init_db():
    """Tabloları oluşturur ve eski veritabanlarını yeni şemaya taşır."""
    import models  # noqa: F401  (modellerin Base'e kaydolması için)

    Base.metadata.create_all(bind=engine)
    insp = inspect(engine)
    with engine.begin() as conn:
        for table, columns in _NEW_COLUMNS.items():
            existing = {c["name"] for c in insp.get_columns(table)}
            for name, ddl in columns.items():
                if name not in existing:
                    conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}"))
                    logger.info(f"Migrasyon: {table}.{name} eklendi.")
        conn.execute(
            text("CREATE INDEX IF NOT EXISTS ix_sales_wc_order ON sales_history (wc_order_id)")
        )
