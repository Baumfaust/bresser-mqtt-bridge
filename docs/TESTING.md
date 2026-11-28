# Testing

Two levels:

1. **Automated tests** (`tests/`): run on any PC, no station, no Docker, no root. They cover the proxy, the parameter mapping, the Home Assistant discovery and the container start/stop.
2. **Test on the host with the real station**: the only way to see how the station reacts to the bridge (forecast, TLS, upload interval). Procedure below.

## 1. Automated tests

```bash
python -m venv .venv
.venv/bin/pip install -r requirements-dev.txt      # Windows: .venv\Scripts\pip
.venv/bin/python -m pytest -v
```

Some tests in `tests/test_entrypoint.py` need `bash` (Linux, macOS, Git Bash on Windows) and are skipped without it. They replace `openssl` and `python3` with stubs that only log their calls.

### Test cases

How each piece is tested: a fake ProWeatherLive cloud (plain HTTP, records every request) and a simulated station (raw HTTP over TLS without certificate validation, like the station) run against the real `BridgeServer` with the production TLS settings.

| ID | What is checked | Why |
|---|---|---|
| **Proxy** (`test_proxy.py`) | | |
| T-P01 | Upload is published to MQTT and relayed unchanged | Basic function |
| T-P02 | Non-chunked answer: exact `Content-Length`, `Connection: close`, no own `Server` header | Old relay dropped `Content-Length`, answered HTTP/1.0 and added duplicate headers |
| T-P14 | After the station got a forecast (`/api/v01/get`, cloud 200), the sync time is published as UTC ISO timestamp | "Last Forecast Sync" sensor in HA |
| T-P15 | Data uploads, cloud errors and an unreachable cloud do not count as a forecast sync | |
| T-P16 | An upload hands its station ID to the MQTT side | |
| T-P13 | Chunked cloud answer reaches the station byte for byte like the original (headers, one chunk, lowercase hex length) | Found on the real station: it did not accept the forecast (`/api/v01/get`) when the bridge re-sent the chunked body with `Content-Length` |
| T-P03 | Cloud headers reach the station | Station may depend on `Content-Type` etc. |
| T-P04 | Station headers (User-Agent) reach the cloud, body is requested uncompressed | Cloud should answer as without the bridge |
| T-P05 | POST is relayed with its body | Old version only had `do_GET` (POST → 501) |
| T-P06 | Requests with only `wsid` are relayed but not published | Forecast polls must not create empty MQTT messages |
| T-P07 | Cloud error status is passed through | No hidden errors |
| T-P08 | Cloud unreachable → station gets `success`, data still goes to MQTT | Keeps working if the cloud is down or gone |
| T-P09 | Failed TLS handshake is logged with client IP; server keeps running | Old version swallowed handshake errors silently |
| T-P10 | DEBUG log shows requested host name (SNI), request and cloud answer | Diagnosis on the host |
| T-P11 | Logged bodies are truncated to `DEBUG_BODY_LIMIT` | Logs stay small |
| T-P12 | The station password (`wspw`) never appears in the log | Logs may be shared for diagnosis |
| **Mapping & discovery** (`test_parse_and_discovery.py`) | | |
| T-M01–04 | Number conversion, firmware aliases (`temp`/`tp1tm`), no `wsid` → ignored, odd values kept as text | |
| T-D01 | Every mapped field has a discovery entry and vice versa | |
| T-D02 | Device block uses only keys HA accepts, `sw_version` is set | Old `mqtt_bridge_sw_version` made HA reject every sensor config |
| T-D03 | Unit fits the device class | Old: `illuminance` with W/m², `battery` without % |
| T-D04 | Valid `state_class` (rain daily: `total_increasing`) | Long-term statistics |
| T-D05 | Unique topics/ids; each sensor reads its own value topic (no template) and has `expire_after` | Found in HA: with one JSON topic, every message without outdoor values (sensor reconnecting) logged a template warning per sensor |
| T-D06 | Configs are published retained | Survive an HA restart |
| T-D08 | "Last Forecast Sync" is a timestamp sensor without `expire_after` | The forecast is fetched far less often than data |
| T-D09 | Values set by the bridge are retained | HA shows the last sync again after a restart |
| T-D10 | The HA device is the bridge (name, manufacturer, project link), not a Bresser product; the relayed station ID is its serial number; identifier unchanged | Avoid confusion with a native station integration |
| T-D11 | Discovery is re-sent once when the relayed station becomes known or changes | The station ID is only known after the first upload |
| T-D07 | JSON topic plus one topic per value; values that were not sent get no topic | |
| **Container** (`test_entrypoint.py`) | | |
| T-E01 | Entrypoint only creates the certificate and starts the bridge; no `iptables`, `sysctl`, `arpspoof` | Earlier versions used ARP spoofing and changed the host firewall; now a local DNS entry is used |
| T-E02 | Python is started with `exec` | It receives `docker stop`'s SIGTERM directly |
| T-E03 | Certificate is created once, then kept | |
| T-E04 | No `privileged`, no host network, only port 443 published, no spoofing tools in the image | |
| T-E05 | SIGTERM stops the bridge within seconds | As PID 1, Python ignores SIGTERM without an explicit handler, `docker stop` would wait for SIGKILL |

The allowed HA device keys and units in `test_parse_and_discovery.py` are taken from the Home Assistant documentation and maintained by hand.

### Not covered by the automated tests

- The real station: which hosts it contacts, whether it accepts the relayed forecast, its upload interval.
- The DNS entry and whether the station uses that DNS server.
- A real Home Assistant (only the discovery payloads are checked).
- Units and meaning of the station's raw values (wind m/s or km/h, battery value).

## 2. Test on the host with the real station

Run with `LOG_LEVEL=DEBUG` in `.env`. The debug log contains the station ID and key from the request, so do not share it publicly.

1. **Before starting:** port 443 on the host is free (`sudo ss -tlnp | grep ':443 '`), the DNS entry is set (see README), and the bridge host itself still resolves the real address (`dig +short api.proweatherlive.net`).
2. **Start:** `docker compose up -d --build`, then `docker logs -f bresser_mqtt_bridge`.
3. **Station:** power-cycle it, so it resolves the name again and the log shows everything it requests after boot. Let it run for at least one forecast refresh.
4. **Check:**

| Check | Expected | Where |
|---|---|---|
| Station uses the DNS entry | query for `api.proweatherlive.net` from the station, answered with the bridge host's IP | DNS server query log |
| Station connects | `TLS: client requested server name ...` | Log |
| No TLS rejection | no `TLS handshake with <station> failed` | Log |
| Sensor data | `Captured data for Station ...` | Log, MQTT topic |
| Cloud relay | `Relay: GET /... -> 200, n bytes` | Log |
| Forecast | Console shows the forecast, symbols update | Station display |
| Home Assistant | Device "Bresser MQTT Bridge" with sensors whose values update every ~12 s (check the "last changed" time, not only that values exist) | HA → Devices |

5. **Stop:** `docker compose stop` (keeps the log), then `docker compose down`. To go back to the original behaviour, remove the DNS entry and restart the station.
