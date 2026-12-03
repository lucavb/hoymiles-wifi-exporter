# Hoymiles WiFi Exporter

Polls a Hoymiles DTU over the local network and exposes solar metrics to Prometheus. This glossary is the shared language for that domain.

## Language

**DTU**:
The Hoymiles data transfer unit — the dongle that talks to the inverters over powerline/wireless and is the exporter's only source of readings.
_Avoid_: gateway, dongle, "the device"

**Inverter**:
A Hoymiles micro-inverter, identified by its serial number. Produces one grid reading per scrape.
_Avoid_: device, module, MI

**Port**:
A PV string input on an inverter, identified as `{inverter_serial}_{port_number}`. Produces one PV reading per scrape.
_Avoid_: channel, string, input

**Grid reading**:
The AC-side measurements of one inverter: voltage, frequency, active and reactive power, current, power factor, temperature, and link status.
_Avoid_: sgs_data, grid data

**PV reading**:
The DC-side measurements of one port: power, voltage, current, and the total and daily energies.
_Avoid_: pv_data, panel data

**Link status**:
The raw link status code reported for an inverter. Its value meanings are not verified. Exported as `hoymiles_inverter_link_status_raw` and the deprecated alias `hoymiles_inverter_operating_status`.
_Avoid_: operating status (that is the metric's name, not the domain fact)

**Snapshot**:
All readings taken from one DTU response, frozen. The unit of work between fetching and publishing.
_Avoid_: response, sample, payload

**Scrape**:
One poll cycle of the DTU, at a fixed interval. Not a Prometheus HTTP scrape: those only read the latest snapshot and never poll the DTU.
_Avoid_: request, cycle

## Metric classes

**Instant metric**:
A reading from the latest validated snapshot (power, voltage, current, temperature). Absent after its snapshot expires; a real zero remains a zero.
_Avoid_: live metric

**Cumulative metric**:
A device-reported energy gauge. Retained unchanged through failed collections only while its snapshot is fresh; absent after expiry or when the port disappears. Never synthesized as zero by expiry.
_Avoid_: counter metric

**Staleness threshold**:
The elapsed monotonic time since the last successful validated collection after which its readings are absent. This is not a measure of the age of the actual device measurements.
_Avoid_: failure limit, failure count
