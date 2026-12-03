"""Opt-in OpenTelemetry tracing.

Tracing is DISABLED by default. It activates only when an OTLP endpoint is supplied through the
standard ``OTEL_EXPORTER_OTLP_ENDPOINT`` / ``OTEL_EXPORTER_OTLP_TRACES_ENDPOINT`` variables — the
gate is the opt-in, so nothing is ever exported to a default localhost by accident.
``OTEL_SDK_DISABLED=true`` force-disables tracing regardless of endpoint configuration.

Everything else (``OTEL_EXPORTER_OTLP_HEADERS``/``TIMEOUT``/``COMPRESSION``/``PROTOCOL``,
``OTEL_SERVICE_NAME``, ``OTEL_RESOURCE_ATTRIBUTES``) is honored natively by the SDK.

Spans are created through the OpenTelemetry API only, so they are no-ops while tracing is off.
When a span is active, log lines gain ``trace_id``/``span_id`` fields.
"""

import logging
import os
import time
from collections.abc import Callable

from opentelemetry import trace

_ENDPOINT_VARS = ("OTEL_EXPORTER_OTLP_ENDPOINT", "OTEL_EXPORTER_OTLP_TRACES_ENDPOINT")
_DEFAULT_SERVICE_NAME = "hoymiles-wifi-exporter"
_ERROR_LOG_INTERVAL = 30.0

logger = logging.getLogger(__name__)


def tracing_enabled() -> bool:
    if os.environ.get("OTEL_SDK_DISABLED", "").lower() == "true":
        return False
    return any(os.environ.get(name) for name in _ENDPOINT_VARS)


def setup_tracing(version: str) -> Callable[[], None]:
    """Install the global tracer provider when opted in; return a shutdown callable.

    The returned callable is always safe to call, so callers can use it unconditionally.
    """
    if not tracing_enabled():
        return lambda: None

    protocol = os.environ.get("OTEL_EXPORTER_OTLP_TRACES_PROTOCOL") or os.environ.get(
        "OTEL_EXPORTER_OTLP_PROTOCOL", ""
    )
    if protocol and protocol != "http/protobuf":
        logger.warning(
            "OTLP protocol %r is not supported, only http/protobuf is; using http/protobuf",
            protocol,
        )

    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.sdk.resources import SERVICE_NAME, SERVICE_VERSION, Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor

    # Resource.create lets OTEL_SERVICE_NAME / OTEL_RESOURCE_ATTRIBUTES override these defaults.
    resource = Resource.create(
        {SERVICE_NAME: _DEFAULT_SERVICE_NAME, SERVICE_VERSION: version},
    )
    provider = TracerProvider(resource=resource)
    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    trace.set_tracer_provider(provider)

    # A dead collector must not flood the log with export failures.
    logging.getLogger("opentelemetry").addFilter(_Throttle(_ERROR_LOG_INTERVAL))

    logger.info("OpenTelemetry tracing enabled")
    return provider.shutdown


class _Throttle(logging.Filter):
    """Let opentelemetry-internal WARNING+ records through at most once per interval."""

    def __init__(self, interval: float) -> None:
        super().__init__()
        self._interval = interval
        self._last: float | None = None

    def filter(self, record: logging.LogRecord) -> bool:
        if record.levelno < logging.WARNING:
            return True
        now = time.monotonic()
        if self._last is not None and now - self._last < self._interval:
            return False
        self._last = now
        return True


class TraceFormatter(logging.Formatter):
    """Append ``trace_id``/``span_id`` (Grafana/Loki conventions) while a span is active.

    The ids go on the message line itself, so they stay on the first line of multi-line records
    (tracebacks) where log pipelines look for them.
    """

    def formatMessage(self, record: logging.LogRecord) -> str:
        line = super().formatMessage(record)
        ctx = trace.get_current_span().get_span_context()
        if ctx.is_valid:
            line += f" trace_id={ctx.trace_id:032x} span_id={ctx.span_id:016x}"
        return line
