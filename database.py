"""
Veritabanı bağlantı yapılandırması.
SQLite kullanarak yerel dosya tabanlı veritabanı oluşturur.
WAL modu ve optimize edilmiş pragmalar ile yüksek performans sağlar.
"""

from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker, declarative_base

SQLALCHEMY_DATABASE_URL = "sqlite:///./stock_tracker.db"

engine = create_engine(
    SQLALCHEMY_DATABASE_URL,
    connect_args={"check_same_thread": False},
    # Connection pool ayarları - yerel ağ için optimize edilmiş
    pool_size=5,
    max_overflow=10,
    pool_pre_ping=True,
)


@event.listens_for(engine, "connect")
def set_sqlite_pragma(dbapi_connection, connection_record):
    """
    SQLite performans optimizasyonları.
    WAL modu ve diğer pragmalar milisaniye düzeyinde yanıt süreleri sağlar.
    """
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
    """
    FastAPI dependency injection için veritabanı oturumu sağlar.
    Her istek sonunda oturum otomatik olarak kapatılır.
    """
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
