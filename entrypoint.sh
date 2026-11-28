#!/bin/bash
# Use the version from env, fallback to 'unknown'
VERSION=${APP_VERSION:-unknown}
CERT_DIR=${CERT_DIR:-/app/certs}
CERT_FILE="$CERT_DIR/server.pem"

echo "🚀 Starting Bresser-Local-Bridge v${VERSION}..."

# SSL Certificate Handling
if [ ! -f "$CERT_FILE" ]; then
    echo "🔐 Generating Self-Signed Certificate..."
    mkdir -p "$CERT_DIR"
    openssl req -new -x509 -keyout "$CERT_FILE" -out "$CERT_FILE" -days 3650 -nodes -subj "/CN=api.proweatherlive.net" 2>/dev/null
fi

# The station reaches the bridge through a local DNS entry (api.proweatherlive.net -> this host),
# so no network setup is needed. exec makes python PID 1, so it receives docker stop's SIGTERM directly.
echo "🐍 Starting Python Bridge..."
exec python3 -u main.py
