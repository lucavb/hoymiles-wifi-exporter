import asyncio
import threading

import pytest
from prometheus_client import CollectorRegistry, generate_latest
from test_freshness import FakeDtu
from test_metrics import _make_response

from collector import collect_metrics
from metrics import SnapshotCollector
from snapshot import snapshot_from_response


def exposition(collector: SnapshotCollector) -> bytes:
    registry = CollectorRegistry()
    registry.register(collector)
    return generate_latest(registry)


def test_partial_response_drops_disappeared_series_and_recovers(monkeypatch) -> None:
    collector = SnapshotCollector(max_age=150)
    clock = [10.0]
    monkeypatch.setattr("metrics.time.monotonic", lambda: clock[0])
    collector.publish(snapshot_from_response(_make_response()), "host")
    response = _make_response()
    del response.pv_data[:]
    collector.publish(snapshot_from_response(response), "host")
    output = exposition(collector)
    assert b'hoymiles_pv_power_watts{port="42_1"}' not in output
    assert b'hoymiles_pv_energy_total_wh{port="42_1"}' not in output
    assert b'hoymiles_grid_power_watts{inverter="1001"} 123.0' in output
    response = _make_response()
    del response.sgs_data[:]
    collector.publish(snapshot_from_response(response), "host")
    output = exposition(collector)
    assert b'hoymiles_grid_power_watts{inverter="1001"}' not in output
    assert b'hoymiles_pv_energy_total_wh{port="42_1"} 12345.0' in output


def test_zero_scalar_readings_are_emitted_not_treated_as_missing() -> None:
    collector = SnapshotCollector()
    response = _make_response()
    response.pv_data[0].ClearField("power")
    response.pv_data[0].ClearField("energy_total")
    response.sgs_data[0].ClearField("link_status")
    collector.publish(snapshot_from_response(response), "host")
    output = exposition(collector)
    assert b'hoymiles_pv_power_watts{port="42_1"} 0.0' in output
    assert b'hoymiles_pv_energy_total_wh{port="42_1"} 0.0' in output
    assert b'hoymiles_inverter_link_status_raw{inverter="1001"} 0.0' in output


def test_real_zero_can_recover_after_expiry(monkeypatch) -> None:
    clock = [10.0]
    monkeypatch.setattr("metrics.time.monotonic", lambda: clock[0])
    collector = SnapshotCollector(max_age=5)
    response = _make_response()
    collector.publish(snapshot_from_response(response), "host")
    clock[0] = 15.0
    assert b'hoymiles_pv_power_watts{port="42_1"}' not in exposition(collector)
    response.pv_data[0].power = 0
    collector.publish(snapshot_from_response(response), "host")
    assert b'hoymiles_pv_power_watts{port="42_1"} 0.0' in exposition(collector)
    assert b"hoymiles_dtu_up 1.0" in exposition(collector)


@pytest.mark.parametrize("entry_field", ["pv_data", "sgs_data"])
def test_empty_measurement_entry_does_not_advance_success(monkeypatch, entry_field) -> None:
    from hoymiles_wifi.protobuf import RealDataNew_pb2

    import collector as collection

    collector = SnapshotCollector()
    monkeypatch.setattr(collection, "publish", collector.publish)
    monkeypatch.setattr(collection, "snapshot_collector", collector)
    clock = [100.0]
    monkeypatch.setattr("metrics.time.time", lambda: clock[0])
    collector.publish(snapshot_from_response(_make_response()), "host")
    clock[0] = 200.0
    response = RealDataNew_pb2.RealDataNewReqDTO()  # pyright: ignore[reportAttributeAccessIssue]
    getattr(response, entry_field).add()

    asyncio.run(collect_metrics(FakeDtu(response), "host"))  # pyright: ignore[reportArgumentType]

    output = exposition(collector)
    assert b"hoymiles_dtu_last_success_timestamp_seconds 100.0" in output
    assert b"hoymiles_dtu_up 0.0" in output
    assert b'hoymiles_pv_power_watts{port="0_0"}' not in output
    assert b'hoymiles_grid_power_watts{inverter="0"}' not in output


