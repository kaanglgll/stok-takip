"""
Testler için sahte WooCommerce sitesi.

Gerçek WooCommerce REST API v3'ün senkronun kullandığı kısmını taklit eder:
ürün/varyasyon listeleme (sayfalama + X-WP-TotalPages), toplu stok güncelleme,
değişiklik tarihine göre sipariş listeleme ve consumer key/secret doğrulaması.
"""

from __future__ import annotations

import base64
from datetime import datetime, timedelta, timezone

from fastapi import FastAPI, HTTPException, Request, Response

KEY, SECRET = "ck_test", "cs_test"


class FakeStore:
    def __init__(self):
        self.products: dict[int, dict] = {}
        self.variations: dict[int, dict[int, dict]] = {}
        self.orders: dict[int, dict] = {}
        self.requests: list[str] = []
        self.down = False  # True → bağlantı hatası benzetimi
        self._next_id = 100

    def _id(self) -> int:
        self._next_id += 1
        return self._next_id

    def add_simple(self, sku: str, stock: int = 0) -> int:
        pid = self._id()
        self.products[pid] = {"id": pid, "type": "simple", "sku": sku, "stock_quantity": stock}
        return pid

    def add_variable(self, skus: list[str]) -> tuple[int, dict[str, int]]:
        pid = self._id()
        self.products[pid] = {"id": pid, "type": "variable", "sku": "", "stock_quantity": None}
        self.variations[pid] = {}
        ids = {}
        for sku in skus:
            vid = self._id()
            self.variations[pid][vid] = {"id": vid, "sku": sku, "stock_quantity": 0}
            ids[sku] = vid
        return pid, ids

    def stock_of(self, sku: str) -> int | None:
        for p in self.products.values():
            if p["sku"] == sku:
                return p["stock_quantity"]
        for vs in self.variations.values():
            for v in vs.values():
                if v["sku"] == sku:
                    return v["stock_quantity"]
        return None

    def place_order(self, oid: int, items: list[tuple[str, int]], status="processing",
                    when: datetime | None = None, price: float = 80.0) -> None:
        when = when or datetime.now(timezone.utc)
        ts = when.strftime("%Y-%m-%dT%H:%M:%S")
        self.orders[oid] = {
            "id": oid,
            "status": status,
            "date_created_gmt": ts,
            "date_modified_gmt": ts,
            "billing": {"first_name": "Ayşe", "last_name": "Yılmaz"},
            "line_items": [
                {"sku": sku, "quantity": q, "total": f"{price * q:.2f}", "total_tax": "0.00"}
                for sku, q in items
            ],
        }
        # Gerçek WooCommerce sipariş oluşunca kendi stoğunu da düşer
        if status in ("processing", "on-hold", "completed"):
            self._adjust(items, -1)

    def set_status(self, oid: int, status: str, later_by: timedelta = timedelta(seconds=30)) -> None:
        o = self.orders[oid]
        o["status"] = status
        o["date_modified_gmt"] = (datetime.now(timezone.utc) + later_by).strftime("%Y-%m-%dT%H:%M:%S")
        if status in ("cancelled", "refunded"):
            self._adjust([(li["sku"], li["quantity"]) for li in o["line_items"]], +1)

    def _adjust(self, items, sign):
        for sku, q in items:
            for p in self.products.values():
                if p["sku"] == sku:
                    p["stock_quantity"] += sign * q
            for vs in self.variations.values():
                for v in vs.values():
                    if v["sku"] == sku:
                        v["stock_quantity"] += sign * q


def create_app(store: FakeStore) -> FastAPI:
    app = FastAPI()

    @app.middleware("http")
    async def auth_and_log(request: Request, call_next):
        store.requests.append(f"{request.method} {request.url.path}")
        if store.down:
            return Response("Service Unavailable", status_code=503)
        header = request.headers.get("authorization", "")
        expected = "Basic " + base64.b64encode(f"{KEY}:{SECRET}".encode()).decode()
        if header != expected:
            return Response('{"code":"woocommerce_rest_cannot_view"}', status_code=401)
        return await call_next(request)

    def page(items: list, request: Request, response: Response) -> list:
        per = int(request.query_params.get("per_page", 10))
        n = int(request.query_params.get("page", 1))
        total_pages = max(1, -(-len(items) // per))
        response.headers["X-WP-TotalPages"] = str(total_pages)
        return items[(n - 1) * per : n * per]

    @app.get("/wp-json/wc/v3/products")
    def products(request: Request, response: Response):
        return page(list(store.products.values()), request, response)

    @app.get("/wp-json/wc/v3/products/{pid}/variations")
    def variations(pid: int, request: Request, response: Response):
        return page(list(store.variations.get(pid, {}).values()), request, response)

    def _batch(target: dict[int, dict], body: dict) -> dict:
        out = []
        for u in body.get("update", []):
            item = target.get(u["id"])
            if item is None:
                out.append({"id": u["id"], "error": {"code": "woocommerce_rest_product_invalid_id",
                                                     "message": "Invalid ID."}})
                continue
            item["stock_quantity"] = u["stock_quantity"]
            out.append(dict(item))
        return {"update": out}

    @app.post("/wp-json/wc/v3/products/batch")
    async def products_batch(request: Request):
        return _batch(store.products, await request.json())

    @app.post("/wp-json/wc/v3/products/{pid}/variations/batch")
    async def variations_batch(pid: int, request: Request):
        if pid not in store.variations:
            raise HTTPException(404)
        return _batch(store.variations[pid], await request.json())

    @app.get("/wp-json/wc/v3/orders")
    def orders(request: Request, response: Response):
        since = request.query_params.get("modified_after")
        items = list(store.orders.values())
        if since:
            items = [o for o in items if o["date_modified_gmt"] > since]
        return page(items, request, response)

    return app
