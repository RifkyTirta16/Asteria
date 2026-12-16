"""Structured JSON logging untuk Asteria (Fase 9).

Semua log dikeluarkan sebagai JSON baris per baris (JSON Lines) agar mudah
ditangkap oleh agent observability (Promtail, Fluent Bit, CloudWatch, dll).
Kunci rahasia (API key, token, password) secara otomatis disembunyikan.
"""

from __future__ import annotations

import json
import logging
import os
import re
import sys
from typing import Any

_SECRET_KEYS = re.compile(
    r"(api[_-]?key|secret|token|password|passwd|private[_-]?key|authorization)",
    re.IGNORECASE,
)


def _scrub(value: Any) -> Any:
    """Rekursif sembunyikan nilai yang mungkin berisi secret."""
    if isinstance(value, dict):
        return {k: ("***" if _SECRET_KEYS.search(str(k)) else _scrub(v)) for k, v in value.items()}
    if isinstance(value, list):
        return [_scrub(v) for v in value]
    if isinstance(value, str):
        if _SECRET_KEYS.search(value) and len(value) > 4:
            return value[:4] + "***"
    return value


class JsonFormatter(logging.Formatter):
    """Format log record sebagai satu baris JSON."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        if record.exc_info:
            payload["exc_info"] = self.formatException(record.exc_info)
        # Extra fields yang dikaitkan saat pemanggilan logger
        for key in ("event", "user_id", "symbol", "endpoint", "latency_ms"):
            if hasattr(record, key):
                payload[key] = getattr(record, key)
        return json.dumps(_scrub(payload), ensure_ascii=False)


def configure_logging(level: str | int = logging.INFO) -> None:
    """Aktifkan JSON logging ke stdout. Panggil sekali saat aplikasi mulai."""
    root = logging.getLogger()
    root.handlers.clear()
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root.addHandler(handler)
    root.setLevel(level if isinstance(level, int) else getattr(logging, level.upper(), logging.INFO))


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)


def log_event(
    logger: logging.Logger,
    level: int,
    message: str,
    *,
    event: str | None = None,
    user_id: int | str | None = None,
    symbol: str | None = None,
    endpoint: str | None = None,
    latency_ms: float | None = None,
    extra: dict[str, Any] | None = None,
) -> None:
    """Emit log dengan field terstruktur untuk observability."""
    kwargs: dict[str, Any] = {}
    if event is not None:
        kwargs["event"] = event
    if user_id is not None:
        kwargs["user_id"] = user_id
    if symbol is not None:
        kwargs["symbol"] = symbol
    if endpoint is not None:
        kwargs["endpoint"] = endpoint
    if latency_ms is not None:
        kwargs["latency_ms"] = round(latency_ms, 2)
    if extra:
        kwargs.update(extra)
    logger.log(level, message, extra=kwargs)