def test_zero_port_and_zero_measurements_are_published(monkeypatch) -> None:
    import collector as collection

    collector = SnapshotCollector()
    monkeypatch.setattr(collection, "publish", collector.publish)
    monkeypatch.setattr(collection, "snapshot_collector", collector)
    response = _make_response()
    response.pv_data[0].port_number = 0
    response.pv_data[0].power = 0
    response.pv_data[0].energy_total = 0

    asyncio.run(collect_metrics(FakeDtu(response), "host"))  # pyright: ignore[reportArgumentType]

    output = exposition(collector)
    assert b"hoymiles_dtu_up 1.0" in output
    assert b'hoymiles_pv_power_watts{port="42_0"} 0.0' in output
    assert b'hoymiles_pv_energy_total_wh{port="42_0"} 0.0' in output


@pytest.mark.parametrize("response", [None, object()])
def test_bad_responses_do_not_advance_success(monkeypatch, response) -> None:
    import collector as collection

    collector = SnapshotCollector()
    monkeypatch.setattr(collection, "publish", collector.publish)
    monkeypatch.setattr(collection, "snapshot_collector", collector)
    clock = [100.0]
    monkeypatch.setattr("metrics.time.time", lambda: clock[0])
    collector.publish(snapshot_from_response(_make_response()), "host")
    clock[0] = 200.0
    asyncio.run(collect_metrics(FakeDtu(response), "host"))  # pyright: ignore[reportArgumentType]
    output = exposition(collector)
    assert b"hoymiles_dtu_last_success_timestamp_seconds 100.0" in output
    assert b"hoymiles_dtu_up 0.0" in output
    assert b'hoymiles_pv_energy_total_wh{port="42_1"} 12345.0' in output


def test_poll_exception_then_recovery(monkeypatch) -> None:
    import collector as collection

    collector = SnapshotCollector()
    monkeypatch.setattr(collection, "publish", collector.publish)
    monkeypatch.setattr(collection, "snapshot_collector", collector)

    class FailingDtu:
        async def async_get_real_data_new(self):
            raise OSError("offline")

    asyncio.run(collect_metrics(FailingDtu(), "host"))  # pyright: ignore[reportArgumentType]
    assert b"hoymiles_dtu_up 0.0" in exposition(collector)
    assert b"hoymiles_dtu_last_success_timestamp_seconds" not in exposition(collector)
    asyncio.run(collect_metrics(FakeDtu(_make_response()), "host"))  # pyright: ignore[reportArgumentType]
    assert b"hoymiles_dtu_up 1.0" in exposition(collector)
    assert b"hoymiles_dtu_last_success_timestamp_seconds" in exposition(collector)


def test_concurrent_scrapes_are_atomic() -> None:
    collector = SnapshotCollector()
    a = _make_response()
    b = _make_response()
    b.pv_data[0].power = 100
    b.pv_data[0].energy_total = 50
    snapshots = [snapshot_from_response(a), snapshot_from_response(b)]
    collector.publish(snapshots[0], "host")
    barrier = threading.Barrier(2)

    def writer():
        barrier.wait()
        for i in range(2000):
            collector.publish(snapshots[i % 2], "host")

    thread = threading.Thread(target=writer)
    thread.start()
    barrier.wait()
    try:
        for _ in range(500):
            output = exposition(collector)
            if b'hoymiles_pv_power_watts{port="42_1"} 250.0' in output:
                assert b'hoymiles_pv_energy_total_wh{port="42_1"} 12345.0' in output
            else:
                assert b'hoymiles_pv_power_watts{port="42_1"} 10.0' in output
                assert b'hoymiles_pv_energy_total_wh{port="42_1"} 50.0' in output
    finally:
        thread.join()
