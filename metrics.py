"""Atomically expose the latest DTU snapshot without polling during scrapes."""

import logging
import threading
import time

from prometheus_client import REGISTRY
from prometheus_client.core import GaugeMetricFamily, InfoMetricFamily

from config import METRICS_MAX_AGE_SECONDS
from snapshot import DtuSnapshot

logger = logging.getLogger(__name__)

_PORT_METRICS = (
    ("hoymiles_pv_power_watts", "PV power in watts", "power_watts"),
    ("hoymiles_pv_voltage_volts", "PV voltage in volts", "voltage_volts"),
    ("hoymiles_pv_current_amps", "PV current in amps", "current_amps"),
    ("hoymiles_pv_energy_total_wh", "Total PV energy in watt-hours", "energy_total_wh"),
    ("hoymiles_pv_energy_daily_wh", "Daily PV energy in watt-hours", "energy_daily_wh"),
)
_GRID_METRICS = (
    ("hoymiles_grid_voltage_volts", "Grid voltage in volts", "voltage_volts"),
    ("hoymiles_grid_frequency_hz", "Grid frequency in Hz", "frequency_hz"),
    ("hoymiles_grid_power_watts", "Grid power in watts", "power_watts"),
    ("hoymiles_grid_reactive_power_var", "Grid reactive power in var", "reactive_power_var"),
    ("hoymiles_grid_current_amps", "Grid current in amps", "current_amps"),
    ("hoymiles_inverter_power_factor", "Inverter power factor", "power_factor"),
    (
        "hoymiles_inverter_temperature_celsius",
        "Inverter temperature in celsius",
        "temperature_celsius",
    ),
    (
        "hoymiles_inverter_operating_status",
        "Deprecated alias for raw inverter link status",
        "link_status",
    ),
    ("hoymiles_inverter_link_status_raw", "Raw inverter link status code", "link_status"),
)


class SnapshotCollector:
    def __init__(self, max_age: float = 150) -> None:
        self._lock = threading.Lock()
        self._snapshot: DtuSnapshot | None = None
        self._host = ""
        self._last_success: float | None = None
        self._success_monotonic: float | None = None
        self._up = 0
        self._stale_logged = False
        self.max_age = max_age

    def publish(self, snapshot: DtuSnapshot, host: str) -> None:
        with self._lock:
            success = time.time()
            monotonic = time.monotonic()
            self._snapshot = snapshot
            self._host = host
            self._last_success = success
            self._success_monotonic = monotonic
            self._up = 1
            self._stale_logged = False

    def set_failure(self) -> None:
        with self._lock:
            self._up = 0

    def describe(self):
        """Declare every family up front; collect() omits most until a snapshot exists."""
        for name in (
            "hoymiles_dtu_up",
            "hoymiles_dtu_last_success_timestamp_seconds",
            "hoymiles_dtu_timestamp_raw",
        ):
            yield GaugeMetricFamily(name, "")
        yield InfoMetricFamily("hoymiles_inverter", "")
        for name, description, _ in (*_PORT_METRICS, *_GRID_METRICS):
            yield GaugeMetricFamily(name, description)

    def collect(self):
        with self._lock:
            snapshot = self._snapshot
            host = self._host
            success = self._last_success
            age_start = self._success_monotonic
            up = self._up
            expired = age_start is not None and time.monotonic() - age_start >= self.max_age
            log_expiry = expired and not self._stale_logged
            if log_expiry:
                self._stale_logged = True
        if log_expiry:
            logger.info("DTU snapshot stale; suppressing measurements")
        yield GaugeMetricFamily(
            "hoymiles_dtu_up",
            "1 if the latest DTU collection succeeded and its snapshot is fresh, else 0",
            value=0 if expired else up,
        )
        if success is not None:
            yield GaugeMetricFamily(
                "hoymiles_dtu_last_success_timestamp_seconds",
                "Unix time of last successful collection",
                value=success,
            )
        if snapshot is None or expired:
            return
        yield GaugeMetricFamily(
            "hoymiles_dtu_timestamp_raw",
            "Uninterpreted DTU timestamp",
            value=snapshot.dtu.timestamp,
        )
        info = InfoMetricFamily("hoymiles_inverter", "Inverter information")
        info.add_metric(
            [],
            {
                "dtu_serial": snapshot.dtu.serial,
                "dtu_sw_version": str(snapshot.dtu.firmware_version),
                "host": host,
            },
        )
        yield info
        for name, description, attr in _PORT_METRICS:
            family = GaugeMetricFamily(name, description, labels=["port"])
            for reading in snapshot.ports:
                family.add_metric([reading.port], getattr(reading, attr))
            yield family
        for name, description, attr in _GRID_METRICS:
            family = GaugeMetricFamily(name, description, labels=["inverter"])
            for reading in snapshot.inverters:
                family.add_metric([reading.inverter], getattr(reading, attr))
            yield family


snapshot_collector = SnapshotCollector(METRICS_MAX_AGE_SECONDS)
REGISTRY.register(snapshot_collector)


def publish(snapshot: DtuSnapshot, dtu_host: str) -> None:
    snapshot_collector.publish(snapshot, dtu_host)
