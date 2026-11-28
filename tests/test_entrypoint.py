"""entrypoint.sh with stubbed system tools (T-E*).

iptables, sysctl, arpspoof, openssl and python3 are replaced by small scripts that only log their calls,
so the network setup and cleanup can be checked on any machine with bash, without touching the host.
"""
import shutil
import subprocess
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
BASH = shutil.which("bash")
pytestmark = pytest.mark.skipif(BASH is None, reason="bash not available")

STUBS = {
    # -D succeeds only for jumps that were added before, like the real tool
    "iptables": r'''echo "iptables $*" >> "$STUB_LOG"
key=$(echo "$*" | sed -e 's/ -[DIA] / X /' -e 's/ 1 -j / -j /' -e 's/^-[DIA] /X /')
case " $* " in
  *" -I "*|*" -A "*) echo "$key" >> "$STUB_STATE" ;;
  *" -D "*|-D*) grep -qxF -e "$key" "$STUB_STATE" 2>/dev/null || exit 1
                grep -vxF -e "$key" "$STUB_STATE" > "$STUB_STATE.tmp"; mv "$STUB_STATE.tmp" "$STUB_STATE" ;;
  *" -F "*) chain="${@: -1}"
            grep -vE -e "(^| )X $chain " "$STUB_STATE" > "$STUB_STATE.tmp" 2>/dev/null; mv "$STUB_STATE.tmp" "$STUB_STATE" ;;
esac
exit 0''',
    "sysctl": r'''echo "sysctl $*" >> "$STUB_LOG"
[ "$1" = "-n" ] && echo 1
exit 0''',
    "arpspoof": r'''trap 'echo "arpspoof stopped" >> "$STUB_LOG"; exit 0' TERM
echo "arpspoof $*" >> "$STUB_LOG"
while :; do sleep 0.1; done''',
    "openssl": r'''echo "openssl $*" >> "$STUB_LOG"
while [ $# -gt 0 ]; do [ "$1" = "-out" ] && echo cert > "$2"; shift; done''',
    # $PPID is the entrypoint's bash; the test sends SIGTERM there, like docker stop does
    "python3": r'''trap 'echo "python stopped" >> "$STUB_LOG"; exit 0' TERM
echo "$PPID" > "$STUB_PID"
echo "python3 $*" >> "$STUB_LOG"
[ -n "$STUB_PY_EXIT" ] && exit "$STUB_PY_EXIT"
while :; do sleep 0.1; done''',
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
        "STUB_STATE": (tmp_path / "rules.state").as_posix(),
        "STUB_PID": (tmp_path / "entry.pid").as_posix(),
        "CERT_DIR": (tmp_path / "certs").as_posix(),
        "APP_VERSION": "test",
        "TARGET_IP": "192.168.178.110",
        "ROUTER_IP": "192.168.178.1",
        "INTERFACE": "enp1s0",
        "ENABLE_ARP": "true",
    }


