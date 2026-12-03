import logging

from hoymiles_wifi.dtu import DTU
from opentelemetry import trace
from opentelemetry.trace import SpanKind, Status, StatusCode

from metrics import publish, snapshot_collector
from snapshot import snapshot_from_response

logger = logging.getLogger(__name__)
tracer = trace.get_tracer(__name__)


class CollectionError(Exception):
    """An expected failure to obtain a usable DTU response."""


async def collect_metrics(dtu: DTU, dtu_host: str) -> None:
    with tracer.start_as_current_span("scrape", attributes={"dtu.host": dtu_host}) as span:
        await _collect(dtu, dtu_host, span)


async def _collect(dtu: DTU, dtu_host: str, span: trace.Span) -> None:
    try:
        with tracer.start_as_current_span(
            "dtu.fetch",
            kind=SpanKind.CLIENT,
            attributes={"peer.service": "hoymiles-dtu", "server.address": dtu_host},
        ):
            response = await dtu.async_get_real_data_new()
        if response is None:
            raise CollectionError("DTU returned no response")
        if any(not entry.ListFields() for entry in (*response.pv_data, *response.sgs_data)):
            raise CollectionError("DTU returned an empty measurement entry")
        with tracer.start_as_current_span("snapshot.publish") as publish_span:
            snapshot = snapshot_from_response(response)
            if not snapshot.inverters and not snapshot.ports:
                raise CollectionError("DTU returned no inverter or port readings")
            if len({port.port for port in snapshot.ports}) != len(snapshot.ports):
                raise CollectionError("DTU returned duplicate port labels")
            publish(snapshot, dtu_host)
            publish_span.set_attributes(
                {
                    "dtu.inverters": len(snapshot.inverters),
                    "dtu.ports": len(snapshot.ports),
                }
            )
    except CollectionError as error:
        span.record_exception(error)
        span.set_status(Status(StatusCode.ERROR, str(error)))
        snapshot_collector.set_failure()
        logger.warning("DTU collection failed: %s", error)
        return
    except Exception as error:
        span.record_exception(error)
        span.set_status(Status(StatusCode.ERROR, "DTU collection failed unexpectedly"))
        snapshot_collector.set_failure()
        logger.exception("DTU collection failed unexpectedly")
        return

    logger.info(
        "Collected metrics: %d port(s) from %d inverter(s)",
        len(snapshot.ports),
        len(snapshot.inverters),
    )
