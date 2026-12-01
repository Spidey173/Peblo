import contextvars
import json
import logging
import threading
import time
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any, Dict

request_id_ctx: contextvars.ContextVar[str] = contextvars.ContextVar("request_id", default="-")

SENSITIVE_KEYS = frozenset(
    {
        "password",
        "hashed_password",
        "token",
        "access_token",
        "refresh_token",
        "authorization",
        "api_key",
        "groq_api_key",
        "gemini_api_key",
        "embedding_api_key",
        "secret_key",
        "content",
        "chunk_text",
    }
)


def _redact_dict(data: Dict[str, Any]) -> Dict[str, Any]:
    redacted: Dict[str, Any] = {}
    for k, v in data.items():
        if k.lower() in SENSITIVE_KEYS:
            redacted[k] = "[REDACTED]"
        elif isinstance(v, dict):
            redacted[k] = _redact_dict(v)
        else:
            redacted[k] = v
    return redacted


class StructuredJsonFormatter(logging.Formatter):
    """Structured JSON log formatter with request correlation IDs and secret redaction."""

    def format(self, record: logging.LogRecord) -> str:
        payload: Dict[str, Any] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "request_id": request_id_ctx.get(),
            "message": record.getMessage(),
        }
        extra_fields = getattr(record, "structured", None)
        if isinstance(extra_fields, dict):
            payload.update(_redact_dict(extra_fields))
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)


def configure_logging(level: str = "INFO") -> None:
    root = logging.getLogger()
    root.setLevel(getattr(logging, level.upper(), logging.INFO))
    handler = logging.StreamHandler()
    handler.setFormatter(StructuredJsonFormatter())
    root.handlers = [handler]


class MetricsRegistry:
    """Thread-safe lightweight in-process observability metrics registry."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.reset()

    def reset(self) -> None:
        with self._lock:
            self._counters: Dict[str, int] = defaultdict(int)
            self._latencies_ms: Dict[str, list[float]] = defaultdict(list)
            self._started_at = time.monotonic()

    def inc(self, name: str, value: int = 1) -> None:
        with self._lock:
            self._counters[name] += value

    def observe_ms(self, name: str, duration_ms: float) -> None:
        with self._lock:
            samples = self._latencies_ms[name]
            samples.append(round(duration_ms, 2))
            if len(samples) > 1000:
                del samples[: len(samples) - 1000]

    def snapshot(self) -> Dict[str, Any]:
        with self._lock:
            latency_summary: Dict[str, Dict[str, float]] = {}
            for name, vals in self._latencies_ms.items():
                if not vals:
                    continue
                ordered = sorted(vals)
                p95_idx = min(len(ordered) - 1, int(0.95 * len(ordered)))
                latency_summary[name] = {
                    "count": len(ordered),
                    "avg_ms": round(sum(ordered) / len(ordered), 2),
                    "p95_ms": ordered[p95_idx],
                    "max_ms": ordered[-1],
                }
            return {
                "uptime_seconds": round(time.monotonic() - self._started_at, 1),
                "counters": dict(self._counters),
                "latencies": latency_summary,
            }


metrics = MetricsRegistry()