def run(env, stop=True, timeout=15):
    """Start entrypoint.sh, optionally send SIGTERM once python runs, return (exit code, output, calls)."""
    proc = subprocess.Popen([BASH, (ROOT / "entrypoint.sh").as_posix()], env=env, cwd=ROOT,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8")
    pid_file = Path(env["STUB_PID"])
    deadline = time.time() + timeout
    while not pid_file.exists() and proc.poll() is None and time.time() < deadline:
        time.sleep(0.05)
    if stop and proc.poll() is None:
        # bash's own kill, so the signal also reaches the script under Git Bash on Windows
        subprocess.run([BASH, "-c", f"kill -TERM {pid_file.read_text().strip()}"], env=env, check=True)
    out, _ = proc.communicate(timeout=timeout)
    calls = Path(env["STUB_LOG"]).read_text().splitlines()
    return proc.returncode, out, calls


def test_host_chains_are_never_flushed(env):
    """T-E01: the old version ran 'iptables -t nat -F PREROUTING' / '-F FORWARD' and broke Docker's rules."""
    _, _, calls = run(env)
    for call in calls:
        assert not call.endswith(("-F PREROUTING", "-F FORWARD")), call
        assert " -X PREROUTING" not in call and " -X FORWARD" not in call


def test_redirect_only_for_station(env):
    """T-E02: only the station's HTTPS traffic is redirected to the bridge."""
    _, _, calls = run(env)
    assert ("iptables -t nat -A BRESSER_PREROUTING -s 192.168.178.110 -p tcp --dport 443 "
            "-j REDIRECT --to-port 443") in calls
    assert "iptables -t nat -I PREROUTING 1 -j BRESSER_PREROUTING" in calls
    assert "iptables -I FORWARD 1 -j BRESSER_FORWARD" in calls
    assert not any("REDIRECT" in c and "-s 192.168.178.110" not in c for c in calls)


def test_listen_port_is_used_for_redirect(env):
    """T-E03: LISTEN_PORT moves the bridge off port 443 (e.g. when 443 is taken on the host)."""
    env["LISTEN_PORT"] = "8443"
    _, _, calls = run(env)
    assert any(c.endswith("-j REDIRECT --to-port 8443") for c in calls)


def test_sigterm_cleans_up_everything(env):
    """T-E04: docker stop removes all rules, stops arpspoof and python and restores send_redirects."""
    code, out, calls = run(env)

    assert code == 0, out
    assert "python stopped" in calls
    assert "arpspoof stopped" in calls
    assert "iptables -t nat -X BRESSER_PREROUTING" in calls[calls.index("python stopped"):]
    assert "iptables -X BRESSER_FORWARD" in calls[calls.index("python stopped"):]
    assert calls[-1] == "sysctl -q -w net.ipv4.conf.enp1s0.send_redirects=1"
    assert Path(env["STUB_STATE"]).read_text().strip() == "", "jump rules left behind"
    assert "✅ Rules removed. Exit." in out


def test_python_crash_also_cleans_up(env):
    """T-E05: if the bridge dies on its own, the rules are removed too (station keeps working)."""
    env["STUB_PY_EXIT"] = "1"
    _, _, calls = run(env, stop=False)

    assert "arpspoof stopped" in calls
    assert Path(env["STUB_STATE"]).read_text().strip() == ""


def test_leftovers_of_killed_container_are_removed(env):
    """T-E06: jumps left by a SIGKILLed container are deleted before new ones are added (no duplicates)."""
    Path(env["STUB_STATE"]).write_text("-t nat X PREROUTING -j BRESSER_PREROUTING\n", newline="\n")
    _, _, calls = run(env)
    first_add = calls.index("iptables -t nat -I PREROUTING 1 -j BRESSER_PREROUTING")
    assert "iptables -t nat -D PREROUTING -j BRESSER_PREROUTING" in calls[:first_add]


def test_arp_disabled_touches_no_network(env):
    """T-E07: ENABLE_ARP=false (e.g. later with a local DNS entry) starts only the bridge."""
    env["ENABLE_ARP"] = "false"
    code, _, calls = run(env)

    assert code == 0
    assert not any(c.startswith(("iptables", "sysctl", "arpspoof")) for c in calls)


def test_missing_target_ip_fails_early(env):
    """T-E08: without TARGET_IP the script aborts before changing anything."""
    del env["TARGET_IP"]
    code, out, calls = run(env, stop=False)

    assert code != 0
    assert "TARGET_IP must be set" in out
    assert not any(c.startswith(("iptables", "arpspoof", "python3")) for c in calls)


def test_certificate_is_created_once(env):
    """T-E09: a missing certificate is generated, an existing one is kept."""
    _, _, calls = run(env)
    assert any(c.startswith("openssl req") for c in calls)

    Path(env["STUB_LOG"]).unlink()
    Path(env["STUB_PID"]).unlink()
    _, _, calls = run(env)
    assert not any(c.startswith("openssl") for c in calls)
