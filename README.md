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

This bridge utilizes several networking techniques to "liberate" your weather data:

1. **ARP Spoofing**: The server acts as a gateway for the station to intercept outgoing traffic.
2. **SSL Interception**: A Python-based proxy uses a self-signed certificate to decrypt the station's data (exploiting the lack of certificate validation in IoT firmware).
3. **MQTT Bridge**: Extracted sensor data is published as a JSON payload to your MQTT broker.

## 🔐 Security & Secrets
All site-specific settings (IPs, interface, MQTT credentials) live in a `.env` file that is **not** tracked by Git. `docker-compose.yml` loads it via `env_file: .env`.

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
- `TARGET_IP`: The local IP of your Bresser Weather Station.
- `ROUTER_IP`: Your network gateway (Router) IP.
- `INTERFACE`: The network interface of your server (e.g., `eth0` or `enp1s0`).
- `LISTEN_PORT` (optional, default 443): local port of the bridge, if 443 is already used on the host.

### 4. Build and Deploy
Since this project uses a custom entrypoint and system tools, you need to build the image locally:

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
- **Permission Denied**: The bridge requires `privileged: true` to manipulate `iptables`.
- **Port 443 Conflict**: If another service (like Nginx) uses port 443 on the host, set `LISTEN_PORT` (e.g. `8443`). The station's traffic is redirected there.
- **Data Gap**: If sensors stop updating, verify your ARP spoofing status in the logs.

## 🧪 Tests
See [docs/TESTING.md](docs/TESTING.md) for the automated tests and the test procedure with the real station.

---
**Disclaimer**: This project is for private use in local networks only.
