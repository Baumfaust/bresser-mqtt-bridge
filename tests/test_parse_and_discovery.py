"""Parameter mapping and Home Assistant discovery (T-M*, T-D*)."""
import json
import urllib.parse

import main

# From the Home Assistant docs (MQTT device schema, sensor device classes and units).
# Hand-maintained: update when HA adds keys or units.
HA_DEVICE_KEYS = {"identifiers", "connections", "configuration_url", "hw_version", "manufacturer", "model",
                  "model_id", "name", "serial_number", "suggested_area", "sw_version", "via_device"}
HA_UNITS = {
    "temperature": {"°C", "°F", "K"},
    "humidity": {"%"},
    "pressure": {"hPa", "mbar", "kPa", "Pa", "bar", "cbar", "inHg", "psi", "mmHg"},
    "wind_speed": {"m/s", "km/h", "mph", "kn", "ft/s", "Beaufort"},
    "precipitation_intensity": {"mm/h", "mm/d", "in/h", "in/d"},
    "precipitation": {"mm", "cm", "in"},
    "irradiance": {"W/m²", "BTU/(h⋅ft²)"},
}
HA_STATE_CLASSES = {"measurement", "total", "total_increasing"}


def parse(query):
    return main.BresserProxy._parse(None, urllib.parse.parse_qs(query))


def test_mapping_numbers_and_station_id():
    """T-M01: numbers become int/float, the station id stays a string."""
    assert parse("wsid=ABC&tmi=21.5&hui=40&tp1tm=-3.2") == {
        "station_id": "ABC", "indoor_temp": 21.5, "indoor_humidity": 40, "outdoor_temp": -3.2}


def test_mapping_firmware_aliases():
    """T-M02: both naming schemes (temp / tp1tm etc.) end up in the same field."""
    assert parse("wsid=A&temp=10.0&wind=3.4") == parse("wsid=A&tp1tm=10.0&tp1wsp=3.4")


def test_mapping_without_station_id_is_ignored():
    """T-M03: requests without wsid are not treated as sensor data."""
    assert parse("tmi=21.5") is None


def test_mapping_keeps_unparsable_values_as_text():
    """T-M04: odd values do not crash the bridge."""
    assert parse("wsid=A&tmi=n/a")["indoor_temp"] == "n/a"


def test_every_mapped_field_has_a_discovery_entry():
    """T-D01: no measurement is published without a matching HA sensor (and vice versa)."""
    query = "&".join(f"{k}=1" for k in ["wsid", "tmi", "hui", "relbi", "absbi", "tp1tm", "tp1hu", "tp1wdir",
                                       "tp1wsp", "tp1wgu", "tp1rinrte", "tp1rindaly", "tp1uvi", "tp1sod", "tp1bt"])
    fields = set(parse(query)) - {"station_id"}
    # forecast_sync is set by the bridge itself, not sent by the station
    assert fields == {s["id"] for s in main.SENSORS} - {"forecast_sync"}


def test_discovery_device_uses_only_ha_keys():
    """T-D02: HA rejects the whole config on unknown device keys (old bug: mqtt_bridge_sw_version)."""
    for _, payload in main.build_discovery():
        assert set(payload["device"]) <= HA_DEVICE_KEYS
        assert payload["device"]["sw_version"] == main.APP_VERSION


def test_discovery_units_match_device_class():
    """T-D03: unit fits the device class (old bug: illuminance with W/m², battery without %)."""
    for _, payload in main.build_discovery():
        if payload.get("device_class") == "timestamp":
            assert "unit_of_measurement" not in payload and "state_class" not in payload
        elif "device_class" in payload:
            assert payload["device_class"] in HA_UNITS, payload["device_class"]
            assert payload.get("unit_of_measurement") in HA_UNITS[payload["device_class"]], payload["name"]


def test_discovery_state_classes():
    """T-D04: numeric sensors have a valid state_class, so HA keeps long-term statistics."""
    for _, payload in main.build_discovery():
        if "state_class" in payload:
            assert payload["state_class"] in HA_STATE_CLASSES
    by_id = {p["unique_id"]: p for _, p in main.build_discovery()}
    assert by_id["bresser_ws_rain_daily"]["state_class"] == "total_increasing"
    assert by_id["bresser_ws_outdoor_temp"]["state_class"] == "measurement"


