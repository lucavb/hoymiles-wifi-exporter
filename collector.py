import logging

from hoymiles_wifi.dtu import DTU
from opentelemetry import trace
from opentelemetry.trace import SpanKind, Status, StatusCode

from config import STALE_AFTER_FAILURES
from metrics import dtu_up, publish, reset_instant
from snapshot import snapshot_from_response

logger = logging.getLogger(__name__)
tracer = trace.get_tracer(__name__)

_consecutive_failures = 0


async def collect_metrics(dtu: DTU, dtu_host: str) -> None:
    with tracer.start_as_current_span("scrape", attributes={"dtu.host": dtu_host}) as span:
        await _collect(dtu, dtu_host, span)


async def _collect(dtu: DTU, dtu_host: str, span: trace.Span) -> None:
    global _consecutive_failures

    try:
        with tracer.start_as_current_span(
            "dtu.fetch",
            kind=SpanKind.CLIENT,
            attributes={"peer.service": "hoymiles-dtu", "server.address": dtu_host},
        ):
            response = await dtu.async_get_real_data_new()
    except Exception as e:
        span.record_exception(e)
        span.set_status(Status(StatusCode.ERROR, "DTU communication error"))
        _consecutive_failures += 1
        logger.exception(
            "DTU communication error (failure %d/%d): %s",
            _consecutive_failures,
            STALE_AFTER_FAILURES,
            e,
        )
        dtu_up.set(0)
        if STALE_AFTER_FAILURES > 0 and _consecutive_failures == STALE_AFTER_FAILURES:
            logger.info("Resetting instant metrics after %d failures", _consecutive_failures)
            try:
                reset_instant()
            except Exception as reset_error:
                logger.error("Failed to reset instant metrics: %s", reset_error)
        return

    if response is None:
        span.set_status(Status(StatusCode.ERROR, "no response from DTU"))
        _consecutive_failures += 1
        logger.warning(
            "No response from DTU (failure %d/%d)",
            _consecutive_failures,
            STALE_AFTER_FAILURES,
        )
        dtu_up.set(0)
        if STALE_AFTER_FAILURES > 0 and _consecutive_failures == STALE_AFTER_FAILURES:
            logger.info("Resetting instant metrics after %d failures", _consecutive_failures)
            try:
                reset_instant()
            except Exception as reset_error:
                logger.error("Failed to reset instant metrics: %s", reset_error)
        return

    _consecutive_failures = 0
    dtu_up.set(1)

    try:
        with tracer.start_as_current_span("snapshot.publish") as publish_span:
            snapshot = snapshot_from_response(response)
            publish(snapshot, dtu_host)
            publish_span.set_attributes(
                {
                    "dtu.inverters": len(snapshot.inverters),
                    "dtu.ports": len(snapshot.ports),
                }
            )
        logger.info(
            "Collected metrics: %d port(s) from %d inverter(s)",
            len(snapshot.ports),
            len(snapshot.inverters),
        )
    except Exception as e:
        span.record_exception(e)
        span.set_status(Status(StatusCode.ERROR, "error processing metrics data"))
        logger.exception("Error processing metrics data")
