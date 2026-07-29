"""Tracing and log-correlation unit tests using an in-memory span exporter."""

from pydantic import SecretStr

from studio.core.config import Settings
from studio.core.tracing import (
    add_trace_correlation,
    current_trace_context,
    new_request_id,
    otel_available,
    request_id_var,
    sanitize_request_id,
)


def _settings(**overrides) -> Settings:
    return Settings(
        _env_file=None,
        secret_key=SecretStr("unit-test-tracing-secret"),
        initial_admin_password=SecretStr("unit-test-admin-password"),
        **overrides,
    )


def test_sanitize_request_id_accepts_safe_and_rejects_unsafe():
    assert sanitize_request_id("abc-123_DEF.4") == "abc-123_DEF.4"
    assert sanitize_request_id("  trim-me  ") == "trim-me"
    assert sanitize_request_id(None) is None
    assert sanitize_request_id("") is None
    assert sanitize_request_id("has space") is None
    assert sanitize_request_id("bad\nheader") is None
    assert sanitize_request_id("x" * 129) is None


def test_new_request_id_is_unique_hex():
    a, b = new_request_id(), new_request_id()
    assert a != b
    assert len(a) == 32 and all(c in "0123456789abcdef" for c in a)


def test_add_trace_correlation_injects_request_id():
    token = request_id_var.set("req-123")
    try:
        event = add_trace_correlation(None, "info", {"event": "hello"})
    finally:
        request_id_var.reset(token)
    assert event["request_id"] == "req-123"
    # No active span -> no trace fields.
    assert "trace_id" not in event


def test_correlation_does_not_override_explicit_request_id():
    token = request_id_var.set("ambient")
    try:
        event = add_trace_correlation(None, "info", {"request_id": "explicit"})
    finally:
        request_id_var.reset(token)
    assert event["request_id"] == "explicit"


def test_active_span_is_exported_and_correlates_with_logs():
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
        InMemorySpanExporter,
    )

    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    tracer = provider.get_tracer("test")

    with tracer.start_as_current_span("unit-op"):
        context = current_trace_context()
        # Inside the span, correlation adds matching trace/span ids to a log event.
        event = add_trace_correlation(None, "info", {"event": "work"})

    assert otel_available() is True
    assert context["trace_id"] == event["trace_id"]
    assert context["span_id"] == event["span_id"]

    spans = exporter.get_finished_spans()
    assert len(spans) == 1
    assert spans[0].name == "unit-op"
    exported_trace_id = f"{spans[0].get_span_context().trace_id:032x}"
    assert exported_trace_id == context["trace_id"]


def test_configure_tracing_disabled_returns_false():
    # Fresh module-level flag is process-global; disabled settings must no-op.
    import studio.core.tracing as tracing

    tracing._configured = False
    try:
        assert tracing.configure_tracing(_settings(otel_enabled=False)) is False
    finally:
        tracing._configured = False