def test_discovery_topics_ids_and_state_topics():
    """T-D05: unique topics/ids; each sensor reads its own value topic, no template, expires when stale.

    Found in HA: with one JSON topic and value_json templates, every message without the outdoor
    values (outdoor sensor reconnecting) logged a template warning per sensor.
    """
    configs = main.build_discovery()
    topics = [t for t, _ in configs]
    ids = [p["unique_id"] for _, p in configs]

    assert len(set(topics)) == len(topics) == len(main.SENSORS)
    assert len(set(ids)) == len(ids)
    for (topic, payload), sensor in zip(configs, main.SENSORS):
        assert topic == f"{main.DISCOVERY_PREFIX}/sensor/bresser_{sensor['id']}/config"
        assert payload["state_topic"] == f"{main.MQTT_TOPIC}/{sensor['id']}"
        assert "value_template" not in payload
        if sensor.get("expire", True):
            assert payload["expire_after"] == main.EXPIRE_AFTER
        json.dumps(payload)


def test_publish_sends_json_and_one_topic_per_value():
    """T-D07: the JSON topic stays for other consumers; only values that were sent get a value topic."""
    sent = []

    class Client:
        def publish(self, topic, payload, qos=0, retain=False):
            sent.append((topic, payload))

    bridge = main.WeatherMQTTClient()
    bridge.client = Client()
    bridge.is_connected = True
    bridge.publish({"indoor_temp": 22.5, "indoor_humidity": 28, "station_id": "ABC"})

    assert sent[0] == (main.MQTT_TOPIC, json.dumps({"indoor_temp": 22.5, "indoor_humidity": 28, "station_id": "ABC"}))
    assert (f"{main.MQTT_TOPIC}/indoor_temp", "22.5") in sent
    assert (f"{main.MQTT_TOPIC}/indoor_humidity", "28") in sent
    assert not any(t == f"{main.MQTT_TOPIC}/outdoor_temp" for t, _ in sent)


def test_discovery_is_published_retained():
    """T-D06: configs are retained, so HA finds them again after a restart."""
    class Recorder:
        def __init__(self):
            self.calls = []

        def publish(self, topic, payload, retain=False):
            self.calls.append((topic, json.loads(payload), retain))

    rec = Recorder()
    main.send_discovery(rec)
    assert len(rec.calls) == len(main.SENSORS)
    assert all(retain for _, _, retain in rec.calls)


def test_forecast_sync_sensor():
    """T-D08: 'Last Forecast Sync' is a timestamp that never expires (the forecast is fetched rarely)."""
    by_id = {p["unique_id"]: p for _, p in main.build_discovery()}
    sync = by_id["bresser_ws_forecast_sync"]

    assert sync["device_class"] == "timestamp"
    assert sync["state_topic"] == f"{main.MQTT_TOPIC}/forecast_sync"
    assert "expire_after" not in sync
    assert "expire_after" in by_id["bresser_ws_outdoor_temp"]


def test_publish_value_is_retained():
    """T-D09: bridge values are retained, so HA shows the last sync again after a restart."""
    sent = []

    class Client:
        def publish(self, topic, payload, qos=0, retain=False):
            sent.append((topic, payload, retain))

    bridge = main.WeatherMQTTClient()
    bridge.client = Client()
    bridge.is_connected = True
    bridge.publish_value("forecast_sync", "2026-11-28T13:04:41+00:00")

    assert sent == [(f"{main.MQTT_TOPIC}/forecast_sync", "2026-11-28T13:04:41+00:00", True)]


def test_device_is_the_bridge_not_the_station():
    """T-D10: HA shows a bridge device (not a Bresser product); the relayed station is its serial number."""
    device = main.build_discovery()[0][1]["device"]

    assert device["name"] == main.DEVICE_NAME == "Bresser MQTT Bridge"
    assert device["manufacturer"] != "Bresser"
    assert device["configuration_url"] == main.PROJECT_URL
    # Kept from earlier versions, so updating does not create a second device
    assert device["identifiers"] == ["bresser_weather_station"]
    assert "serial_number" not in device

    device = main.build_discovery("PWLTEST")[0][1]["device"]
    assert device["serial_number"] == "PWLTEST"


def test_discovery_is_resent_when_the_station_changes(monkeypatch):
    """T-D11: the station ID is added to the device once known, and again only if it changes."""
    sent = []

    class Client:
        def publish(self, topic, payload, qos=0, retain=False):
            sent.append(json.loads(payload)["device"].get("serial_number"))

    bridge = main.WeatherMQTTClient()
    bridge.client = Client()
    bridge.is_connected = True
    bridge.set_station("PWLTEST")
    bridge.set_station("PWLTEST")

    assert sent == ["PWLTEST"] * len(main.SENSORS)
    bridge.set_station("PWLOTHER")
    assert sent[len(main.SENSORS):] == ["PWLOTHER"] * len(main.SENSORS)
