#!/usr/bin/env python3
"""
Bresser-Local-Bridge
Professional transparent proxy for Bresser 7-in-1 stations (Model 7003220).
Features: Persistent MQTT, HA Auto-Discovery, and Extended Sensor Mapping.
"""

import datetime
import http.server
import ssl
import urllib.parse
import json
import logging
import os
import re
import signal
import sys
import requests
import paho.mqtt.client as mqtt

# --- CONFIGURATION ---
APP_VERSION = os.getenv('APP_VERSION', 'dev')
LOG_LEVEL = os.getenv('LOG_LEVEL', 'INFO').upper()
MQTT_BROKER = os.getenv('MQTT_BROKER', 'localhost')
MQTT_PORT = int(os.getenv('MQTT_PORT', 1883))
MQTT_TOPIC = os.getenv('MQTT_TOPIC', 'bresser')
MQTT_USER = os.getenv('MQTT_USER', None)
MQTT_PASS = os.getenv('MQTT_PASS', None)
DISCOVERY_PREFIX = os.getenv('DISCOVERY_PREFIX', 'homeassistant')
# Seconds without new data until HA shows a sensor as unavailable
EXPIRE_AFTER = int(os.getenv('EXPIRE_AFTER', 600))
# Name of the bridge device in Home Assistant
DEVICE_NAME = os.getenv('DEVICE_NAME', 'Bresser MQTT Bridge')
PROJECT_URL = "https://github.com/Baumfaust/bresser-mqtt-bridge"
REAL_SERVER_URL = "https://api.proweatherlive.net"
# Request the station uses to fetch the forecast
FORECAST_PATH = "/api/v01/get"
CERT_FILE = os.getenv('CERT_FILE', '/app/certs/server.pem')
LISTEN_PORT = int(os.getenv('LISTEN_PORT', 443))
RELAY_TIMEOUT = 5
# Max. number of response body bytes written to the debug log
DEBUG_BODY_LIMIT = 4096
# Hop-by-hop headers that must not be copied between station and cloud
HOP_HEADERS = {'connection', 'keep-alive', 'transfer-encoding', 'content-length',
               'content-encoding', 'host', 'accept-encoding', 'te', 'upgrade'}

# --- LOGGING SETUP ---
logging.basicConfig(
    level=getattr(logging, LOG_LEVEL, logging.INFO),
    format='%(asctime)s [%(levelname)s] %(message)s',
    datefmt='%Y-%m-%d %H:%M:%S'
)
logger = logging.getLogger("WeatherBridge")
# urllib3 would log every relayed URL again, including the station password
logging.getLogger("urllib3").setLevel(logging.WARNING)

def redact(text):
    """Hide the station password (wspw) in anything that is logged."""
    return re.sub(r"(wspw=)[^&\s']*", r"\1***", text)

# --- PERSISTENT MQTT CLIENT ---
class WeatherMQTTClient:
    def __init__(self):
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
        if MQTT_USER and MQTT_PASS:
            self.client.username_pw_set(MQTT_USER, MQTT_PASS)
        
        self.client.on_connect = self._on_connect
        self.client.on_disconnect = self._on_disconnect
        self.is_connected = False
        # Station ID (wsid) of the station whose data is relayed; known after its first request
        self.station_id = None

    def _on_connect(self, client, userdata, flags, rc, properties=None):
        if rc == 0:
            logger.info("✅ MQTT: Connected successfully")
            self.is_connected = True
            send_discovery(self.client, self.station_id)
        else:
            logger.error(f"❌ MQTT: Connection failed (Code {rc})")

    def _on_disconnect(self, client, userdata, disconnect_flags, rc, properties=None):
        self.is_connected = False
        logger.warning("⚠️ MQTT: Disconnected. Trying to reconnect...")

    def start(self):
        # Shortened keepalive (15s) to detect background drops faster
        self.client.connect_async(MQTT_BROKER, MQTT_PORT, 15)
        self.client.loop_start()

    def publish(self, data):
        if self.is_connected:
            json_data = json.dumps(data)
            self.client.publish(MQTT_TOPIC, json_data, qos=1)
            # One topic per value as well: a value the station did not send (e.g. outdoor values while
            # the outdoor sensor reconnects) is simply not published instead of breaking a template
            for key, value in data.items():
                self.client.publish(f"{MQTT_TOPIC}/{key}", str(value), qos=1)
            logger.debug(f"MQTT: Data published {json_data}")
        else:
            logger.warning("MQTT: Client not connected, data dropped")

    def publish_value(self, key, value):
        """Publish a single retained value (state of the bridge itself, e.g. the last forecast sync)."""
        if self.is_connected:
            self.client.publish(f"{MQTT_TOPIC}/{key}", str(value), qos=1, retain=True)
            logger.debug(f"MQTT: {key} = {value}")
        else:
            logger.warning(f"MQTT: Client not connected, {key} dropped")

    def set_station(self, station_id):
        """Remember which station is relayed and show it in HA (device serial number) when it changes."""
        if station_id == self.station_id:
            return
        self.station_id = station_id
        logger.info(f"Relaying station {station_id}")
        if self.is_connected:
            send_discovery(self.client, station_id)

