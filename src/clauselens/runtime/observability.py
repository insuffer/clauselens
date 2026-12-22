"""OpenTelemetry tracing for ClauseLens (Pydantic AI native spans + local artifacts).

Design: OTel trace is an observability aid, **not** the replay source of truth.
Every CLI run can export a local ``spans.json`` next to the replayable artifacts.
Remote OTLP export is opt-in only (``CLAUSELENS_OTEL_EXPORTER=otlp`` or a standard
``OTEL_EXPORTER_OTLP_*`` endpoint) and logs a privacy warning at startup.

Environment variables
---------------------
``CLAUSELENS_OTEL_EXPORTER``
    ``memory`` (default; write ``runs/<id>/spans.json`` only), ``console``,
    ``otlp`` (OTLP/HTTP) or ``none``.
``CLAUSELENS_OTEL_INCLUDE_CONTENT``
    ``1`` to record prompts / model messages / tool arguments inside spans.
    Defaults to ``0``: content is redacted by Pydantic AI instrumentation.
``CLAUSELENS_OTEL_ENDPOINT`` / ``OTEL_EXPORTER_OTLP_TRACES_ENDPOINT`` / ``OTEL_EXPORTER_OTLP_ENDPOINT``
    OTLP/HTTP traces endpoint.
``OTEL_SERVICE_NAME``
    Resource service name (default ``clauselens``).
"""

from __future__ import annotations

import json
import logging
import os
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Mapping

from .. import __version__

logger = logging.getLogger("clauselens.observability")

SPAN_ARTIFACT_SCHEMA_VERSION = "1.0.0"
EXPORTER_MODES = ("none", "memory", "console", "otlp")
_MAX_ATTRIBUTE_CHARS = 60000


def _truthy(value: str | None) -> bool:
    return (value or "").strip().lower() in {"1", "true", "yes", "on"}


@dataclass
class ObservabilityConfig:
    exporter: str = "memory"
    include_content: bool = False
    service_name: str = "clauselens"
    endpoint: str | None = None

    @property
    def enabled(self) -> bool:
        return self.exporter != "none"


def load_observability_config(environ: Mapping[str, str] | None = None) -> ObservabilityConfig:
    """Resolve tracing config from the environment (no network side effects)."""
    env = os.environ if environ is None else environ
    raw = (env.get("CLAUSELENS_OTEL_EXPORTER") or "").strip().lower()
    trace_endpoint = (
        env.get("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT")
        or env.get("OTEL_EXPORTER_OTLP_ENDPOINT")
        or env.get("CLAUSELENS_OTEL_ENDPOINT")
    )
    if raw in {"", "auto"}:
        exporter = "otlp" if trace_endpoint else "memory"
    elif raw in {"0", "false", "off", "no", "disabled", "none"}:
        exporter = "none"
    elif raw in {"1", "true", "on", "yes", "local", "memory"}:
        exporter = "memory"
    elif raw in {"console", "otlp"}:
        exporter = raw
    else:
        logger.warning("未知 CLAUSELENS_OTEL_EXPORTER=%r，已回退为 memory（仅本地 spans.json）。", raw)
        exporter = "memory"
    return ObservabilityConfig(
        exporter=exporter,
        include_content=_truthy(env.get("CLAUSELENS_OTEL_INCLUDE_CONTENT")),
        service_name=(env.get("OTEL_SERVICE_NAME") or env.get("CLAUSELENS_OTEL_SERVICE_NAME") or "clauselens").strip() or "clauselens",
        endpoint=trace_endpoint,
    )


def _jsonable(value: Any, *, depth: int = 0) -> Any:
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        if len(value) > _MAX_ATTRIBUTE_CHARS:
            return value[:_MAX_ATTRIBUTE_CHARS] + f"...[truncated {len(value)} chars]"
        return value
    if depth >= 5:
        return str(value)[:2000]
    if isinstance(value, (list, tuple, set)):
        return [_jsonable(item, depth=depth + 1) for item in list(value)[:200]]
    if isinstance(value, dict):
        return {str(key): _jsonable(item, depth=depth + 1) for key, item in list(value.items())[:200]}
    return str(value)[:2000]


def _iso_from_ns(ns: int | None) -> str | None:
    if not ns:
        return None
    return datetime.fromtimestamp(ns / 1_000_000_000, tz=timezone.utc).isoformat()


def _span_to_dict(span: Any) -> dict[str, Any]:
    context = getattr(span, "context", None)
    parent = getattr(span, "parent", None)
    start_ns = getattr(span, "start_time", None)
    end_ns = getattr(span, "end_time", None)
    duration_ms = round((end_ns - start_ns) / 1_000_000, 3) if start_ns and end_ns else None
    status = getattr(span, "status", None)
    events: list[dict[str, Any]] = []
    for event in getattr(span, "events", ()) or ():
        events.append(
            {
                "name": event.name,
                "time": _iso_from_ns(getattr(event, "timestamp", None)),
                "attributes": _jsonable(dict(event.attributes or {})),
            }
        )
    attributes = getattr(span, "attributes", None) or {}
    return {
        "traceId": f"{context.trace_id:032x}" if context is not None else None,
        "spanId": f"{context.span_id:016x}" if context is not None else None,
        "parentSpanId": f"{parent.span_id:016x}" if parent is not None and parent.is_valid else None,
        "name": span.name,
        "kind": span.kind.name if hasattr(span.kind, "name") else str(span.kind),
        "startTime": _iso_from_ns(start_ns),
        "endTime": _iso_from_ns(end_ns),
        "durationMs": duration_ms,
        "status": status.status_code.name if status is not None and hasattr(status.status_code, "name") else str(status),
        "statusDescription": getattr(status, "description", None) if status is not None else None,
        "attributes": _jsonable(dict(attributes)),
        "events": events,
    }


