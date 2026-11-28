# ProWeatherLive station protocol

How a Bresser Wi-Fi station talks to `api.proweatherlive.net`, as observed through the bridge. This is reverse engineered, not an official specification.

- **Observed with:** BRESSER 4CAST PRO SF 7-in-1 (7003220), User-Agent `C6088A/1.0.1`, `wifimcuver=1.000`, `displayver=1.000`, November 2026.
- **Confidence** is given per field:
  - **confirmed**: checked against another source, e.g. the console, a direct 868 MHz receiver or the bridge's behaviour
  - **inferred**: derived from the name or from the values seen
  - **unknown**: not yet understood

Values in the examples are placeholders; station ID, password and MAC are never shown.

## Overview

```
Station ──(1) DNS: api.proweatherlive.net──► DNS server
Station ──(2) TLS 1.2, port 443──────────────► api.proweatherlive.net (or the bridge)
        ──(3) GET /api/v01/set?…  every ~12 s ─►  "OK"
        ──(4) GET /api/v01/get?…  forecast ────►  key=value list (chunked)
```

Each request uses its own TCP/TLS connection (`Connection: close`). There is no keep-alive and no other host.

## 1. Transport

| Property | Value | Confidence |
|---|---|---|
| Host | `api.proweatherlive.net`, port 443, resolved through the network's DNS server | confirmed |
| TLS version / cipher with the bridge | `TLSv1.2`, `AES256-SHA256` (RSA key exchange, no forward secrecy) | confirmed |
| SNI | none (the station sends no server name) | confirmed |
| Certificate check | none; a self-signed certificate for any name is accepted | confirmed |
| Handshake errors | Now and then `DECRYPTION_FAILED_OR_BAD_RECORD_MAC` on the server side; the station retries immediately with a new connection and succeeds | confirmed, cause unknown |
| Cloud side | `api.proweatherlive.net` accepts TLS 1.2 and 1.3 only, Let's Encrypt wildcard certificate `*.proweatherlive.net` | confirmed |

## 2. Requests from the station

Both requests are plain `GET` with all data in the query string:

```http
GET /api/v01/set?wsid=PWLXXXXXX&wspw=xxxxxx&… HTTP/1.1
Host: api.proweatherlive.net
User-Agent: C6088A/1.0.1
Accept: */*
Accept-Encoding: identity
Connection: close
```

### 2.1 Common parameters

| Parameter | Example | Meaning | Confidence |
|---|---|---|---|
| `wsid` | `PWLXXXXXX` | Station ID from the ProWeatherLive account | confirmed |
| `wspw` | `xxxxxx` | Station key/password from the ProWeatherLive account, sent in clear in the URL (inside TLS) | confirmed |

### 2.2 `GET /api/v01/set`: measurements, about every 12 s

**Station and firmware**

| Parameter | Example | Meaning | Confidence |
|---|---|---|---|
| `mac` | `34:00:8A:xx:xx:xx` | MAC address of the station's Wi-Fi module | inferred |
| `csntp` | `3` | Unknown, constant so far (time sync state?) | unknown |
| `wifimcuver` | `1.000` | Firmware version of the Wi-Fi module | inferred |
| `displayver` | `1.000` | Firmware version of the display | inferred |
| `dt` | `now` | Measurement time; always the literal `now` | confirmed (value), meaning inferred |

**Base station (indoor)**

| Parameter | Example | Meaning | Unit | Confidence |
|---|---|---|---|---|
| `tmi` | `22.5` | Indoor temperature | °C | confirmed |
| `hui` | `28` | Indoor humidity | % | confirmed |
| `relbi` | `1013.0` | Relative (sea level) air pressure | hPa | confirmed |
| `absbi` | `999.7` | Absolute air pressure | hPa | confirmed |

**Outdoor sensor 7-in-1 (`tp1…`)**

