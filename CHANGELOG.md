# Changelog

## 0.7.0 (2026-11-28)

- The HA device is now called **Bresser MQTT Bridge** (`DEVICE_NAME`), with manufacturer `bresser-mqtt-bridge` and a link to the project, so it is not mistaken for the station itself. The relayed station's ID appears as the device serial number. Device identifier and entity IDs are unchanged; a name set in the HA UI is kept.
- `docs/PROTOCOL.md`: full description of the station protocol in both directions, with the confidence of each field.

## 0.6.0 (2026-11-28)

- New sensor **Last Forecast Sync** (timestamp): set when the station received a forecast through the bridge, i.e. the age of the forecast on the display. Topic `<topic>/forecast_sync`, retained.

## 0.5.0 (2026-11-28)

First version that works end to end with a real station (7003220, firmware `C6088A/1.0.1`): data in Home Assistant, forecast and sync icon on the console.

- **Station reached through a local DNS entry** instead of ARP spoofing. No privileged container, no host network, no firewall changes; only port 443 is published.
- **Forecast relay fixed**: answers are sent exactly like the cloud sends them (same headers, chunked framing for `/api/v01/get`). The station silently dropped the forecast when it was re-sent with `Content-Length`.
- **One MQTT topic per value** (`<topic>/<value>`) in addition to the JSON topic. Discovery uses these topics, so missing values no longer cause template warnings in HA; sensors expire after `EXPIRE_AFTER` seconds without data.
- **Home Assistant discovery fixed**: valid device block (`sw_version`), correct device classes and units, `state_class` for statistics.
- POST requests are relayed; failed TLS handshakes are logged; `LOG_LEVEL=DEBUG` shows requests and cloud answers with the station password masked.
- Settings in an untracked `.env` (`.env.example` as template); Python 3.12 base image; test suite (`pytest`) and `docs/TESTING.md`.

Upgrading from 0.3.x: remove the ARP/iptables settings (`ENABLE_ARP`, `TARGET_IP`, `ROUTER_IP`, `INTERFACE`) from `.env`, set up the DNS entry (README), rebuild. Entities keep their IDs.

## 0.3.1 and earlier

ARP-spoofing based interception. Sensor data reached MQTT, but Home Assistant rejected the discovery configs and the station did not accept the relayed forecast.