mqtt_bridge = WeatherMQTTClient()

# --- AUTO DISCOVERY ---
# state_class "measurement" enables long-term statistics in Home Assistant
SENSORS = [
    {"id": "indoor_temp", "name": "Indoor Temperature", "unit": "°C", "class": "temperature", "state": "measurement"},
    {"id": "indoor_humidity", "name": "Indoor Humidity", "unit": "%", "class": "humidity", "state": "measurement"},
    {"id": "outdoor_temp", "name": "Outdoor Temperature", "unit": "°C", "class": "temperature", "state": "measurement"},
    {"id": "outdoor_humidity", "name": "Outdoor Humidity", "unit": "%", "class": "humidity", "state": "measurement"},
    {"id": "pressure_rel", "name": "Pressure (Rel)", "unit": "hPa", "class": "pressure", "state": "measurement"},
    {"id": "pressure_abs", "name": "Pressure (Abs)", "unit": "hPa", "class": "pressure", "state": "measurement"},
    {"id": "wind_speed", "name": "Wind Speed", "unit": "m/s", "class": "wind_speed", "state": "measurement"},
    {"id": "wind_direction", "name": "Wind Direction", "unit": "°", "class": None, "state": None},
    {"id": "wind_gust", "name": "Wind Gust", "unit": "m/s", "class": "wind_speed", "state": "measurement"},
    {"id": "rain_rate", "name": "Rain Rate", "unit": "mm/h", "class": "precipitation_intensity", "state": "measurement"},
    # Daily counter that resets at midnight
    {"id": "rain_daily", "name": "Rain Daily", "unit": "mm", "class": "precipitation", "state": "total_increasing"},
    {"id": "uv_index", "name": "UV Index", "unit": "UV index", "class": None, "state": "measurement"},
    {"id": "solar_radiation", "name": "Solar Radiation", "unit": "W/m²", "class": "irradiance", "state": "measurement"},
    # Meaning of the raw value (which number is "ok") is not verified yet, so it stays a plain diagnostic value
    {"id": "battery_ok", "name": "Battery Status", "unit": None, "class": None, "state": None, "category": "diagnostic"},
    # Set by the bridge when the station received a forecast; the cloud builds it on every request, so this is
    # also the age of the forecast on the display. Fetched far less often than data, so it never expires.
    {"id": "forecast_sync", "name": "Last Forecast Sync", "unit": None, "class": "timestamp", "state": None,
     "expire": False, "icon": "mdi:cloud-sync"},
]

def build_discovery(station_id=None):
    """Return (topic, payload) for every sensor's Home Assistant discovery config."""
    # The device is the bridge, not the station, so it cannot be mistaken for a native Bresser integration.
    # The identifier stays as in earlier versions, so updates do not create a second device.
    device = {
        "identifiers": ["bresser_weather_station"],
        "name": DEVICE_NAME,
        "sw_version": APP_VERSION,
        "manufacturer": "bresser-mqtt-bridge",
        "model": "ProWeatherLive bridge for Bresser Wi-Fi stations",
        "configuration_url": PROJECT_URL
    }
    if station_id:
        # Relayed station (its ProWeatherLive ID, never the password)
        device["serial_number"] = station_id
    configs = []
    for s in SENSORS:
        payload = {
            # HA prefixes the device name, so this becomes "Bresser MQTT Bridge Indoor Temperature"
            "name": s['name'],
            "state_topic": f"{MQTT_TOPIC}/{s['id']}",
            "unique_id": f"bresser_ws_{s['id']}",
            "device": device
        }
        # The station sends every ~12 s; after this the value shows as unavailable instead of stale
        if s.get('expire', True): payload["expire_after"] = EXPIRE_AFTER
        if s.get('icon'): payload["icon"] = s['icon']
        if s['unit']: payload["unit_of_measurement"] = s['unit']
        if s['class']: payload["device_class"] = s['class']
        if s['state']: payload["state_class"] = s['state']
        if s.get('category'): payload["entity_category"] = s['category']
        configs.append((f"{DISCOVERY_PREFIX}/sensor/bresser_{s['id']}/config", payload))
    return configs

