# Bresser Weather Station MQTT Bridge 🌦️

Get the live data of your Bresser Wi-Fi weather station into Home Assistant (or any MQTT consumer), locally and without polling a cloud API, while the station keeps its forecast from the ProWeatherLive cloud.

The bridge sits between the station and `api.proweatherlive.net`. It reads every measurement the station uploads, publishes it to MQTT with Home Assistant auto-discovery, and relays the request to the real cloud, so the console still shows the forecast, time and sync icon.

**Status:** working end to end with the BRESSER 4CAST PRO SF 7-in-1 (**7003220**), firmware `C6088A/1.0.1` (November 2026).

## How it works

```
                      DNS: api.proweatherlive.net -> bridge host (only for the station)
 ┌──────────┐  HTTPS  ┌─────────────────┐  HTTPS  ┌────────────────────────┐
 │ Station  │ ──────► │  bridge (443)   │ ──────► │ api.proweatherlive.net │
 │ (Wi-Fi)  │ ◄────── │                 │ ◄────── │      (real cloud)      │
 └──────────┘ forecast└────────┬────────┘ forecast└────────────────────────┘
                               │ MQTT
                               ▼
                    broker → Home Assistant
```

1. **Local DNS entry**: your DNS server answers `api.proweatherlive.net` with the IP of the bridge host for the station. No ARP spoofing, no firewall rules, no privileged container.
2. **TLS**: the station connects to the bridge on port 443. The bridge uses a self-signed certificate; the station firmware does not validate certificates.
3. **MQTT**: measurements are published as JSON and as one topic per value. Home Assistant picks them up through MQTT discovery.
4. **Relay**: the request goes on to the real cloud and the answer comes back to the station unchanged (same headers, same chunked framing; the station rejects anything else). If the cloud is unreachable, the station gets `success` and the data still reaches MQTT.

## Requirements

- A Linux host in the same network as the station with **Docker** and **Docker Compose**, and **port 443 free**.
- An **MQTT broker** (e.g. Mosquitto). With Home Assistant: the MQTT integration.
- A **local DNS server the station uses** where you can override one host name: AdGuard Home, Pi-hole, OpenWrt/dnsmasq, or your router's local DNS records. "The station uses it" usually means the router hands it out via DHCP.

## Setup

### 1. Get the code and configure

```bash
git clone https://github.com/Baumfaust/bresser-mqtt-bridge.git
cd bresser-mqtt-bridge
cp .env.example .env
nano .env          # MQTT broker, user and password
```

### 2. Start the bridge

```bash
docker compose up -d --build
docker logs -f bresser_mqtt_bridge
```

Expected: `✅ MQTT: Connected successfully`, `📡 HA Discovery: Sensors registered`, `🚀 Bresser Bridge v…: Listening on port 443...`. A self-signed certificate is created in `./certs` on first start.

### 3. Point the station to the bridge (DNS)

Find the station's IP in your router's DHCP list. Then, with `192.168.1.2` = bridge host and `192.168.1.121` = station:

**AdGuard Home** (recommended, can limit the rule to the station): *Filters → Custom filtering rules*

```
||api.proweatherlive.net^$dnsrewrite=192.168.1.2,client=192.168.1.121
```

Check it with the *Check* box on the same page (host `api.proweatherlive.net`, client = station IP → "Rewrite rule is applied"). AdGuard only sees individual clients if they ask it directly; if all queries show the router as client, the router forwards to AdGuard and `client=` cannot match. Then let the router hand out AdGuard as DNS server via DHCP (OpenWrt: `uci add_list dhcp.lan.dhcp_option="6,<adguard-ip>"`, `uci commit dhcp`, `/etc/init.d/dnsmasq restart`).

**Pi-hole**: *Local DNS → DNS Records*: `api.proweatherlive.net` → `192.168.1.2`.

**OpenWrt / dnsmasq**:

```bash
uci add_list dhcp.@dnsmasq[0].address='/api.proweatherlive.net/192.168.1.2'
uci commit dhcp && /etc/init.d/dnsmasq restart
```

Pi-hole and dnsmasq rules apply to all devices in the network. That is fine for the bridge itself: the container uses public DNS servers (`dns:` in `docker-compose.yml`), so its relay always reaches the real cloud.

### 4. Restart the station

Unplug it briefly so it resolves the name again. Within a minute the log shows `Captured data for Station …` and `Relay: GET /api/v01/get -> 200`, and the console shows the sync icon and the forecast.

**To undo**: remove the DNS rule and restart the station. It talks to the cloud directly again.

