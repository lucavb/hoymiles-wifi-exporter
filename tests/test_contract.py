import asyncio
import os
import subprocess
import sys

import pytest
from prometheus_client import REGISTRY, generate_latest
from test_freshness import FakeDtu
from test_metrics import _make_response
from test_transitions import exposition

import collector as collection
from collector import collect_metrics
from metrics import SnapshotCollector
from snapshot import snapshot_from_response

_CONFIG_VARS = ("SCRAPE_INTERVAL", "METRICS_MAX_AGE_SECONDS", "STALE_AFTER_FAILURES")


def _import_config(**overrides):
    env = {k: v for k, v in os.environ.items() if k not in _CONFIG_VARS}
    env.update(overrides)
    return subprocess.run(
        [sys.executable, "-c", "import config; print(config.METRICS_MAX_AGE_SECONDS)"],
        env=env,
        capture_output=True,
        text=True,
    )


@pytest.mark.parametrize(
    ("overrides", "expected"), [({}, 150.0), ({"SCRAPE_INTERVAL": "200"}, 645.0)]
)
def test_default_max_age_tracks_scrape_interval(overrides, expected) -> None:
    result = _import_config(**overrides)
    assert result.returncode == 0, result.stderr
    assert float(result.stdout) == expected


@pytest.mark.parametrize(
    "overrides",
    [
        {"STALE_AFTER_FAILURES": "0"},
        {"STALE_AFTER_FAILURES": "3", "METRICS_MAX_AGE_SECONDS": "180"},
        {"METRICS_MAX_AGE_SECONDS": "0"},
        {"METRICS_MAX_AGE_SECONDS": "-1"},
        {"METRICS_MAX_AGE_SECONDS": "inf"},
        {"METRICS_MAX_AGE_SECONDS": "nan"},
    ],
)
def test_invalid_freshness_config_fails_startup(overrides) -> None:
    assert _import_config(**overrides).returncode != 0


@pytest.fixture
def isolated(monkeypatch):
    c = SnapshotCollector()
    monkeypatch.setattr(collection, "publish", c.publish)
    monkeypatch.setattr(collection, "snapshot_collector", c)
    return c


def test_one_empty_entry_among_valid_ones_is_rejected(isolated) -> None:
    response = _make_response()
    response.pv_data.add()
    asyncio.run(collect_metrics(FakeDtu(response), "host"))  # pyright: ignore[reportArgumentType]
    assert b"hoymiles_dtu_up 0.0" in exposition(isolated)


@pytest.mark.parametrize("dropped", ["pv_data", "sgs_data"])
def test_partial_response_is_a_successful_collection(isolated, dropped) -> None:
    response = _make_response()
    del getattr(response, dropped)[:]
    asyncio.run(collect_metrics(FakeDtu(response), "host"))  # pyright: ignore[reportArgumentType]
    assert b"hoymiles_dtu_up 1.0" in exposition(isolated)


def test_expiry_removes_every_device_series(monkeypatch) -> None:
    clock = [10.0]
    monkeypatch.setattr("metrics.time.monotonic", lambda: clock[0])
    c = SnapshotCollector(max_age=5)
    c.publish(snapshot_from_response(_make_response()), "host")
    clock[0] = 15.0
    names = {s.name for family in c.collect() for s in family.samples}
    assert names == {"hoymiles_dtu_up", "hoymiles_dtu_last_success_timestamp_seconds"}


def test_up_is_zero_before_first_success() -> None:
    assert b"hoymiles_dtu_up 0.0" in exposition(SnapshotCollector())


def test_scrape_renders_one_snapshot_even_if_publish_lands_mid_scrape() -> None:
    c = SnapshotCollector()
    c.publish(snapshot_from_response(_make_response()), "old")
    replacement = _make_response()
    replacement.pv_data[0].serial_number = 99
    replacement.sgs_data[0].serial_number = 2002
    scrape = c.collect()
    families = [next(scrape) for _ in range(3)]  # up, last_success, raw ts
    c.publish(snapshot_from_response(replacement), "new")
    families += list(scrape)
    labels = {v for f in families for s in f.samples for v in s.labels.values()}
    assert labels.isdisjoint({"new", "99_1", "2002"})


def test_unreachable_dtu_logs_a_one_line_warning(isolated, caplog) -> None:
    with caplog.at_level("WARNING", logger="collector"):
        asyncio.run(collect_metrics(FakeDtu(None), "host"))  # pyright: ignore[reportArgumentType]
    records = [r for r in caplog.records if r.name == "collector"]
    assert [r.levelname for r in records] == ["WARNING"]
    assert records[0].exc_info is None
    assert b"hoymiles_dtu_up 0.0" in exposition(isolated)


def test_unexpected_error_keeps_its_traceback(isolated, caplog) -> None:
    class Boom:
        async def async_get_real_data_new(self):
            raise RuntimeError("boom")

    with caplog.at_level("ERROR", logger="collector"):
        asyncio.run(collect_metrics(Boom(), "host"))  # pyright: ignore[reportArgumentType]
    assert caplog.records[-1].exc_info is not None
    assert b"hoymiles_dtu_up 0.0" in exposition(isolated)


def test_name_filtered_scrape_returns_device_series() -> None:
    from metrics import publish

    publish(snapshot_from_response(_make_response()), "testhost")
    power = generate_latest(REGISTRY.restricted_registry(["hoymiles_pv_power_watts"]))
    assert b'hoymiles_pv_power_watts{port="42_1"} 250.0' in power
    info = generate_latest(REGISTRY.restricted_registry(["hoymiles_inverter_info"]))
    assert b"hoymiles_inverter_info{" in info
    last = generate_latest(
        REGISTRY.restricted_registry(["hoymiles_dtu_last_success_timestamp_seconds"])
    )
    assert b"hoymiles_dtu_last_success_timestamp_seconds " in last