| Parameter | Example | Meaning | Unit | Confidence |
|---|---|---|---|---|
| `tp1tm` | `1.5` | Outdoor temperature | °C | confirmed: equal to the direct 868 MHz receiver |
| `tp1hu` | `80` | Outdoor humidity | % | confirmed: equal to the direct receiver |
| `tp1wdir` | `114` | Wind direction | ° | inferred |
| `tp1wsp` | `0.6` | Wind speed | m/s assumed | inferred, unit not yet verified |
| `tp1wgu` | `0.6` | Wind gust | m/s assumed | inferred, unit not yet verified |
| `tp1wsp10minav` | `0.6` | Wind speed, 10-minute average | as `tp1wsp` | inferred |
| `tp1wgumaxly` | `1.8` | Maximum gust over some period; was `0` right after a station restart | as `tp1wgu` | inferred, period unknown |
| `tp1rinrte` | `0` | Rain rate | mm/h | inferred |
| `tp1rinholy` | `0` | Rain, current hour | mm | inferred |
| `tp1rindaly` | `0` | Rain, today | mm | inferred |
| `tp1rinwely` | `0` | Rain, this week | mm | inferred |
| `tp1rinmoly` | `0` | Rain, this month | mm | inferred |
| `tp1rinyely` | `0` | Rain, this year | mm | inferred |
| `tp1uvi` | `0.8` | UV index | | confirmed: close to the direct receiver |
| `tp1sod` | `110.91` | Solar radiation | W/m² | confirmed: about lux / 127 of the direct receiver |
| `tp1bt` | `1` | Battery state of the outdoor sensor; `1` while the direct receiver reported "battery normal" | | inferred |
| `tp1cn` | `1` | Outdoor sensor connected; `0` right after a station restart, then all other `tp1…` values are missing | | confirmed |

**Additional sensor channels.** All `0`/`1` in this setup: no extra sensors are paired.

| Parameter | Meaning | Confidence |
|---|---|---|
| `tp234btc1` … `tp234btc7` | Battery state of additional sensors of types 2/3/4 (thermo-hygro sensors?) on channels 1–7 | inferred |
| `tp234cnc1` … `tp234cnc7` | Those sensors connected | inferred |
| `tp234tpc1` … `tp234tpc7` | Sensor type on that channel | unknown |
| `tp8cnc1` … `tp8cnc4` | Sensor type 8 connected, channels 1–4 | unknown |
| `tp6cnc1` … `tp6cnc7` | Sensor type 6 connected, channels 1–7 | unknown |
| `tp5ch0lscn` | Sensor type 5, channel 0, "ls" connected (lightning sensor?) | unknown |

Values that are not available are left out of the query string: with `tp1cn=0` there is no `tp1tm`, `tp1hu`, `tp1w…`, `tp1rin…`, `tp1uvi`, `tp1sod`.

**Older firmware names.** The bridge also maps `temp`, `hum`, `wind`, `gust`, `wdir`, `rain`, `dailyrain`, `uv` and `solarradiation`. They come from earlier bridge versions and have not been seen with this firmware.

### 2.3 `GET /api/v01/get`: forecast request

Only `wsid` and `wspw`. Sent shortly after start. If the station does not accept the answer, it retries after 30 s; after three tries it gave up for several minutes. The interval after a successful answer is not yet known; the bridge's `Last Forecast Sync` sensor records it.

## 3. Answers from the cloud

### 3.1 Answer to `/set`

```http
HTTP/1.1 200 OK
content-length: 2
date: Sat, 28 Nov 2026 13:04:14 GMT

OK
```

### 3.2 Answer to `/get`

```http
HTTP/1.1 200 OK
content-type: text/plain; charset=utf-8
date: Sat, 28 Nov 2026 13:00:05 GMT
connection: close
transfer-encoding: chunked

2a8
blig=%20&bligts=&bligte=&…&rinche7=0
0

```