## Configuration (`.env`)

| Variable | Default | Meaning |
|---|---|---|
| `MQTT_BROKER` | `localhost` | Broker host (from the container: use the host's LAN IP, not `localhost`) |
| `MQTT_PORT` | `1883` | Broker port |
| `MQTT_USER`, `MQTT_PASS` | – | Broker credentials |
| `MQTT_TOPIC` | `bresser` | Base topic |
| `DISCOVERY_PREFIX` | `homeassistant` | HA discovery prefix |
| `EXPIRE_AFTER` | `600` | Seconds without data until HA shows a sensor as unavailable |
| `LOG_LEVEL` | `INFO` | `DEBUG` logs every station request and the cloud's answer (station password masked) |

## MQTT

Every upload (about every 12 s) is published as:

- `<MQTT_TOPIC>`: JSON with all values, e.g. `{"indoor_temp": 22.5, "outdoor_temp": 1.5, "wind_speed": 0.6, …, "station_id": "PWL…"}`
- `<MQTT_TOPIC>/<value>`: one topic per value, e.g. `bresser/outdoor_temp` → `1.5`. Values the station did not send (e.g. outdoor values while the outdoor sensor reconnects after a restart) are not published.
- `<MQTT_TOPIC>/forecast_sync`: time (UTC, ISO 8601) the station last received a forecast through the bridge, retained.

## Home Assistant

The device **Bresser Weather Station** appears automatically with these sensors:

| Sensor | Station field | Unit | Note |
|---|---|---|---|
| Indoor temperature / humidity | `tmi`, `hui` | °C, % | |
| Outdoor temperature / humidity | `tp1tm`, `tp1hu` | °C, % | |
| Pressure (rel / abs) | `relbi`, `absbi` | hPa | |
| Wind speed / gust | `tp1wsp`, `tp1wgu` | m/s | Unit assumed, not yet verified against the console |
| Wind direction | `tp1wdir` | ° | |
| Rain rate / rain daily | `tp1rinrte`, `tp1rindaly` | mm/h, mm | |
| UV index | `tp1uvi` | | |
| Solar radiation | `tp1sod` | W/m² | About lux / 127 compared to a direct 868 MHz receiver |
| Battery status | `tp1bt` | | Raw value, `1` seen with a good battery |
| Last forecast sync | – (set by the bridge) | timestamp | When the station last received a forecast. The cloud builds the forecast on every request, so this is also the age of the forecast on the display. Retained, never expires |

Older firmware names (`temp`, `hum`, `wind`, …) are mapped as well.

## Station protocol (for contributors)

Observed with firmware `C6088A/1.0.1`; the station sends no SNI and does not check the certificate (`TLSv1.2 AES256-SHA256`).

| Request | Interval | Cloud answer |
|---|---|---|
| `GET /api/v01/set?wsid=…&wspw=…&tmi=…&tp1tm=…` (all measurements) | ~12 s | `OK` with `content-length` |
| `GET /api/v01/get?wsid=…&wspw=…` (forecast) | at start, then periodically | `key=value&…` with `transfer-encoding: chunked`: current weather, 7 days (`wiconcd1…7` icon, `temmaxcd`/`temmincd`, `rinche` rain chance), sun/moon, local time |

The station only accepts the forecast with the original chunked framing. A response re-sent with `Content-Length` is silently dropped: no forecast, no sync icon, and the station retries `/get` every 30 s.

## Troubleshooting

- **No requests in the log**: check in the DNS server's query log that the station asks it and gets the bridge's IP for `api.proweatherlive.net`. Restart the station afterwards.
- **Data arrives, but no forecast / no sync icon**: run with `LOG_LEVEL=DEBUG` and check that `/api/v01/get` gets `-> 200`. Open an issue with the log (the station password is masked, but the station ID is visible).
- **`TLS handshake with … failed: … BAD_RECORD_MAC`** now and then: the station retries immediately and succeeds; no data is lost.
- **Port 443 in use**: the station always connects to 443, so the service using it must move.

## Security

- The station sends its ProWeatherLive ID and password in every request. The bridge forwards them to the real cloud exactly like the station would; it does not store them. Logs mask the password.
- The certificate is self-signed and only used towards the station. Run the bridge in your local network only.

## Development

```bash
python -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest -v
```

[docs/TESTING.md](docs/TESTING.md) lists every test case and the procedure for a test with a real station. Changes are listed in [CHANGELOG.md](CHANGELOG.md).

---
Not affiliated with Bresser or ProWeatherLive. For private use in your own network. MIT licensed.
