import asyncio
import os
import subprocess
import sys

from hoymiles_wifi.protobuf import RealDataNew_pb2
from prometheus_client import REGISTRY, generate_latest
from test_metrics import _make_response

from collector import collect_metrics
from metrics import publish, snapshot_collector
from snapshot import snapshot_from_response


class FakeDtu:
    def __init__(self, response):
        self.response = response

    async def async_get_real_data_new(self):
        return self.response


def test_duplicate_port_labels_are_rejected_before_publish(monkeypatch) -> None:
    clock = [500.0]
    monkeypatch.setattr("metrics.time.time", lambda: clock[0])
    publish(snapshot_from_response(_make_response()), "testhost")
    clock[0] = 600.0
    response = _make_response()
    response.pv_data.add().CopyFrom(response.pv_data[0])
    asyncio.run(collect_metrics(FakeDtu(response), "testhost"))  # pyright: ignore[reportArgumentType]
    output = generate_latest(REGISTRY)
    assert b"hoymiles_dtu_last_success_timestamp_seconds 500.0" in output
    assert b"hoymiles_dtu_up 0.0" in output


def test_publication_error_does_not_replace_previous_snapshot(monkeypatch) -> None:
    publish(snapshot_from_response(_make_response()), "testhost")
    replacement = _make_response()
    replacement.pv_data[0].power = 9

    def fail_clock():
        raise RuntimeError("clock failed")

    monkeypatch.setattr("metrics.time.time", fail_clock)
    asyncio.run(collect_metrics(FakeDtu(replacement), "testhost"))  # pyright: ignore[reportArgumentType]
    output = generate_latest(REGISTRY)
    assert b'hoymiles_pv_power_watts{port="42_1"} 250.0' in output
    assert b"hoymiles_dtu_up 0.0" in output


def test_empty_response_does_not_advance_last_success(monkeypatch) -> None:
    clock = [500.0]
    monkeypatch.setattr("metrics.time.time", lambda: clock[0])
    publish(snapshot_from_response(_make_response()), "testhost")
    clock[0] = 600.0
    response = RealDataNew_pb2.RealDataNewReqDTO()  # pyright: ignore[reportAttributeAccessIssue]
    asyncio.run(collect_metrics(FakeDtu(response), "testhost"))  # pyright: ignore[reportArgumentType]
    output = generate_latest(REGISTRY)
    assert b"hoymiles_dtu_last_success_timestamp_seconds 500.0" in output
    assert b"hoymiles_dtu_up 0.0" in output


def test_max_age_configuration_is_applied() -> None:
    env = dict(os.environ, METRICS_MAX_AGE_SECONDS="180")
    env.pop("STALE_AFTER_FAILURES", None)
    result = subprocess.check_output(
        [sys.executable, "-c", "import metrics; print(metrics.snapshot_collector.max_age)"],
        env=env,
        text=True,
    )
    assert float(result.strip()) == 180


def test_legacy_failure_setting_requires_explicit_migration() -> None:
    env = dict(os.environ, STALE_AFTER_FAILURES="3")
    env.pop("METRICS_MAX_AGE_SECONDS", None)
    result = subprocess.run(
        [sys.executable, "-c", "import config"], env=env, capture_output=True, text=True
    )
    assert result.returncode != 0
    assert "STALE_AFTER_FAILURES" in result.stderr
    assert "METRICS_MAX_AGE_SECONDS" in result.stderr


def test_before_first_success_has_no_timestamp() -> None:
    result = subprocess.check_output(
        [
            sys.executable,
            "-c",
            "import metrics; from prometheus_client import generate_latest; "
            "print(generate_latest().decode())",
        ]
    )
    assert b"hoymiles_dtu_last_success_timestamp_seconds " not in result


def test_stale_transition_is_logged_only_once(monkeypatch, caplog) -> None:
    from metrics import SnapshotCollector

    clock = [100.0]
    monkeypatch.setattr("metrics.time.monotonic", lambda: clock[0])
    collector = SnapshotCollector(max_age=5)
    collector.publish(snapshot_from_response(_make_response()), "testhost")
    clock[0] = 105.0
    with caplog.at_level("INFO", logger="metrics"):
        list(collector.collect())
        list(collector.collect())
    assert sum("stale" in record.message.lower() for record in caplog.records) == 1


def test_snapshot_expires_without_another_poll(monkeypatch) -> None:
    clock = [100.0]
    monkeypatch.setattr("metrics.time.monotonic", lambda: clock[0])
    monkeypatch.setattr("metrics.time.time", lambda: 500.0)
    publish(snapshot_from_response(_make_response()), "testhost")
    assert b'hoymiles_pv_power_watts{port="42_1"} 250.0' in generate_latest(REGISTRY)
    clock[0] += snapshot_collector.max_age
    output = generate_latest(REGISTRY)
    assert b'hoymiles_pv_power_watts{port="42_1"}' not in output
    assert b'hoymiles_pv_energy_total_wh{port="42_1"}' not in output
    assert b"hoymiles_dtu_up 0.0" in output
    assert b"hoymiles_dtu_last_success_timestamp_seconds 500.0" in output


def test_raw_link_status_and_legacy_alias_match_unknown_value() -> None:
    response = _make_response()
    response.sgs_data[0].link_status = 37
    publish(snapshot_from_response(response), "testhost")
    output = generate_latest(REGISTRY)
    assert b'hoymiles_inverter_link_status_raw{inverter="1001"} 37.0' in output
    assert b'hoymiles_inverter_operating_status{inverter="1001"} 37.0' in output


def test_collection_time_is_host_time_not_device_age(monkeypatch) -> None:
    monkeypatch.setattr("metrics.time.time", lambda: 1_000_000.0)
    response = _make_response()
    response.timestamp = 12
    publish(snapshot_from_response(response), "testhost")
    output = generate_latest(REGISTRY)
    assert b"hoymiles_dtu_data_age_seconds" not in output
    assert b"hoymiles_dtu_last_success_timestamp_seconds 1e+06" in output
    assert b"hoymiles_dtu_timestamp_raw 12.0" in output
