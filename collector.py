import logging

from hoymiles_wifi.dtu import DTU

from metrics import publish, snapshot_collector
from snapshot import snapshot_from_response

logger = logging.getLogger(__name__)


async def collect_metrics(dtu: DTU, dtu_host: str) -> None:
    try:
        response = await dtu.async_get_real_data_new()
        if response is None:
            raise ValueError("DTU returned no response")
        if any(not entry.ListFields() for entry in (*response.pv_data, *response.sgs_data)):
            raise ValueError("DTU returned an empty measurement entry")
        snapshot = snapshot_from_response(response)
        if not snapshot.inverters and not snapshot.ports:
            raise ValueError("DTU returned no inverter or port readings")
        if len({port.port for port in snapshot.ports}) != len(snapshot.ports):
            raise ValueError("DTU returned duplicate port labels")
        publish(snapshot, dtu_host)
    except Exception:
        snapshot_collector.set_failure()
        logger.exception("DTU collection failed")
        return

    logger.info(
        "Collected metrics: %d port(s) from %d inverter(s)",
        len(snapshot.ports),
        len(snapshot.inverters),
    )
