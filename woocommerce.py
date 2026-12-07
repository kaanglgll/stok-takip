"""
WooCommerce REST API (v3) istemcisi.

Sadece senkron için gereken uç noktaları kapsar:
- Ürün ve varyasyon listesi (SKU → id eşlemesi için)
- Toplu stok güncelleme (batch, istek başına 100 kayda kadar)
- Sipariş listesi (değişiklik tarihine göre)

Kimlik doğrulama: WooCommerce > Ayarlar > Gelişmiş > REST API'den
"Okuma/Yazma" yetkili bir anahtar oluşturulur. HTTPS üzerinden Basic Auth.
"""

from __future__ import annotations

import logging
from typing import Any, Iterator

import httpx

logger = logging.getLogger("stock_tracker.woocommerce")

PER_PAGE = 100
BATCH_LIMIT = 100


class WooCommerceError(Exception):
    pass


class WooCommerceClient:
    def __init__(self, base_url: str, key: str, secret: str, client: httpx.Client | None = None):
        self.base = base_url.rstrip("/") + "/wp-json/wc/v3"
        self.http = client or httpx.Client(timeout=20.0)
        self.auth = (key, secret)
        self.request_count = 0  # izleme/test için

    # ── düşük seviye ──────────────────────────────────────────

    def _request(self, method: str, path: str, **kwargs) -> httpx.Response:
        self.request_count += 1
        try:
            r = self.http.request(method, self.base + path, auth=self.auth, **kwargs)
        except httpx.HTTPError as e:
            raise WooCommerceError(f"Bağlantı hatası: {e}") from e
        if r.status_code >= 400:
            raise WooCommerceError(f"{method} {path} → {r.status_code}: {r.text[:300]}")
        return r

    def _paginate(self, path: str, params: dict[str, Any] | None = None) -> Iterator[dict]:
        page = 1
        while True:
            q = {"per_page": PER_PAGE, "page": page, **(params or {})}
            r = self._request("GET", path, params=q)
            items = r.json()
            yield from items
            total_pages = int(r.headers.get("X-WP-TotalPages", "1") or 1)
            if page >= total_pages or len(items) < PER_PAGE:
                break
            page += 1

    # ── ürünler ───────────────────────────────────────────────

    def build_sku_index(self) -> dict[str, tuple[int, int | None]]:
        """Sitedeki tüm SKU'ları {sku: (product_id, variation_id|None)} olarak döndürür.

        Basit ürünlerde variation_id None'dır. Değişken ürünlerin (ör. bir iplik,
        renkleri varyasyon) her varyasyonu ayrı SKU taşır.
        """
        index: dict[str, tuple[int, int | None]] = {}
        for p in self._paginate("/products", {"status": "any"}):
            if p.get("type") == "variable":
                for v in self._paginate(f"/products/{p['id']}/variations"):
                    if v.get("sku"):
                        index[v["sku"]] = (p["id"], v["id"])
            elif p.get("sku"):
                index[p["sku"]] = (p["id"], None)
        return index

    def batch_update_stock(
        self, product_id: int | None, updates: list[tuple[int, int]]
    ) -> dict[int, str | None]:
        """Stokları toplu günceller.

        product_id None ise `updates` basit ürünlerdir; değilse o ürünün varyasyonlarıdır.
        updates: [(id, stok), ...]. Dönen sözlük: {id: hata_mesajı | None}.
        """
        path = "/products/batch" if product_id is None else f"/products/{product_id}/variations/batch"
        results: dict[int, str | None] = {}
        for i in range(0, len(updates), BATCH_LIMIT):
            chunk = updates[i : i + BATCH_LIMIT]
            body = {
                "update": [
                    {"id": item_id, "manage_stock": True, "stock_quantity": qty}
                    for item_id, qty in chunk
                ]
            }
            r = self._request("POST", path, json=body)
            returned = {item.get("id"): item for item in r.json().get("update", [])}
            for item_id, _ in chunk:
                item = returned.get(item_id)
                if item is None:
                    results[item_id] = "yanıtta yok"
                elif item.get("error"):
                    results[item_id] = str(item["error"].get("message", item["error"]))
                else:
                    results[item_id] = None
        return results

    # ── siparişler ────────────────────────────────────────────

    def orders_modified_after(self, iso_utc: str) -> list[dict]:
        """Belirtilen andan sonra oluşturulan/değişen siparişler (eskiden yeniye)."""
        orders = list(
            self._paginate("/orders", {"modified_after": iso_utc, "dates_are_gmt": "true"})
        )
        orders.sort(key=lambda o: (o.get("date_modified_gmt") or "", o.get("id", 0)))
        return orders