**The framing matters.** The station only accepts this answer as a single chunk with a lowercase hex length, as shown. The same body sent with `Content-Length` instead was silently dropped: no forecast, no sync icon, and the station retried `/get`. The bridge therefore copies the cloud's headers and framing exactly (`tests/test_proxy.py`, T-P13).

The body is one line of URL-encoded `key=value` pairs, about 680 bytes:

**General**

| Key | Example | Meaning | Confidence |
|---|---|---|---|
| `blig` | `%20` (a space) | Unknown; maybe a bulletin/warning text | unknown |
| `bligts`, `bligte` | empty | Unknown; maybe start/end time of `blig` | unknown |
| `dssmrs` | empty | Unknown | unknown |
| `dsatramxmnt` | empty | Unknown | unknown |
| `ltdcd` | `2026-11-28T14:04:41W6` | Local date and time at the station's location when the answer was built, plus weekday (`W6` = Saturday) | confirmed (time), weekday numbering inferred |
| `lon`, `lat` | `8.xxxx`, `49.xxx` | Station location from the ProWeatherLive account (remove before sharing captures) | confirmed |
| `pwlvercd` | `1` | Format/API version | inferred |

**Current day** (suffix `cd`)

| Key | Example | Meaning | Unit | Confidence |
|---|---|---|---|---|
| `wiconcd` | `15` | Weather icon code | | inferred, codes see below |
| `temavcd` | `3` | Average temperature | °C | inferred |
| `temmaxcd` | `4` | Maximum temperature | °C | inferred |
| `temmincd` | `-2` | Minimum temperature | °C | inferred |
| `rinche` | `0` | Chance of rain | % | inferred |
| `viscd` | `10.0` | Visibility | km | inferred |
| `cloudpcd` | `26` | Cloud cover | % | inferred |
| `sunrisecd`, `sunsetcd` | `07:58`, `16:31` | Sunrise and sunset, local time | | confirmed |
| `monphcd` | `5` | Moon phase index (with `monlum` 79 %: waning gibbous, i.e. 0 = new … 4 = full … 7?) | | inferred |
| `monlum` | `79` | Moon illumination | % | inferred |
| `monrisecd`, `monsetcd` | `20:42`, `12:01` | Moonrise and moonset, local time | | inferred |

**Following days** (suffix `cd1` … `cd7`, rain chance as `rinche1` … `rinche7`)

| Key | Meaning |
|---|---|
| `wiconcdN` | Weather icon code of day N |
| `temavcdN`, `temmaxcdN`, `temmincdN` | Average, maximum and minimum temperature of day N, °C. Negative zero is written as `-0` |
| `rincheN` | Chance of rain of day N, % |

Whether `cd1` is tomorrow, or today again with `cd` as "now", is not yet confirmed. The console shows 6 days.

**Weather icon codes.** Seen so far: `6`, `15`, `16`. Their meaning still has to be matched with the icons on the console.

## 4. Behaviour without the cloud

When the cloud is unreachable, the bridge answers `/set` and `/get` with `200` and the body `success`.

- **`/set`:** The data still reaches MQTT. Whether the station counts the answer as a successful upload (sync icon) is untested.
- **`/get`:** `success` is not a valid forecast. The station then has no forecast. Serving the forecast from another source (e.g. Open-Meteo) means producing the format above, including the chunked framing.

## Open questions

- [ ] Wind unit (`tp1wsp`, `tp1wgu`): m/s or km/h? Compare with the console.
- [ ] Forecast interval after a successful `/get`, from `Last Forecast Sync`.
- [ ] Day index of `cd1` … `cd7` and the meaning of the icon codes `wiconcd*`.
- [ ] `blig*`, `dssmrs`, `dsatramxmnt`, `csntp`, the `tp234`/`tp5`/`tp6`/`tp8` sensor types.
- [ ] Station reaction to `success` on `/set` when the cloud is gone.
- [ ] Cause of the sporadic `BAD_RECORD_MAC` handshakes.

Contributions with captures from other models or firmware versions are welcome. Remove `wsid`, `wspw` and `mac` before posting.
