"""Container start: entrypoint.sh, image and compose setup, shutdown (T-E*).

openssl and python3 are replaced by small scripts that only log their calls. Former network tools
(iptables, sysctl, arpspoof) are stubbed too, to prove they are no longer called.
"""
import os
import re
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
BASH = shutil.which("bash")

LOGGING_STUB = 'echo "$(basename "$0") $*" >> "$STUB_LOG"\n'
STUBS = {
    "openssl": LOGGING_STUB + 'while [ $# -gt 0 ]; do [ "$1" = "-out" ] && echo cert > "$2"; shift; done',
    "python3": LOGGING_STUB,
    "iptables": LOGGING_STUB,
    "sysctl": LOGGING_STUB,
    "arpspoof": LOGGING_STUB,
}


@pytest.fixture
def env(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name, body in STUBS.items():
        stub = bin_dir / name
        stub.write_text("#!/bin/bash\n" + body + "\n", newline="\n")
        stub.chmod(0o755)
    return {
        "PATH": f"{bin_dir.as_posix()}:/usr/bin:/bin",
        "STUB_LOG": (tmp_path / "calls.log").as_posix(),
        "CERT_DIR": (tmp_path / "certs").as_posix(),
        "APP_VERSION": "test",
    }


def run_entrypoint(env):
    proc = subprocess.run([BASH, (ROOT / "entrypoint.sh").as_posix()], env=env, cwd=ROOT, capture_output=True,
                          text=True, encoding="utf-8", timeout=15)
    log = Path(env["STUB_LOG"])
    return proc, log.read_text().splitlines() if log.exists() else []


@pytest.mark.skipif(BASH is None, reason="bash not available")
def test_starts_bridge_without_network_changes(env):
    """T-E01: only the certificate and the bridge are started; no iptables, sysctl or arpspoof."""
    proc, calls = run_entrypoint(env)

    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert calls[-1] == "python3 -u main.py"
    assert not any(c.startswith(("iptables", "sysctl", "arpspoof")) for c in calls)


def test_python_replaces_the_shell():
    """T-E02: python is started with exec, so it gets docker stop's SIGTERM directly."""
    assert re.search(r"^exec python3 -u main\.py$", (ROOT / "entrypoint.sh").read_text(encoding="utf-8"), re.M)


@pytest.mark.skipif(BASH is None, reason="bash not available")
def test_certificate_is_created_once(env):
    """T-E03: a missing certificate is generated, an existing one is kept."""
    _, calls = run_entrypoint(env)
    assert any(c.startswith("openssl req") for c in calls)

    Path(env["STUB_LOG"]).unlink()
    _, calls = run_entrypoint(env)
    assert not any(c.startswith("openssl") for c in calls)


def test_container_needs_no_privileges():
    """T-E04: no privileged mode, no host network, only port 443 published; image has no spoofing tools."""
    compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    install = dockerfile[dockerfile.index("apt-get install"):dockerfile.index("rm -rf /var/lib/apt/lists")].split()

    assert "privileged" not in compose
    assert "network_mode" not in compose
    assert '- "443:443"' in compose
    # Own resolvers: the relay must never resolve the cloud host to the bridge itself
    assert re.search(r"^    dns:\n      - \d", compose, re.M)
    assert "openssl" in install
    for package in ("dsniff", "iptables", "procps"):
        assert package not in install


def test_sigterm_stops_bridge_quickly(cert_file):
    """T-E05: SIGTERM ends the bridge within seconds (as PID 1 it would otherwise wait for SIGKILL)."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    # raise_signal delivers a real SIGTERM to the process, also on Windows
    starter = ("import runpy, signal, threading\n"
               "threading.Timer(2, signal.raise_signal, [signal.SIGTERM]).start()\n"
               f"runpy.run_path({str(ROOT / 'main.py')!r}, run_name='__main__')\n")
    env = dict(os.environ, CERT_FILE=cert_file, LISTEN_PORT=str(port), MQTT_BROKER="127.0.0.1", MQTT_PORT="1")
    start = time.time()
    proc = subprocess.run([sys.executable, "-c", starter], env=env, capture_output=True, text=True,
                          encoding="utf-8", timeout=20)

    assert proc.returncode == 0, proc.stderr
    assert "Shutting down" in proc.stderr
    assert time.time() - start < 8
