import asyncio
import time
from unittest.mock import AsyncMock

import pytest
from hoymiles_wifi.dtu import DTU
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import SpanKind, StatusCode
from test_metrics import _make_response

import collector

_exporter = InMemorySpanExporter()
_provider = TracerProvider()
_provider.add_span_processor(SimpleSpanProcessor(_exporter))
trace.set_tracer_provider(_provider)


def _dtu(response=None, error: Exception | None = None) -> DTU:
    dtu = AsyncMock(spec=DTU)
    dtu.async_get_real_data_new.return_value = response
    dtu.async_get_real_data_new.side_effect = error
    return dtu


@pytest.fixture(autouse=True)
def reset():
    _exporter.clear()


def _spans():
    return {s.name: s for s in _exporter.get_finished_spans()}


def test_successful_scrape_traces_fetch_and_publish():
    response = _make_response()
    response.timestamp = int(time.time())
    asyncio.run(collector.collect_metrics(_dtu(response), "10.0.0.1"))

    spans = _spans()
    assert set(spans) == {"scrape", "dtu.fetch", "snapshot.publish"}
    root = spans["scrape"]
    assert root.context is not None
    root_span_id = root.context.span_id
    assert root.attributes is not None
    assert root.attributes["dtu.host"] == "10.0.0.1"
    assert root.status.status_code is StatusCode.UNSET
    for child in ("dtu.fetch", "snapshot.publish"):
        parent = spans[child].parent
        assert parent is not None
        assert parent.span_id == root_span_id
    fetch = spans["dtu.fetch"]
    assert fetch.kind is SpanKind.CLIENT
    assert fetch.attributes is not None
    assert fetch.attributes["server.address"] == "10.0.0.1"
    publish_attributes = spans["snapshot.publish"].attributes
    assert publish_attributes is not None
    assert publish_attributes["dtu.ports"] == 1


def test_failed_fetch_marks_scrape_as_error():
    asyncio.run(collector.collect_metrics(_dtu(error=RuntimeError("boom")), "10.0.0.1"))

    spans = _spans()
    assert spans["scrape"].status.status_code is StatusCode.ERROR
    assert "snapshot.publish" not in spans
    assert [e.name for e in spans["scrape"].events] == ["exception"]


def test_unusable_response_marks_scrape_as_error_without_publishing():
    asyncio.run(collector.collect_metrics(_dtu(None), "10.0.0.1"))

    spans = _spans()
    assert set(spans) == {"scrape", "dtu.fetch"}
    assert spans["scrape"].status.status_code is StatusCode.ERROR
    assert [e.name for e in spans["scrape"].events] == ["exception"]
