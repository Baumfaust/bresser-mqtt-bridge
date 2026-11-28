"""Proxy behaviour towards the station and the cloud (T-P*)."""
import datetime
import logging
import socket
import time

import main
from conftest import parse_response

UPLOAD = (b"GET /v1/upload?wsid=ABC123&tmi=21.5&hui=40&relbi=1013.2 HTTP/1.1\r\n"
          b"Host: api.proweatherlive.net\r\nUser-Agent: BresserFW/1.0\r\nAccept-Encoding: gzip\r\n\r\n")


def header_names(headers):
    return [k.lower() for k, _ in headers]


def test_upload_is_published_and_relayed(cloud, published, station):
    """T-P01: sensor data goes to MQTT and the request reaches the cloud unchanged."""
    status, _, body = parse_response(station(UPLOAD))

    assert status == "HTTP/1.1 200 OK"
    assert body == cloud.body
    assert published == [{"station_id": "ABC123", "indoor_temp": 21.5, "indoor_humidity": 40, "pressure_rel": 1013.2}]
    assert len(cloud.requests) == 1
    assert cloud.requests[0]["path"] == "/v1/upload?wsid=ABC123&tmi=21.5&hui=40&relbi=1013.2"


def test_response_is_complete_http11(cloud, published, station):
    """T-P02: non-chunked cloud answer: exact Content-Length, Connection: close, no own Server header."""
    cloud.body = b"X" * 5000
    status, headers, body = parse_response(station(UPLOAD))
    names = header_names(headers)

    assert status.startswith("HTTP/1.1 ")
    assert dict((k.lower(), v) for k, v in headers)["content-length"] == "5000"
    assert len(body) == 5000
    assert ("connection", "close") in [(k.lower(), v) for k, v in headers]
    assert names.count("date") == 1
    assert "server" not in names
    assert "transfer-encoding" not in names


def test_chunked_answer_is_mirrored_byte_for_byte(cloud, published, station):
    """T-P13: a chunked cloud answer reaches the station exactly as the real cloud sends it.

    Captured from api.proweatherlive.net (/api/v01/get): headers content-type, date, connection: close,
    transfer-encoding: chunked; body as one chunk with lowercase hex length. The station did not accept
    the same body with Content-Length.
    """
    cloud.chunked = True
    cloud.headers = [("content-type", "text/plain; charset=utf-8")]
    cloud.body = b"blig=%20&wiconcd=15&temavcd=3" + b"x" * 650
    raw = station(b"GET /api/v01/get?wsid=ABC123&wspw=pw HTTP/1.1\r\nHost: api.proweatherlive.net\r\n"
                  b"Connection: close\r\n\r\n")
    head, _, wire_body = raw.partition(b"\r\n\r\n")
    lines = head.decode().split("\r\n")

    assert lines[0] == "HTTP/1.1 200 OK"
    assert [line.split(":")[0] for line in lines[1:]] == ["date", "content-type", "connection", "transfer-encoding"]
    assert "connection: close" in lines and "transfer-encoding: chunked" in lines
    assert wire_body == f"{len(cloud.body):x}".encode() + b"\r\n" + cloud.body + b"\r\n0\r\n\r\n"
    # No measurements, only the sync time of the forecast
    assert [list(p) for p in published] == [["forecast_sync"]]


def test_cloud_headers_are_passed_through(cloud, published, station):
    """T-P03: cloud response headers (e.g. Content-Type, custom ones) reach the station."""
    cloud.headers = [("Content-Type", "text/plain; charset=utf-8"), ("X-Forecast-Version", "7")]
    _, headers, _ = parse_response(station(UPLOAD))

    assert ("Content-Type", "text/plain; charset=utf-8") in headers
    assert ("X-Forecast-Version", "7") in headers


def test_station_headers_are_forwarded(cloud, published, station):
    """T-P04: the cloud sees the station's own headers, but uncompressed transfer and its own Host."""
    station(UPLOAD)
    sent = cloud.requests[0]["headers"]

    assert sent["User-Agent"] == "BresserFW/1.0"
    assert sent["Accept-Encoding"] == "identity"
    assert sent["Host"] == cloud.url.removeprefix("http://")


def test_post_is_relayed_with_body(cloud, published, station):
    """T-P05: POST requests are relayed with their body instead of failing with 501."""
    body = b"wsid=ABC123&tmi=19.0"
    raw = (b"POST /v1/data HTTP/1.1\r\nHost: api.proweatherlive.net\r\n"
           b"Content-Type: application/x-www-form-urlencoded\r\nContent-Length: " + str(len(body)).encode() +
           b"\r\n\r\n" + body)
    status, _, _ = parse_response(station(raw))

    assert status == "HTTP/1.1 200 OK"
    assert cloud.requests[0]["method"] == "POST"
    assert cloud.requests[0]["body"] == body
    assert published == [{"station_id": "ABC123", "indoor_temp": 19.0}]


