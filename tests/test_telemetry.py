import logging
import sys

import pytest
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider

from telemetry import TraceFormatter, _Throttle, setup_tracing, tracing_enabled

_VARS = (
    "OTEL_SDK_DISABLED",
    "OTEL_EXPORTER_OTLP_ENDPOINT",
    "OTEL_EXPORTER_OTLP_TRACES_ENDPOINT",
)


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for name in _VARS:
        monkeypatch.delenv(name, raising=False)


def test_disabled_by_default():
    assert not tracing_enabled()
    setup_tracing("1.0.0")()


@pytest.mark.parametrize(
    "name", ["OTEL_EXPORTER_OTLP_ENDPOINT", "OTEL_EXPORTER_OTLP_TRACES_ENDPOINT"]
)
def test_endpoint_opts_in(monkeypatch, name):
    monkeypatch.setenv(name, "http://localhost:4318")
    assert tracing_enabled()


def test_sdk_disabled_overrides_endpoint(monkeypatch):
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://localhost:4318")
    monkeypatch.setenv("OTEL_SDK_DISABLED", "true")
    assert not tracing_enabled()


def test_formatter_adds_trace_ids_only_inside_span():
    formatter = TraceFormatter("%(message)s")
    record = logging.LogRecord("t", logging.INFO, __file__, 1, "hello", None, None)
    assert formatter.format(record) == "hello"

    tracer = TracerProvider().get_tracer("test")
    with tracer.start_as_current_span("s") as span:
        ctx = span.get_span_context()
        line = formatter.format(record)
    assert line == f"hello trace_id={ctx.trace_id:032x} span_id={ctx.span_id:016x}"
    assert not trace.get_current_span().get_span_context().is_valid


def test_throttle_limits_warnings_not_info():
    throttle = _Throttle(interval=3600)
    warn = logging.LogRecord("t", logging.WARNING, __file__, 1, "x", None, None)
    info = logging.LogRecord("t", logging.INFO, __file__, 1, "x", None, None)
    assert throttle.filter(warn)
    assert not throttle.filter(warn)
    assert throttle.filter(info)


def test_formatter_keeps_trace_ids_on_first_line_of_tracebacks():
    formatter = TraceFormatter("%(message)s")
    tracer = TracerProvider().get_tracer("test")
    with tracer.start_as_current_span("s"):
        try:
            raise RuntimeError("boom")
        except RuntimeError:
            record = logging.LogRecord(
                "t", logging.ERROR, __file__, 1, "failed", None, sys.exc_info()
            )
        first, *rest = formatter.format(record).splitlines()
    assert first.startswith("failed trace_id=")
    assert rest[0].startswith("Traceback")


def test_unsupported_protocol_warns(monkeypatch, caplog):
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://localhost:4318")
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_PROTOCOL", "grpc")
    with caplog.at_level(logging.WARNING):
        shutdown = setup_tracing("1.0.0")
    shutdown()
    assert "not supported" in caplog.text
