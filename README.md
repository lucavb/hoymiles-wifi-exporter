# Hoymiles WiFi Exporter

Prometheus exporter for Hoymiles WiFi inverters using [hoymiles-wifi](https://github.com/suaveolent/hoymiles-wifi).

## Installation

### Using uv

```bash
uv sync
uv run hoymiles-wifi-exporter
```

### Using Docker

```bash
docker run -d \
  --name hoymiles-exporter \
  -p 9099:9099 \
  -e DTU_HOST=192.168.1.100 \
  ghcr.io/lucavb/hoymiles-wifi-exporter:latest
```

### Docker Compose

```yaml
services:
  hoymiles-exporter:
    image: ghcr.io/lucavb/hoymiles-wifi-exporter:latest
    ports:
      - "9099:9099"
    environment:
      - DTU_HOST=192.168.1.100
    restart: unless-stopped
```

## Configuration

| Variable | Default | Description |
|----------|---------|-------------|
| `DTU_HOST` | *required* | IP address of the inverter/DTU |
| `METRICS_PORT` | `9099` | Port for Prometheus metrics endpoint |
| `SCRAPE_INTERVAL` | `35` | Seconds to wait between DTU polls (≥35s recommended) |
| `METRICS_MAX_AGE_SECONDS` | `max(150, 3 * SCRAPE_INTERVAL + 45)` | Positive finite maximum age of a successful snapshot in seconds; the default tolerates about two failed polls |
| `STALE_AFTER_FAILURES` | — | Removed: startup fails if set; remove it and migrate to `METRICS_MAX_AGE_SECONDS` |
| `DEBUG` | `false` | Enable debug logging |

### OpenTelemetry tracing (opt-in)

Tracing is **off by default** and nothing is exported unless you opt in. It activates only when an
OTLP endpoint is set via the standard variables:

| Variable | Description |
|----------|-------------|
| `OTEL_EXPORTER_OTLP_ENDPOINT` | OTLP/HTTP base URL, e.g. `http://127.0.0.1:4318` (`/v1/traces` is appended). Enables tracing. |
| `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT` | Traces-specific endpoint (used as-is). Also enables tracing. |
| `OTEL_SDK_DISABLED` | `true` force-disables tracing regardless of any endpoint. |

Other standard variables (`OTEL_EXPORTER_OTLP_HEADERS`, `OTEL_EXPORTER_OTLP_TIMEOUT`,
`OTEL_EXPORTER_OTLP_COMPRESSION`, `OTEL_SERVICE_NAME` (default `hoymiles-wifi-exporter`),
`OTEL_RESOURCE_ATTRIBUTES`) are honored by the SDK.

Only OTLP over HTTP (`http/protobuf`) is supported — point it at Tempo's (or Grafana Alloy's /
an OpenTelemetry Collector's) OTLP/HTTP port **4318**, not the gRPC port 4317. A different
`OTEL_EXPORTER_OTLP_PROTOCOL` is ignored with a warning. Tempo's OTLP receiver must have the `http`
protocol enabled:

```yaml
# tempo.yaml
distributor:
  receivers:
    otlp:
      protocols:
        http:
          endpoint: 0.0.0.0:4318
```

```yaml
# docker-compose
    environment:
      - DTU_HOST=192.168.1.100
      - OTEL_EXPORTER_OTLP_ENDPOINT=http://tempo:4318
```

Each scrape produces a `scrape` span (attribute `dtu.host`, status `ERROR` when the DTU fails to
answer or processing fails) with child spans `dtu.fetch` (a client span carrying `server.address` and `peer.service=hoymiles-dtu`, so Tempo's service graph shows the DTU as a dependency) and `snapshot.publish` (`dtu.inverters`,
`dtu.ports`). While a span is active, log lines gain `trace_id=… span_id=…` for Loki/Tempo
correlation. Failed scrapes also carry the exception as a span event. Example TraceQL: `{ resource.service.name = "hoymiles-wifi-exporter" && status = error }`.

## Metrics

### PV (Solar Panel) Metrics

- `hoymiles_pv_power_watts` - PV power in watts
- `hoymiles_pv_voltage_volts` - PV voltage in volts
- `hoymiles_pv_current_amps` - PV current in amps
- `hoymiles_pv_energy_total_wh` - Total PV energy in watt-hours
- `hoymiles_pv_energy_daily_wh` - Daily PV energy in watt-hours

### Grid Metrics

- `hoymiles_grid_voltage_volts` - Grid voltage in volts
- `hoymiles_grid_frequency_hz` - Grid frequency in Hz
- `hoymiles_grid_power_watts` - Grid power in watts
- `hoymiles_grid_reactive_power_var` - Grid reactive power in var
- `hoymiles_grid_current_amps` - Grid current in amps

### Inverter Metrics

- `hoymiles_inverter_power_factor` - Power factor
- `hoymiles_inverter_temperature_celsius` - Temperature in celsius
- `hoymiles_inverter_link_status_raw` - Raw link status code reported by the DTU; values are not interpreted
- `hoymiles_inverter_operating_status` - Deprecated alias for `hoymiles_inverter_link_status_raw` (same labels and values)
- `hoymiles_inverter_info` - Inverter information labels

### DTU Metrics

- `hoymiles_dtu_up` - 1 after a validated collection, 0 before the first success, after a failed collection, or when the latest snapshot expires. It is not the Prometheus endpoint's `up` metric and does not prove the device is currently reachable.
- `hoymiles_dtu_last_success_timestamp_seconds` - Exporter host Unix time of the last successfully validated and published collection; absent until the first success and retained after failure or expiry.
- `hoymiles_dtu_timestamp_raw` - Uninterpreted DTU timestamp from the latest fresh response; neither an age nor a known Unix timestamp or uptime.

### Freshness and migration

The background poller fetches once per cycle and waits `SCRAPE_INTERVAL` after each fetch; HTTP scrapes never poll the DTU. A successful collection requires a nonempty, processable response with at least one inverter or port reading, no completely empty PV or grid entries, and no duplicate port labels. A partial response is valid: series for omitted inverters and ports disappear immediately. Protobuf scalar fields have implicit presence: a scalar zero cannot be distinguished from an omitted scalar inside an existing reading and is exported as zero, including link status and energy. An entry whose known scalar fields are all default-valued cannot be distinguished from an empty entry and is rejected.

**Upstream limitation:** `hoymiles-wifi` 0.7.4 may return a partial merged response after a later page fails. The exporter cannot reliably detect every missing page from that merged response; it may mark that collection successful and omit missing series. Collection health therefore does not guarantee pagination completeness. Do not infer missing port values to be zero.

A failed collection changes `hoymiles_dtu_up` to 0 but leaves the last successful snapshot available until its age reaches `METRICS_MAX_AGE_SECONDS`, measured with the exporter's monotonic clock. At that boundary, all device readings, including both energy gauges, the raw timestamp and info, are absent rather than forced to zero. This expiry is evaluated by the HTTP collector even if the poller hangs. Last-success time and DTU health remain available; a later successful collection replaces the snapshot atomically. Energy values are device-reported gauges, not exporter counters: they are retained unchanged only while their snapshot is fresh, and are never fabricated or permanently retained after expiry. Prometheus may mark disappearing series stale according to its own scrape behavior.

**Breaking migration:** `hoymiles_dtu_data_age_seconds` was removed because the DTU timestamp has unverified semantics. Replace age alerts with `time() - hoymiles_dtu_last_success_timestamp_seconds` to measure time since the exporter last collected successfully (subject to host clock skew); this is not the age of the actual device measurement. Use Prometheus `up` to check endpoint availability, and `hoymiles_dtu_up` for collection health. Remove `STALE_AFTER_FAILURES`, including when it was set to `0`: it is not convertible exactly to elapsed time and now causes a clear startup error, even if the new setting is also present. Set a positive `METRICS_MAX_AGE_SECONDS` explicitly if the default is unsuitable; choose a value comfortably above the poll interval plus the expected DTU request duration.

**Device series now disappear.** Previously instant readings were set to 0 after repeated failures, while both energy gauges, `hoymiles_inverter_info` and the DTU timestamp were retained indefinitely. After `METRICS_MAX_AGE_SECONDS` without a successful collection, all of them are now absent. DTUs built into an inverter go offline every night, so expect these series to be absent overnight: instant-query panels show no data, `group_left` joins on `hoymiles_inverter_info` stop matching, and `absent()`/`== 0` rules change behaviour. `increase()` over a range that spans the gap keeps working. To bridge the gap in a panel or join:

```promql
last_over_time(hoymiles_pv_energy_total_wh[1d])
last_over_time(hoymiles_inverter_info[7d])
```

Do not turn absent power series back into zeros unless you accept presenting a missing measurement as a real reading.

For the example job below, this detects reachable exporter targets with no last-success series (e.g. before their first successful collection):

```promql
(up{job="hoymiles"} == 1)
unless on(job, instance)
hoymiles_dtu_last_success_timestamp_seconds{job="hoymiles"}
```

The `job` and `instance` labels must consistently and uniquely identify targets across both series; include other distinguishing labels (such as `cluster`) if needed. Relabeling or filtering can also cause the series to be absent. Alert separately on `up == 0`; a target removed from discovery needs separate expected-target monitoring.

Expiry does not cancel or restart a stuck DTU poll, and shutdown may wait for that poll to complete. Monitor prolonged collection failures separately; do not restart unconditionally when the DTU may be normally unavailable at night.

## Prometheus Configuration

```yaml
scrape_configs:
  - job_name: 'hoymiles'
    static_configs:
      - targets: ['localhost:9099']
    scrape_interval: 35s
```

## Supported Devices

Tested with HMS-800W-2T. Should work with other Hoymiles WiFi inverters and DTUs supported by [hoymiles-wifi](https://github.com/suaveolent/hoymiles-wifi#supported-devices).

## Notes

The scrape interval is set to 35 seconds by default. According to the hoymiles-wifi documentation, intervals below ~32 seconds may disable cloud functionality. Setting to 1-2 seconds may disrupt app connections.

## Development

```bash
uv sync --dev
uv run ruff check .
uv run ruff format .
uv run pyright
```

## License

MIT