def send_discovery(client, station_id=None):
    """Register all 7-in-1 sensors in Home Assistant."""
    for config_topic, payload in build_discovery(station_id):
        json_payload = json.dumps(payload)
        client.publish(config_topic, json_payload, retain=True)
        logger.debug(f"MQTT Discovery: Published topic: {config_topic} payload: {json_payload} ")
    logger.info("📡 HA Discovery: Sensors registered")

# --- PROXY HANDLER ---
class BresserProxy(http.server.BaseHTTPRequestHandler):
    # Answer like a regular HTTP/1.1 server; every response carries a Content-Length
    protocol_version = "HTTP/1.1"
    # Socket timeout so a stalled station cannot block the server
    timeout = 15
    # Buffer the whole response and send it in one go (one TLS record), like a regular server
    wbufsize = 65536

    def do_GET(self):
        self._handle()

    def do_POST(self):
        self._handle()

    def _handle(self):
        length = int(self.headers.get('Content-Length') or 0)
        body = self.rfile.read(length) if length else None

        logger.debug(f"Station request: {self.command} {redact(self.path)} from {self.client_address[0]}")
        logger.debug(f"Station headers: {dict(self.headers)}")
        if body:
            logger.debug(f"Station body: {redact(repr(body[:DEBUG_BODY_LIMIT]))}")

        # Parse incoming station data (query string, or form body on POST)
        query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        if body and not query:
            query = urllib.parse.parse_qs(body.decode('utf-8', errors='replace'))
        data = self._parse(query)

        if data:
            logger.info(f"Captured data for Station {data.get('station_id')}")
            mqtt_bridge.set_station(str(data['station_id']))
            mqtt_bridge.publish(data)

        # Relay to the official ProWeatherLive server
        self._relay(body)

    def _parse(self, params):
        """Map Bresser query parameters to readable sensor names."""
        # Note: Bresser often sends 'temp' instead of 'tp1tm' depending on firmware
        mapping = {
            'tmi': 'indoor_temp', 'hui': 'indoor_humidity',
            'relbi': 'pressure_rel', 'absbi': 'pressure_abs',
            'temp': 'outdoor_temp', 'hum': 'outdoor_humidity', 
            'tp1tm': 'outdoor_temp', 'tp1hu': 'outdoor_humidity',
            'tp1wdir': 'wind_direction', 'wdir': 'wind_direction',
            'tp1wsp': 'wind_speed', 'wind': 'wind_speed',
            'tp1wgu': 'wind_gust', 'gust': 'wind_gust',
            'tp1rinrte': 'rain_rate', 'rain': 'rain_rate',
            'tp1rindaly': 'rain_daily', 'dailyrain': 'rain_daily',
            'tp1uvi': 'uv_index', 'uv': 'uv_index',
            'tp1sod': 'solar_radiation', 'solarradiation': 'solar_radiation',
            'tp1bt': 'battery_ok', 'wsid': 'station_id'
        }
        res = {}
        for b_key, r_key in mapping.items():
            if b_key in params:
                try:
                    val = params[b_key][0]
                    res[r_key] = float(val) if '.' in val else int(val)
                except (ValueError, IndexError):
                    res[r_key] = params[b_key][0]
        
        # Requests carrying only the station id (e.g. forecast polls) hold no sensor data
        return res if 'station_id' in res and len(res) > 1 else None

    def _relay(self, body):
        """Transparently forward the request to the real server to keep cloud features working."""
        # Pass the station's own headers on, so the cloud answers exactly as it would without the bridge.
        # 'identity' keeps the body uncompressed, so it can be returned byte for byte.
        headers = {k: v for k, v in self.headers.items() if k.lower() not in HOP_HEADERS}
        headers['Accept-Encoding'] = 'identity'
        try:
            r = requests.request(self.command, f"{REAL_SERVER_URL}{self.path}", headers=headers,
                                 data=body, timeout=RELAY_TIMEOUT, allow_redirects=False)
        except Exception as e:
            logger.error(f"Relay error (Cloud unreachable?): {e}")
            self._respond(200, [('Content-Type', 'text/plain')], b"success")
            return

        logger.info(f"Relay: {self.command} {urllib.parse.urlparse(self.path).path} -> "
                    f"{r.status_code}, {len(r.content)} bytes")
        logger.debug(f"Cloud headers: {dict(r.headers)}")
        logger.debug(f"Cloud body: {r.content[:DEBUG_BODY_LIMIT]!r}")

        # Mirror the cloud's framing: the station firmware expects a chunked body where the cloud sends one
        chunked = 'chunked' in r.headers.get('Transfer-Encoding', '').lower()
        upstream = [(k, v) for k, v in r.headers.items() if k.lower() not in HOP_HEADERS]
        self._respond(r.status_code, upstream, r.content, chunked)

        if urllib.parse.urlparse(self.path).path == FORECAST_PATH and r.status_code == 200:
            # Send the buffered answer now, so the sync is only reported once the station really got it
            self.wfile.flush()
            synced = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec='seconds')
            logger.info(f"Forecast delivered to the station ({synced})")
            mqtt_bridge.publish_value('forecast_sync', synced)

    def _respond(self, status, headers, payload, chunked=False):
        """Answer like the cloud does: its headers only (no extra Server header) and the same framing.

        The cloud sends e.g. "content-type, date, connection: close, transfer-encoding: chunked" and the
        body as one chunk ("2a8\r\n<body>\r\n0\r\n\r\n"). The station did not accept the same body
        sent with Content-Length instead.
        """
        self.send_response_only(status)
        if 'date' not in {k.lower() for k, _ in headers}:
            self.send_header('date', self.date_time_string())
        for k, v in headers:
            self.send_header(k, v)
        # The station asks for "Connection: close", the cloud confirms it
        self.send_header('connection', 'close')
        self.close_connection = True
        if chunked:
            self.send_header('transfer-encoding', 'chunked')
            self.end_headers()
            if payload:
                self.wfile.write(f"{len(payload):x}\r\n".encode() + payload + b"\r\n")
            self.wfile.write(b"0\r\n\r\n")
        else:
            self.send_header('content-length', str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    def log_message(self, format, *args): return

# --- TLS SERVER ---
class BridgeServer(http.server.HTTPServer):
    """HTTPS server that does the TLS handshake per connection, so failed handshakes are logged."""

    def __init__(self, address, handler, ssl_context):
        self.ssl_context = ssl_context
        super().__init__(address, handler)

    def get_request(self):
        sock, addr = self.socket.accept()
        sock.settimeout(BresserProxy.timeout)
        try:
            conn = self.ssl_context.wrap_socket(sock, server_side=True)
        except (ssl.SSLError, OSError) as e:
            logger.warning(f"TLS handshake with {addr[0]} failed: {e}")
            sock.close()
            raise
        logger.debug(f"TLS: {addr[0]} connected with {conn.version()} {conn.cipher()[0]}")
        return conn, addr

def log_sni(ssl_sock, server_name, ssl_ctx):
    """Log which host name the client asked for (helps to see what the station contacts)."""
    logger.debug(f"TLS: client requested server name {server_name!r}")

if __name__ == "__main__":
    if not os.path.exists(CERT_FILE):
        logger.critical(f"Certificate missing at {CERT_FILE}!")
        sys.exit(1)
    
    mqtt_bridge.start()
    
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    # Support older station TLS handshake if necessary
    ctx.set_ciphers('DEFAULT@SECLEVEL=1')
    ctx.load_cert_chain(CERT_FILE)
    ctx.sni_callback = log_sni
    server = BridgeServer(('', LISTEN_PORT), BresserProxy, ctx)
    
    # Python runs as PID 1 in the container, which ignores SIGTERM without an explicit handler
    def stop(signum, frame):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, stop)

    logger.info(f"🚀 Bresser Bridge v{APP_VERSION}: Listening on port {LISTEN_PORT}...")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        logger.info("Shutting down...")
        server.server_close()