class _CollectingSpanExporter:  # pragma: no cover - tiny adapter around OTel SDK types
    """Minimal in-memory SpanExporter (avoids depending on SDK test utilities)."""

    def __init__(self) -> None:
        self.spans: list[Any] = []

    def export(self, spans: Any) -> Any:
        from opentelemetry.sdk.trace.export import SpanExportResult

        self.spans.extend(spans)
        return SpanExportResult.SUCCESS

    def shutdown(self) -> None:
        return None

    def force_flush(self, timeout_millis: int = 30000) -> bool:
        return True


@dataclass
class TracingSession:
    config: ObservabilityConfig
    enabled: bool = False
    exporter: str = "none"
    provider: Any = None
    settings: Any = None
    tracer: Any = None
    collector: _CollectingSpanExporter | None = None
    disabled_reason: str | None = None

    @property
    def instrumented(self) -> bool:
        return bool(self.settings is not None)

    @contextmanager
    def span(self, name: str, attributes: dict[str, Any] | None = None) -> Iterator[Any]:
        """Open a current span; no-op when tracing is disabled."""
        if not self.enabled or self.tracer is None:
            yield None
            return
        with self.tracer.start_as_current_span(name, attributes=_jsonable(attributes or {})) as span:
            yield span

    def _force_flush(self) -> None:
        if self.provider is not None:
            try:
                self.provider.force_flush(5000)
            except Exception:  # pragma: no cover - defensive
                pass

    def write_spans(self, path: str | Path) -> dict[str, Any] | None:
        """Flush and write collected spans as JSON; returns the payload."""
        if not self.enabled or self.collector is None:
            return None
        self._force_flush()
        spans = sorted(self.collector.spans, key=lambda item: (getattr(item, "start_time", 0) or 0))
        payload = {
            "schemaVersion": SPAN_ARTIFACT_SCHEMA_VERSION,
            "generatedAt": datetime.now(timezone.utc).isoformat(),
            "serviceName": self.config.service_name,
            "exporter": self.exporter,
            "includeContent": self.config.include_content,
            "pydanticAiInstrumentation": self.instrumented,
            "clauselensVersion": __version__,
            "spanCount": len(spans),
            "spans": [_span_to_dict(span) for span in spans],
        }
        out_path = Path(path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        return payload

    def meta(self, spans_file: str | None = None) -> dict[str, Any]:
        count = len(self.collector.spans) if self.collector is not None else 0
        meta: dict[str, Any] = {
            "enabled": self.enabled,
            "exporter": self.exporter,
            "includeContent": self.config.include_content,
            "pydanticAiInstrumented": self.instrumented,
            "spanCount": count,
        }
        if spans_file and self.enabled:
            meta["spansFile"] = spans_file
        if self.disabled_reason:
            meta["reason"] = self.disabled_reason
        return meta

    def shutdown(self) -> None:
        if self.provider is not None:
            try:
                self.provider.shutdown()
            except Exception:  # pragma: no cover - defensive
                pass


def start_tracing(config: ObservabilityConfig | None = None) -> TracingSession:
    """Create an isolated TracerProvider + Pydantic AI instrumentation settings.

    The provider is *not* registered globally; passing the settings to rule agents
    is enough for Pydantic AI native spans (including harness guardrail decisions).
    When the OTel SDK is unavailable tracing degrades to a disabled session.
    """
    cfg = config or load_observability_config()
    if not cfg.enabled:
        return TracingSession(config=cfg, enabled=False, exporter="none")
    try:
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor, ConsoleSpanExporter, SimpleSpanProcessor
        from pydantic_ai.models.instrumented import InstrumentationSettings
    except Exception as exc:
        logger.warning("OpenTelemetry SDK 未安装，追踪已禁用：%s", exc)
        return TracingSession(
            config=cfg,
            enabled=False,
            exporter="none",
            disabled_reason=f"otel_sdk_unavailable: {type(exc).__name__}",
        )

    provider = TracerProvider(resource=Resource.create({"service.name": cfg.service_name}))
    collector = _CollectingSpanExporter()
    provider.add_span_processor(SimpleSpanProcessor(collector))
    effective_exporter = cfg.exporter
    if cfg.exporter == "console":
        provider.add_span_processor(SimpleSpanProcessor(ConsoleSpanExporter()))
    elif cfg.exporter == "otlp":
        try:
            from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

            exporter = OTLPSpanExporter(endpoint=cfg.endpoint) if cfg.endpoint else OTLPSpanExporter()
            provider.add_span_processor(BatchSpanProcessor(exporter))
            logger.warning(
                "OpenTelemetry OTLP 导出已启用（endpoint=%s）：span 可能包含 prompt、工具结果与合同片段。",
                cfg.endpoint or "OTEL_EXPORTER_OTLP_* 默认端点",
            )
        except Exception as exc:
            logger.warning("OTLP exporter 初始化失败，已退回本地 spans.json：%s", exc)
            effective_exporter = "memory"
    settings = InstrumentationSettings(tracer_provider=provider, include_content=cfg.include_content)
    tracer = provider.get_tracer("clauselens", __version__)
    return TracingSession(
        config=cfg,
        enabled=True,
        exporter=effective_exporter,
        provider=provider,
        settings=settings,
        tracer=tracer,
        collector=collector,
    )
