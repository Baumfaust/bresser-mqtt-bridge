# Testing

Two levels:

1. **Automated tests** (`tests/`): run on any PC, no station, no Docker, no root. They cover the proxy, the parameter mapping, the Home Assistant discovery and the network setup/cleanup in `entrypoint.sh`.
2. **Test on the host with the real station**: the only way to see how the station reacts to the bridge (forecast, TLS, upload interval). Procedure below.

## 1. Automated tests

```bash
python -m venv .venv
.venv/bin/pip install -r requirements-dev.txt      # Windows: .venv\Scripts\pip
.venv/bin/python -m pytest -v
```

`tests/test_entrypoint.py` needs `bash` (Linux, macOS, Git Bash on Windows). It replaces `iptables`, `sysctl`, `arpspoof`, `openssl` and `python3` with stubs that only log their calls, so nothing on the machine is changed.

### Test cases

How each piece is tested: a fake ProWeatherLive cloud (plain HTTP, records every request) and a simulated station (raw HTTP over TLS without certificate validation, like the station) run against the real `BridgeServer` with the production TLS settings.

| ID | What is checked | Why |
|---|---|---|
| **Proxy** (`test_proxy.py`) | | |
| T-P01 | Upload is published to MQTT and relayed unchanged | Basic function |
| T-P02 | Response is HTTP/1.1 with exact `Content-Length`, `Connection: close`, no duplicate `Server`/`Date` | Old relay dropped `Content-Length` and answered HTTP/1.0 with duplicate headers. Likely reason the station rejected the relayed forecast |
| T-P03 | Cloud headers reach the station | Station may depend on `Content-Type` etc. |
| T-P04 | Station headers (User-Agent) reach the cloud, body is requested uncompressed | Cloud should answer as without the bridge |
| T-P05 | POST is relayed with its body | Old version only had `do_GET` (POST → 501) |
| T-P06 | Requests with only `wsid` are relayed but not published | Forecast polls must not create empty MQTT messages |
| T-P07 | Cloud error status is passed through | No hidden errors |
| T-P08 | Cloud unreachable → station gets `success`, data still goes to MQTT | Keeps working if the cloud is down or gone |
| T-P09 | Failed TLS handshake is logged with client IP; server keeps running | Old version swallowed handshake errors silently |
| T-P10 | DEBUG log shows requested host name (SNI), request and cloud answer | Diagnosis on the host |
| T-P11 | Logged bodies are truncated to `DEBUG_BODY_LIMIT` | Logs stay small |
| **Mapping & discovery** (`test_parse_and_discovery.py`) | | |
| T-M01–04 | Number conversion, firmware aliases (`temp`/`tp1tm`), no `wsid` → ignored, odd values kept as text | |
| T-D01 | Every mapped field has a discovery entry and vice versa | |
| T-D02 | Device block uses only keys HA accepts, `sw_version` is set | Old `mqtt_bridge_sw_version` made HA reject every sensor config |
| T-D03 | Unit fits the device class | Old: `illuminance` with W/m², `battery` without % |
| T-D04 | Valid `state_class` (rain daily: `total_increasing`) | Long-term statistics |
| T-D05 | Unique topics/ids, template points at the published field | |
| T-D06 | Configs are published retained | Survive an HA restart |
| **Entrypoint** (`test_entrypoint.py`) | | |
| T-E01 | Host chains `PREROUTING`/`FORWARD` are never flushed | Old version flushed them and broke Docker's rules on the host |
| T-E02 | Only the station's port 443 traffic is redirected, own chains `BRESSER_*` | Old rule redirected all HTTPS arriving at the host |
| T-E03 | `LISTEN_PORT` is used for the redirect | Port 443 may be taken on the host |
| T-E04 | SIGTERM (`docker stop`) stops python and arpspoof, removes all rules, restores `send_redirects` | Old trap never ran while python was in the foreground |
| T-E05 | Bridge crash also cleans up | Station keeps its internet access |
| T-E06 | Leftovers of a killed container are removed before setup | No duplicate rules |
| T-E07 | `ENABLE_ARP=false` touches no network settings | Later: local DNS entry instead of ARP spoofing |
| T-E08 | Missing `TARGET_IP` aborts before any change | |
| T-E09 | Certificate is created once, then kept | |

The allowed HA device keys and units in `test_parse_and_discovery.py` are taken from the Home Assistant documentation and maintained by hand.

### Not covered by the automated tests

- The real station: which hosts it contacts, whether it accepts the relayed forecast, its upload interval.
- Real `iptables`/`arpspoof` on a Linux host (only the calls are checked).
- A real Home Assistant (only the discovery payloads are checked).
- Units and meaning of the station's raw values (wind m/s or km/h, battery value).

## 2. Test on the host with the real station

Run with `LOG_LEVEL=DEBUG` in `.env`. The debug log contains the station ID and key from the request, so do not share it publicly.

1. **Before starting:** save the firewall state (`sudo iptables-save > iptables-before.txt`), check that port 443 is free (`sudo ss -tlnp | grep ':443 '`, otherwise set `LISTEN_PORT`), stop any older bridge container.
2. **Start:** `docker compose up -d --build`, then `docker logs -f bresser_mqtt_bridge`.
3. **Rules:** `sudo iptables -t nat -S BRESSER_PREROUTING` and `sudo iptables -S BRESSER_FORWARD` show only rules for `TARGET_IP`. Other containers keep working.
4. **Station:** power-cycle it, so the log shows everything it requests after boot. Let it run for at least one forecast refresh.
5. **Check:**

| Check | Expected | Where |
|---|---|---|
| Station connects | `TLS: client requested server name ...` | Log |
| No TLS rejection | no `TLS handshake with <station> failed` | Log |
| Sensor data | `Captured data for Station ...` | Log, MQTT topic |
| Cloud relay | `Relay: GET /... -> 200, n bytes` | Log |
| Forecast | Console shows the forecast, symbols update | Station display |
| Home Assistant | Device "Bresser Weather Station" with sensors and values | HA → Devices |

6. **Stop:** `docker compose down`, then `sudo iptables-save | grep -c BRESSER` must print `0` and the station must keep working.

If something goes wrong: `docker compose down` removes all rules. If a container was killed hard, the next start removes leftovers; `sudo systemctl restart docker` recreates Docker's own rules.
