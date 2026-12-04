"""Per-IP rate limiting (slowapi). X-Forwarded-For is only believed as far as our own proxies wrote it: the client
controls everything to the left of that."""

from __future__ import annotations

from fastapi import Request
from slowapi import Limiter

from app.core.config import get_settings


def client_ip(request: Request) -> str:
    direct = request.client.host if request.client else "unknown"
    hops = get_settings().trusted_proxy_hops
    chain = [p.strip() for p in request.headers.get("x-forwarded-for", "").split(",") if p.strip()]
    return chain[-hops] if hops > 0 and len(chain) >= hops else direct


limiter = Limiter(key_func=client_ip, enabled=get_settings().rate_limit_enabled)
