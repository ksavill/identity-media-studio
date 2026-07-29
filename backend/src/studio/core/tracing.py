"""Optional OpenTelemetry tracing and trace-correlated structured logging.

Tracing is off by default and degrades to a no-op when the OpenTelemetry packages
(the ``observability`` extra) are not installed or ``STUDIO_OTEL_ENABLED`` is false,
so the core runtime never depends on it. When enabled, each API request becomes a
server span via the standard ASGI instrumentation, and every structured log line
carries the active trace and span ids plus a per-request id for correlation.

Metrics remain exposed through the Prometheus text endpoint (``/api/v1/metrics``),
which an OpenTelemetry Collector can scrape with its Prometheus receiver; this module
only owns traces and log correlation.
"""

from __future__ import annotations

import uuid
from contextvars import ContextVar
from typing import Any

from studio.core.config import Settings
from studio.core.logging import get_logger

log = get_logger("studio.tracing")

try:  # pragma: no cover - the ImportError branch runs only without the extra
    from opentelemetry import trace as _otel_trace

    _OTEL_AVAILABLE = True
except ImportError:  # pragma: no cover
    _otel_trace = None
    _OTEL_AVAILABLE = False

request_id_var: ContextVar[str | None] = ContextVar("studio_request_id", default=None)

_ID_ALLOWED = frozenset(
    "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ-_."
)

_configured = False


def otel_available() -> bool:
    return _OTEL_AVAILABLE


def new_request_id() -> str:
    return uuid.uuid4().hex


def sanitize_request_id(value: str | None) -> str | None:
    """Accept a caller-supplied id only if short and character-safe; else None."""
    if not value:
        return None
    trimmed = value.strip()
    if not 1 <= len(trimmed) <= 128:
        return None
    if any(char not in _ID_ALLOWED for char in trimmed):
        return None
    return trimmed


def format_trace_id(trace_id: int) -> str:
    return f"{trace_id:032x}"


def format_span_id(span_id: int) -> str:
    return f"{span_id:016x}"


def current_trace_context() -> dict[str, str]:
    """trace_id/span_id of the active recording span, or empty when none/disabled."""
    if not _OTEL_AVAILABLE:
        return {}
    span = _otel_trace.get_current_span()
    context = span.get_span_context()
    if context is None or not context.is_valid:
        return {}
    return {
        "trace_id": format_trace_id(context.trace_id),
        "span_id": format_span_id(context.span_id),
    }


def add_trace_correlation(
    _logger: Any,
    _method_name: str,
    event_dict: dict[str, Any],
) -> dict[str, Any]:
    """structlog processor: attach the request id and active trace/span ids."""
    request_id = request_id_var.get()
    if request_id is not None:
        event_dict.setdefault("request_id", request_id)
    for key, value in current_trace_context().items():
        event_dict.setdefault(key, value)
    return event_dict


def configure_tracing(settings: Settings) -> bool:
    """Install a global TracerProvider when enabled and available. Idempotent.

    Returns whether tracing is active so the caller can decide to add the ASGI
    tracing middleware.
    """
    global _configured
    if _configured:
        return _OTEL_AVAILABLE and settings.otel_enabled
    _configured = True
    if not settings.otel_enabled:
        return False
    if not _OTEL_AVAILABLE:
        log.warning(
            "otel_enabled_but_unavailable",
            hint="install the 'observability' extra to enable tracing",
        )
        return False

    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor, ConsoleSpanExporter

    import studio

    resource = Resource.create(
        {
            "service.name": settings.otel_service_name,
            "service.version": studio.__version__,
            "deployment.environment": settings.environment,
        }
    )
    provider = TracerProvider(resource=resource)
    if settings.otel_exporter == "console":
        exporter: Any = ConsoleSpanExporter()
    else:
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

        exporter = (
            OTLPSpanExporter(endpoint=settings.otel_exporter_endpoint)
            if settings.otel_exporter_endpoint
            else OTLPSpanExporter()
        )
    provider.add_span_processor(BatchSpanProcessor(exporter))
    _otel_trace.set_tracer_provider(provider)
    log.info(
        "otel_tracing_configured",
        exporter=settings.otel_exporter,
        service=settings.otel_service_name,
    )
    return True


def asgi_tracing_middleware_class() -> Any:
    """The standard OTel server-span ASGI middleware class for ``add_middleware``."""
    from opentelemetry.instrumentation.asgi import OpenTelemetryMiddleware

    return OpenTelemetryMiddleware
