"""Lightweight in-process metrics + structured request logging.

Deliberately small: counters keyed by (method, route template, status
class) with bounded cardinality, plus one JSON log line per request.
No contract text, credentials, tokens or query strings are ever logged.
This is not a replacement for a real metrics backend (Prometheus/OTLP
export remains roadmap); it gives a single-node deployment an honest,
admin-only snapshot via ``GET /api/metrics-lite``.
"""

from __future__ import annotations

import json
import re
import threading
import time
import uuid
from collections import Counter
from typing import Any

_ID_SEGMENT = re.compile(r"^[A-Za-z0-9_-]{12,}$|^\d+$")


def route_template(path: str) -> str:
    """Collapse id-like path segments to bound label cardinality."""
    parts = []
    for segment in path.split("?", 1)[0].split("/"):
        parts.append("{id}" if _ID_SEGMENT.match(segment) else segment)
    return "/".join(parts) or "/"


class MetricsLite:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._requests: Counter[tuple[str, str, str]] = Counter()
        self._latency_ms_total: Counter[tuple[str, str]] = Counter()
        self._started_at = time.time()
        self._reviews = 0
        self._model_requests = 0
        self._input_tokens = 0
        self._output_tokens = 0

    def record_request(self, method: str, path: str, status: int, latency_ms: float) -> None:
        template = route_template(path)
        status_class = f"{status // 100}xx"
        with self._lock:
            self._requests[(method.upper(), template, status_class)] += 1
            self._latency_ms_total[(method.upper(), template)] += latency_ms

    def record_review(self, *, model_requests: int = 0, input_tokens: int = 0, output_tokens: int = 0) -> None:
        with self._lock:
            self._reviews += 1
            self._model_requests += int(model_requests or 0)
            self._input_tokens += int(input_tokens or 0)
            self._output_tokens += int(output_tokens or 0)

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            requests = [
                {"method": m, "route": r, "statusClass": s, "count": c}
                for (m, r, s), c in sorted(self._requests.items())
            ]
            latency = [
                {
                    "method": m,
                    "route": r,
                    "meanMs": round(total / max(1, sum(
                        c for (mm, rr, _), c in self._requests.items() if mm == m and rr == r
                    )), 2),
                }
                for (m, r), total in sorted(self._latency_ms_total.items())
            ]
            errors = sum(c for (_, _, s), c in self._requests.items() if s == "5xx")
            return {
                "uptimeSeconds": round(time.time() - self._started_at, 1),
                "requestsTotal": sum(self._requests.values()),
                "errors5xx": errors,
                "requests": requests,
                "latency": latency,
                "reviews": self._reviews,
                "modelRequests": self._model_requests,
                "inputTokens": self._input_tokens,
                "outputTokens": self._output_tokens,
                # Money is never invented: unit prices are not configured.
                "estimatedCost": None,
                "costNote": "单价未配置，成本金额未知；token 数为进程启动以来累计。",
            }


def structured_log_line(
    *,
    method: str,
    path: str,
    status: int,
    latency_ms: float,
    request_id: str | None = None,
) -> str:
    """One JSON object per line; route template only, no query/body/headers."""
    return json.dumps(
        {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "level": "error" if status >= 500 else "info",
            "event": "http.request",
            "requestId": request_id or uuid.uuid4().hex[:16],
            "method": method.upper(),
            "route": route_template(path),
            "status": status,
            "latencyMs": round(latency_ms, 2),
        },
        ensure_ascii=False,
        separators=(",", ":"),
    )
