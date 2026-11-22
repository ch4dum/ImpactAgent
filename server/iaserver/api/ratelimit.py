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


def rate_key(ip: str) -> str:
    """One key per IPv4 address, one per IPv6 /64 (a client can rotate its /128 for free)."""
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return ip
    if isinstance(addr, ipaddress.IPv6Address):
        if addr.ipv4_mapped is not None:      # ::ffff:1.2.3.4 is an IPv4 client
            return str(addr.ipv4_mapped)
        network = ipaddress.ip_network((addr, 64), strict=False)
        return f"{network.network_address}/64"
    return str(addr)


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


class DailyLimiter:
    """A per-key 24 h counter for the anonymous sample coach.

    In-process like `RateLimiter`: one beta box means one counter, and a restart only gives the
    demo back a few messages. Keys are pruned once their day has passed; `check` never creates a
    key, so the map only grows with callers that passed every budget (`record` follows a check),
    which the global ceiling bounds per day. The signed-in coach keeps its `coach_usage` rows.
    """

    MAX_KEYS = 4096
    WINDOW_S = 86400.0

    def __init__(self, per_day: int):
        self.per_day = max(0, int(per_day))
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def allow(self, key: str, now: float | None = None) -> tuple[bool, int]:
        """-> (allowed, used). `used` is the count after the call when allowed, else the count."""
        allowed, used = self.check(key, now)
        if not allowed:
            return False, used
        return True, self.record(key, now)

    def check(self, key: str, now: float | None = None) -> tuple[bool, int]:
        """Would `key` still fit? Never records a hit (call `record` after every check passes)."""
        if self.per_day <= 0:
            return False, 0
        now = time.monotonic() if now is None else now
        window = now - self.WINDOW_S
        with self._lock:
            hits = self._hits.get(key)
            if hits is None:
                return True, 0
            while hits and hits[0] < window:
                hits.popleft()
            return len(hits) < self.per_day, len(hits)

    def record(self, key: str, now: float | None = None) -> int:
        """Record one hit for `key` (the caller has already checked every limiter)."""
        now = time.monotonic() if now is None else now
        window = now - self.WINDOW_S
        with self._lock:
            hits = self._hits.setdefault(key, deque())
            while hits and hits[0] < window:
                hits.popleft()
            hits.append(now)
            if len(self._hits) > self.MAX_KEYS:
                for old in [k for k, v in self._hits.items() if not v or v[-1] < window]:
                    del self._hits[old]
            return len(hits)

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()
