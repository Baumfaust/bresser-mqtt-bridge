#!/bin/bash
# Use the version from env, fallback to 'unknown'
VERSION=${APP_VERSION:-unknown}
CERT_DIR=${CERT_DIR:-/app/certs}
CERT_FILE="$CERT_DIR/server.pem"
LISTEN_PORT=${LISTEN_PORT:-443}
ENABLE_ARP=${ENABLE_ARP:-true}

# Own chains, so the host's (and Docker's) rules are never flushed
NAT_CHAIN=BRESSER_PREROUTING
FWD_CHAIN=BRESSER_FORWARD

echo "🚀 Starting Bresser-Local-Bridge v${VERSION}..."

# 1. SSL Certificate Handling
if [ ! -f "$CERT_FILE" ]; then
    echo "🔐 Generating Self-Signed Certificate..."
    mkdir -p "$CERT_DIR"
    openssl req -new -x509 -keyout "$CERT_FILE" -out "$CERT_FILE" -days 3650 -nodes -subj "/CN=api.proweatherlive.net" 2>/dev/null
fi

# 2. Network Preparation
# Remove our chains and the jumps into them (also leftovers of a killed container)
remove_rules() {
    while iptables -t nat -D PREROUTING -j "$NAT_CHAIN" 2>/dev/null; do :; done
    iptables -t nat -F "$NAT_CHAIN" 2>/dev/null
    iptables -t nat -X "$NAT_CHAIN" 2>/dev/null
    while iptables -D FORWARD -j "$FWD_CHAIN" 2>/dev/null; do :; done
    iptables -F "$FWD_CHAIN" 2>/dev/null
    iptables -X "$FWD_CHAIN" 2>/dev/null
}

if [ "$ENABLE_ARP" = "true" ]; then
    : "${TARGET_IP:?TARGET_IP must be set}" "${ROUTER_IP:?ROUTER_IP must be set}" "${INTERFACE:?INTERFACE must be set}"

    remove_rules
    # Docker already enables forwarding on its hosts; this is a no-op there
    sysctl -q -w net.ipv4.ip_forward=1
    # Without this the host tells the station via ICMP to talk to the router directly
    OLD_REDIRECTS=$(sysctl -n "net.ipv4.conf.$INTERFACE.send_redirects")
    sysctl -q -w "net.ipv4.conf.$INTERFACE.send_redirects=0"

    # Only the station's HTTPS traffic goes to the Python bridge
    iptables -t nat -N "$NAT_CHAIN"
    iptables -t nat -A "$NAT_CHAIN" -s "$TARGET_IP" -p tcp --dport 443 -j REDIRECT --to-port "$LISTEN_PORT"
    iptables -t nat -I PREROUTING 1 -j "$NAT_CHAIN"

    # Everything else from the station is forwarded to the router as before.
    # Answers go from the router straight to the station (only the station is spoofed).
    iptables -N "$FWD_CHAIN"
    iptables -A "$FWD_CHAIN" -s "$TARGET_IP" -j ACCEPT
    iptables -A "$FWD_CHAIN" -d "$TARGET_IP" -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT
    iptables -I FORWARD 1 -j "$FWD_CHAIN"

    echo "🌐 Network Routing & IPTables configured."
fi

# 3. Cleanup Function
cleanup() {
    trap - SIGINT SIGTERM EXIT
    echo "🛑 Cleaning up network..."
    [ -n "$PY_PID" ] && kill "$PY_PID" 2>/dev/null && wait "$PY_PID" 2>/dev/null
    if [ -n "$ARP_PID" ]; then
        # arpspoof re-announces the real router MAC to the station before it exits
        kill "$ARP_PID" 2>/dev/null
        wait "$ARP_PID" 2>/dev/null
    fi
    if [ "$ENABLE_ARP" = "true" ]; then
        remove_rules
        [ -n "$OLD_REDIRECTS" ] && sysctl -q -w "net.ipv4.conf.$INTERFACE.send_redirects=$OLD_REDIRECTS"
    fi
    echo "✅ Rules removed. Exit."
    exit 0
}
trap cleanup SIGINT SIGTERM EXIT

# 4. Unidirektionales ARP-Spoofing (Nur Station besprechen)
# Wir sagen der STATION, dass wir der ROUTER sind.
if [ "$ENABLE_ARP" = "true" ]; then
    echo "😈 Spoofing Target: $TARGET_IP thinking we are $ROUTER_IP"
    arpspoof -i "$INTERFACE" -t "$TARGET_IP" "$ROUTER_IP" > /dev/null 2>&1 &
    ARP_PID=$!
fi

# 5. Start Python Bridge
# Runs in the background, so bash can react to SIGTERM (a foreground child would delay the trap)
echo "🐍 Starting Python Bridge..."
python3 -u main.py &
PY_PID=$!
wait "$PY_PID"