def test_forecast_poll_is_not_published(cloud, published, station):
    """T-P06: requests with only the station id (no measurements) are relayed but not sent to MQTT."""
    status, _, body = parse_response(station(b"GET /v1/forecast?wsid=ABC123 HTTP/1.1\r\nHost: x\r\n\r\n"))

    assert status == "HTTP/1.1 200 OK"
    assert body == cloud.body
    assert published == []


def test_cloud_error_status_is_passed_through(cloud, published, station):
    """T-P07: an error from the cloud is returned as-is, not replaced."""
    cloud.status = 404
    cloud.body = b"not found"
    status, _, body = parse_response(station(UPLOAD))

    assert status == "HTTP/1.1 404 Not Found"
    assert body == b"not found"


def test_cloud_unreachable_fallback(monkeypatch, published, station):
    """T-P08: without cloud the station still gets 'success' and the data still goes to MQTT."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        free_port = s.getsockname()[1]
    monkeypatch.setattr(main, "REAL_SERVER_URL", f"http://127.0.0.1:{free_port}")
    status, headers, body = parse_response(station(UPLOAD))

    assert status == "HTTP/1.1 200 OK"
    assert body == b"success"
    assert dict((k.lower(), v) for k, v in headers)["content-length"] == "7"
    assert len(published) == 1


def test_failed_handshake_is_logged_and_server_survives(cloud, published, bridge, station, caplog):
    """T-P09: a client that rejects/garbles TLS is logged with its IP; later requests still work."""
    caplog.set_level(logging.WARNING, logger="WeatherBridge")
    with socket.create_connection(("127.0.0.1", bridge.server_port), timeout=5) as s:
        s.sendall(b"GET / HTTP/1.0\r\n\r\n")
        try:
            s.recv(100)
        except OSError:
            pass

    # The warning is written by the server thread, shortly after the connection is reset
    deadline = time.time() + 5
    while not any("TLS handshake with 127.0.0.1 failed" in r.message for r in caplog.records):
        assert time.time() < deadline, "handshake failure was not logged"
        time.sleep(0.05)
    status, _, _ = parse_response(station(UPLOAD))
    assert status == "HTTP/1.1 200 OK"


def test_debug_log_shows_sni_and_cloud_answer(cloud, published, station, caplog):
    """T-P10: with LOG_LEVEL=DEBUG the requested host name, path and cloud answer are visible."""
    caplog.set_level(logging.DEBUG, logger="WeatherBridge")
    station(UPLOAD, server_name="forecast.example.net")
    log = "\n".join(r.message for r in caplog.records)

    assert "client requested server name 'forecast.example.net'" in log
    assert "Station request: GET /v1/upload?wsid=ABC123" in log
    assert "Cloud body: b'{\"forecast\":\"sunny\"}'" in log


def test_debug_body_is_truncated(cloud, published, station, caplog):
    """T-P11: big cloud answers do not flood the log."""
    caplog.set_level(logging.DEBUG, logger="WeatherBridge")
    cloud.body = b"A" * (main.DEBUG_BODY_LIMIT * 3)
    station(UPLOAD)
    body_logs = [r.message for r in caplog.records if r.message.startswith("Cloud body:")]

    assert len(body_logs) == 1
    assert len(body_logs[0]) < main.DEBUG_BODY_LIMIT + 50


def test_station_password_is_not_logged(cloud, published, station, caplog):
    """T-P12: the station password (wspw) never appears in the log, not even at DEBUG."""
    caplog.set_level(logging.DEBUG)
    station(b"GET /api/v01/set?wsid=PWLTEST&wspw=secret123&tmi=21.5 HTTP/1.1\r\nHost: x\r\n\r\n")
    log = "\n".join(r.getMessage() for r in caplog.records)

    assert "secret123" not in log
    assert "wspw=***" in log


FORECAST = b"GET /api/v01/get?wsid=ABC123&wspw=pw HTTP/1.1\r\nHost: api.proweatherlive.net\r\nConnection: close\r\n\r\n"


def test_forecast_delivery_reports_sync_time(cloud, published, station):
    """T-P14: after the station got a forecast, the sync time (UTC, ISO 8601) is published."""
    cloud.chunked = True
    before = datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0)
    station(FORECAST)

    syncs = [p["forecast_sync"] for p in published if "forecast_sync" in p]
    assert len(syncs) == 1
    synced = datetime.datetime.fromisoformat(syncs[0])
    assert synced.tzinfo is not None
    assert before <= synced <= datetime.datetime.now(datetime.timezone.utc)


def test_no_sync_without_forecast(cloud, published, station, monkeypatch):
    """T-P15: data uploads, cloud errors and an unreachable cloud do not count as a forecast sync."""
    station(UPLOAD)
    cloud.status = 500
    station(FORECAST)
    monkeypatch.setattr(main, "REAL_SERVER_URL", "http://127.0.0.1:1")
    station(FORECAST)

    assert not any("forecast_sync" in p for p in published)


def test_upload_tells_the_bridge_which_station_it_relays(cloud, published, station):
    """T-P16: the station ID of an upload is handed to the MQTT side (device serial number in HA)."""
    station(UPLOAD)

    assert main.mqtt_bridge.station_id == "ABC123"
