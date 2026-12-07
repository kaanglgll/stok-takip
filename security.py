"""
Kimlik doğrulama.

Tüm uç noktalar (arayüz, API, /docs) HTTP Basic Auth ile korunur.
Tarayıcı ilk açılışta kullanıcı adı/şifre sorar, sonra aynı adrese giden
tüm istekler için bunu kendisi gönderir; bu yüzden arayüzde değişiklik
gerekmez. /health uç noktası izleme için açık bırakılmıştır.
"""

from __future__ import annotations

import base64
import secrets

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import PlainTextResponse

PUBLIC_PATHS = {"/health"}


def _check(header: str | None, user: str, password: str) -> bool:
    if not header or not header.lower().startswith("basic "):
        return False
    try:
        decoded = base64.b64decode(header[6:]).decode("utf-8")
    except Exception:
        return False
    given_user, _, given_pass = decoded.partition(":")
    # Zamanlama saldırılarına karşı sabit süreli karşılaştırma
    return secrets.compare_digest(given_user.encode(), user.encode()) & secrets.compare_digest(
        given_pass.encode(), password.encode()
    )


class BasicAuthMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, user: str, password: str):
        super().__init__(app)
        if not password:
            raise RuntimeError("POS_PASSWORD boş olamaz.")
        self.user = user
        self.password = password

    async def dispatch(self, request: Request, call_next):
        if request.url.path in PUBLIC_PATHS:
            return await call_next(request)
        if not _check(request.headers.get("authorization"), self.user, self.password):
            return PlainTextResponse(
                "Giriş gerekli",
                status_code=401,
                headers={"WWW-Authenticate": 'Basic realm="Stok Takip", charset="UTF-8"'},
            )
        return await call_next(request)
