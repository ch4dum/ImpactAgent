"""Per-client-IP rate limit (backend.md §7).

Behind the tunnel the client address comes from `CF-Connecting-IP`; that header is trusted only
when the direct peer is one of `TRUSTED_PROXY_IPS` (the compose network), so a LAN client cannot
spoof it by connecting to the published port.
"""

from __future__ import annotations

import ipaddress
import threading
import time
from collections import deque

from fastapi import Request

from iaserver.core.settings import Settings


def _in_any(host: str, networks: str) -> bool:
    if not networks:
        return False
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        return False
    for raw in networks.split(","):
        raw = raw.strip()
        if not raw:
            continue
        try:
            if addr in ipaddress.ip_network(raw, strict=False):
                return True
        except ValueError:
            continue
    return False


def client_ip(request: Request, settings: Settings) -> str:
    peer = request.client.host if request.client else ""
    if _in_any(peer, settings.trusted_proxy_ips):
        return (request.headers.get("cf-connecting-ip") or peer).strip()
    return peer


class RateLimiter:
    """Sliding 60 s window per key; an in-process limiter is enough for the single beta box."""

    MAX_KEYS = 4096

    def __init__(self, per_minute: int):
        self.per_minute = max(0, int(per_minute))
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def allow(self, key: str, per_minute: int | None = None, now: float | None = None) -> bool:
        limit = self.per_minute if per_minute is None else max(0, int(per_minute))
        if limit <= 0:
            return True
        now = time.monotonic() if now is None else now
        window = now - 60.0
        with self._lock:
            hits = self._hits.setdefault(key, deque())
            while hits and hits[0] < window:
                hits.popleft()
            if len(hits) >= limit:
                return False
            hits.append(now)
            if len(self._hits) > self.MAX_KEYS:
                self._prune(window)
            return True

    def _prune(self, window: float) -> None:
        """Drop keys whose window is empty so a stream of IPs cannot grow the dict forever."""
        for key in [k for k, v in self._hits.items() if not v or v[-1] < window]:
            del self._hits[key]

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()
