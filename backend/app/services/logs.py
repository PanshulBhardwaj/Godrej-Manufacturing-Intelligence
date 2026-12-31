"""Logging and protective headers."""
from __future__ import annotations

import contextvars
import json
import logging
import time
import uuid

from ..config import get_settings

CSP = "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; font-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'; object-src 'none'"
log = logging.getLogger("godrej_mi.http")
REQUEST: contextvars.ContextVar[str | None] = contextvars.ContextVar("request_id", default=None)       # the audit log keeps it with every entry


class Json(logging.Formatter):
    def format(self, r):
        d = {"at": self.formatTime(r, "%Y-%m-%dT%H:%M:%S"), "level": r.levelname, "logger": r.name, "message": r.getMessage(), **getattr(r, "extra", {})}
        if r.exc_info:
            d["error"] = self.formatException(r.exc_info)
        return json.dumps(d, ensure_ascii=False)


def setup(level: str, fmt: str):
    if fmt == "json":
        h = logging.StreamHandler(); h.setFormatter(Json())
        logging.getLogger().handlers = [h]
    logging.getLogger().setLevel(level)


async def secure(request, call_next):
    """Every answer carries headers that stop framing, sniffing and foreign scripts. Slow or failed requests are logged, without their content."""
    t, rid = time.perf_counter(), uuid.uuid4().hex[:12]
    REQUEST.set(rid)
    res = await call_next(request)
    h, s = res.headers, get_settings()
    h["X-Content-Type-Options"], h["X-Frame-Options"], h["Referrer-Policy"], h["Permissions-Policy"], h["X-Request-Id"] = "nosniff", "DENY", "same-origin", "camera=(), microphone=(), geolocation=()", rid
    if not request.url.path.startswith(("/docs", "/redoc")):
        h["Content-Security-Policy"] = CSP
    if request.url.path.startswith("/api/"):
        h.setdefault("Cache-Control", "no-store")
    if s.production:
        h["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    ms = int((time.perf_counter() - t) * 1000)
    if res.status_code >= 500 or ms > 5000:
        log.warning("%s %s answered %s in %s ms", request.method, request.url.path, res.status_code, ms, extra={"extra": {"request_id": rid, "status": res.status_code, "ms": ms}})
    return res
