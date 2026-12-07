"""
Uygulama ayarları.

Tüm ayarlar ortam değişkenlerinden ya da proje klasöründeki `.env` dosyasından
okunur. Gizli bilgiler (WooCommerce anahtarları, POS şifresi) koda yazılmaz.

Örnek `.env`:

    POS_USER=kasa
    POS_PASSWORD=uzun-ve-rastgele-bir-sifre

    WC_URL=https://ornek-dukkan.com
    WC_CONSUMER_KEY=ck_xxxxxxxxxxxxxxxxxxxx
    WC_CONSUMER_SECRET=cs_xxxxxxxxxxxxxxxxxxxx

    SYNC_INTERVAL_SECONDS=60
    TZ_OFFSET_HOURS=3
"""

from __future__ import annotations

import os
import secrets
from dataclasses import dataclass
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
ENV_FILE = BASE_DIR / ".env"


def _load_env_file(path: Path) -> None:
    """Basit .env okuyucu (ek bağımlılık gerektirmez). Ortamda zaten
    tanımlı olan değişkenlerin üzerine yazmaz."""
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def _ensure_pos_password() -> None:
    """POS_PASSWORD tanımlı değilse rastgele bir şifre üretip .env'e yazar.
    Böylece sistem hiçbir zaman şifresiz açılmaz."""
    if os.environ.get("POS_PASSWORD"):
        return
    password = secrets.token_urlsafe(12)
    with ENV_FILE.open("a", encoding="utf-8") as f:
        f.write(f"\nPOS_USER={os.environ.get('POS_USER', 'kasa')}\nPOS_PASSWORD={password}\n")
    os.environ["POS_PASSWORD"] = password
    os.environ.setdefault("POS_USER", "kasa")
    print(
        "\n" + "=" * 60
        + "\n  POS şifresi oluşturuldu ve .env dosyasına yazıldı."
        + f"\n  Kullanıcı: {os.environ['POS_USER']}"
        + f"\n  Şifre    : {password}"
        + "\n" + "=" * 60 + "\n"
    )


@dataclass(frozen=True)
class Settings:
    pos_user: str
    pos_password: str
    wc_url: str
    wc_consumer_key: str
    wc_consumer_secret: str
    sync_interval_seconds: int
    tz_offset_hours: int
    database_url: str

    @property
    def woocommerce_enabled(self) -> bool:
        return bool(self.wc_url and self.wc_consumer_key and self.wc_consumer_secret)


def load_settings() -> Settings:
    _load_env_file(ENV_FILE)
    if os.environ.get("STOCK_TRACKER_TESTING") != "1":
        _ensure_pos_password()
    return Settings(
        pos_user=os.environ.get("POS_USER", "kasa"),
        pos_password=os.environ.get("POS_PASSWORD", ""),
        wc_url=os.environ.get("WC_URL", "").rstrip("/"),
        wc_consumer_key=os.environ.get("WC_CONSUMER_KEY", ""),
        wc_consumer_secret=os.environ.get("WC_CONSUMER_SECRET", ""),
        sync_interval_seconds=max(10, int(os.environ.get("SYNC_INTERVAL_SECONDS", "60"))),
        tz_offset_hours=int(os.environ.get("TZ_OFFSET_HOURS", "3")),
        database_url=os.environ.get(
            "DATABASE_URL", f"sqlite:///{(BASE_DIR / 'stock_tracker.db').as_posix()}"
        ),
    )


settings = load_settings()
