# Bresser Weather Station MQTT Bridge 🌦️🛰️

A local bridge for Bresser/CCL weather stations. This project intercepts HTTPS traffic from your station and forwards it to Home Assistant via MQTT, keeping your data local while maintaining cloud functionality for the console's forecast.

## 📡 Compatibility & Hardware
This bridge was developed and successfully tested with the following hardware:
- BRESSER 6-Tage 4CAST PRO SF WLAN-Wetterstation 7-in-1 solar (Model: **7003220**)

Since many Bresser and CCL electronics stations use the same communication protocol `proweatherlive.net`, this bridge is likely compatible with other models as well.

## 🚀 Features

- **100% Local Data**: No cloud dependency for your automation 🏠.
- **Homeassistant Auto-Discovery**: Sensors appear automatically in Home Assistant with correct units and device classes 🤖.
- **Transparent Proxy**: Maintains console functionality (forecasts/icons) by relaying traffic to the original servers 🔄.
- **Persistent MQTT**: High-performance connection handling with automatic reconnection logic .
- **Dockerized**: Easy deployment on any Linux-based system (Arch, Debian, Raspberry Pi) 🐳.

## 🛠 How it Works

1. **Local DNS entry**: Your local DNS server (e.g. AdGuard Home or Pi-hole) answers `api.proweatherlive.net` with the IP of the bridge host, for the station only. No changes to the network or the host firewall are needed.
2. **TLS termination**: The station connects to the bridge on port 443. The bridge uses a self-signed certificate, which the station's firmware accepts.
3. **MQTT Bridge**: Extracted sensor data is published as a JSON payload to your MQTT broker.
4. **Relay**: The request is forwarded to the real ProWeatherLive server and its answer (e.g. the forecast) is passed back to the station. If the cloud is unreachable, the station still gets a `success` answer and the data still reaches MQTT.

### DNS entry (AdGuard Home)
In AdGuard Home under *Filters → Custom filtering rules* (replace the IPs with your bridge host and your station):

```
||api.proweatherlive.net^$dnsrewrite=192.168.1.2,client=192.168.1.121
```

`client=` limits the rewrite to the station. The bridge host itself must keep resolving the real address, otherwise the relay would loop back to the bridge. The station must use this DNS server (usually handed out by the router via DHCP).

## 🔐 Security & Secrets
All site-specific settings (MQTT broker and credentials) live in a `.env` file that is **not** tracked by Git. `docker-compose.yml` loads it via `env_file: .env`.

Note: The `.gitignore` file is already configured to exclude `.env` and the `certs/` folder from being tracked by Git.

## 📦 Installation & Setup

### 1. Prerequisites
Ensure you have **Docker** and **Docker Compose** installed on your host system.

### 2. Clone the Repository
```bash
git clone https://github.com/Baumfaust/bresser-mqtt-bridge.git
cd bresser-mqtt-bridge
```

### 3. Configuration
Copy the example file and adjust it to your network:
```bash
cp .env.example .env
```
- `MQTT_BROKER`, `MQTT_PORT`, `MQTT_USER`, `MQTT_PASS`: your MQTT broker (e.g., Mosquitto).
- `MQTT_TOPIC`: state topic for the sensor data.

### 4. Build and Deploy
Build the image locally:

```bash
# Build the Docker image
docker compose build

# Start the bridge in detached mode
docker compose up -d
```

### 5. Verify the Connection
Check the logs to ensure everything is running correctly:
```bash
docker logs -f bresser_mqtt_bridge
```
You should see `✅ MQTT: Connected successfully` and `🚀 Bresser Bridge v<version>: Listening on port 443...`.
For diagnosis set `LOG_LEVEL=DEBUG` in `.env`: the log then shows every request of the station and the cloud's answer.

## 📊 Supported Sensors
- 🌡️ Temperature: Indoor & Outdoor
- 💧 Humidity: Indoor & Outdoor
- 🎈 Pressure: Relative air pressure
- 💨 Wind: Speed and Gusts
- 🌧️ Rain: Hourly and Daily rates
- ☀️ Solar: UV Index and Solar Radiation
- 🔋 System: Battery status and Station ID

## 🛠 Troubleshooting
- **No requests in the log**: Check in the DNS server's query log that the station asks it at all and gets the bridge host's IP for `api.proweatherlive.net`. Restart the station afterwards, it may cache the old address.
- **Port 443 Conflict**: The bridge needs port 443 on the host, because the station always connects to 443. Another service (like Nginx) on 443 must be moved, or must forward the station's requests.
- **`TLS handshake with … failed`**: The station rejects the certificate for that connection. Set `LOG_LEVEL=DEBUG` to see the requested host name.

## 🧪 Tests
See [docs/TESTING.md](docs/TESTING.md) for the automated tests and the test procedure with the real station.

---
**Disclaimer**: This project is for private use in local networks only.
