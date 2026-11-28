"""Shared fixtures: a fake ProWeatherLive cloud, a running bridge and a simulated station."""
import datetime
import http.server
import socket
import ssl
import sys
import threading
from pathlib import Path

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import main  # noqa: E402

STATION_HOST = "api.proweatherlive.net"


@pytest.fixture(scope="session")
def cert_file(tmp_path_factory):
    """Self-signed certificate + key in one PEM file, like entrypoint.sh creates it."""
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, STATION_HOST)])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now).not_valid_after(now + datetime.timedelta(days=1))
            .sign(key, hashes.SHA256()))
    path = tmp_path_factory.mktemp("certs") / "server.pem"
    path.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL,
                                       serialization.NoEncryption())
                     + cert.public_bytes(serialization.Encoding.PEM))
    return str(path)


class FakeCloud:
    """Plain-HTTP stand-in for api.proweatherlive.net that records requests and returns a preset answer."""

    def __init__(self):
        self.requests = []
        self.status = 200
        self.headers = [("Content-Type", "application/json")]
        self.body = b'{"forecast":"sunny"}'
        # The real cloud answers /api/v01/get chunked
        self.chunked = False
        cloud = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def _answer(self):
                length = int(self.headers.get("Content-Length") or 0)
                cloud.requests.append({"method": self.command, "path": self.path,
                                       "headers": dict(self.headers),
                                       "body": self.rfile.read(length) if length else b""})
                # Like the real cloud: no Server header
                self.send_response_only(cloud.status)
                self.send_header("date", self.date_time_string())
                for k, v in cloud.headers:
                    self.send_header(k, v)
                if cloud.chunked:
                    self.send_header("transfer-encoding", "chunked")
                    self.end_headers()
                    self.wfile.write(f"{len(cloud.body):x}\r\n".encode() + cloud.body + b"\r\n0\r\n\r\n")
                else:
                    self.send_header("Content-Length", str(len(cloud.body)))
                    self.end_headers()
                    self.wfile.write(cloud.body)

            do_GET = do_POST = _answer

            def log_message(self, *args):
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def cloud(monkeypatch):
    fake = FakeCloud()
    monkeypatch.setattr(main, "REAL_SERVER_URL", fake.url)
    yield fake
    fake.close()


@pytest.fixture
def published(monkeypatch):
    """Collects everything the bridge would publish to MQTT."""
    sent = []
    monkeypatch.setattr(main.mqtt_bridge, "station_id", None)
    monkeypatch.setattr(main.mqtt_bridge, "publish", sent.append)
    # Single values set by the bridge itself (e.g. forecast_sync) end up as {key: value}
    monkeypatch.setattr(main.mqtt_bridge, "publish_value", lambda key, value: sent.append({key: value}))
    return sent


@pytest.fixture
def bridge(cert_file):
    """The real BridgeServer with the production SSL settings, on a free local port."""
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.set_ciphers("DEFAULT@SECLEVEL=1")
    ctx.load_cert_chain(cert_file)
    ctx.sni_callback = main.log_sni
    server = main.BridgeServer(("127.0.0.1", 0), main.BresserProxy, ctx)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


@pytest.fixture
def station(bridge):
    """Sends one raw HTTP request over TLS, like the station does, and returns the raw response."""

    def send(raw: bytes, server_name: str = STATION_HOST) -> bytes:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        # The station does not validate the certificate either
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        with socket.create_connection(("127.0.0.1", bridge.server_port), timeout=10) as sock:
            with ctx.wrap_socket(sock, server_hostname=server_name) as tls:
                tls.sendall(raw)
                response = b""
                while chunk := tls.recv(4096):
                    response += chunk
        return response

    return send


def parse_response(raw: bytes):
    """Split a raw HTTP response into (status line, list of (header, value), body)."""
    head, _, body = raw.partition(b"\r\n\r\n")
    lines = head.decode("iso-8859-1").split("\r\n")
    headers = [tuple(part.strip() for part in line.split(":", 1)) for line in lines[1:]]
    return lines[0], headers, body
