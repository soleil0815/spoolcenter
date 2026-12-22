#!/bin/sh
# Runs an image with rootless Podman, once as a systemd service from podman/spoolcenter.container
# (Quadlet, host network) with tests/smoke.py, Bonjour and a restart, and once with published ports;
# both with a real print job.
# Used by CI on a throwaway runner; needs sudo for the port setting only.
#   podman-test.sh <image>
set -eu
img="${1:?usage: podman-test.sh <image>}"
[ "$(id -u)" != 0 ] || { echo "run as a normal user (rootless)"; exit 1; }
XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
DBUS_SESSION_BUS_ADDRESS="${DBUS_SESSION_BUS_ADDRESS:-unix:path=$XDG_RUNTIME_DIR/bus}"
export XDG_RUNTIME_DIR DBUS_SESSION_BUS_ADDRESS
work="$HOME/spoolcenter"
units="$HOME/.config/containers/systemd"
name=spoolcenter
printer=""

cleanup() {
  systemctl --user stop spoolcenter >/dev/null 2>&1 || true
  podman rm -f "$name" >/dev/null 2>&1 || true
  [ -z "$printer" ] || kill "$printer" 2>/dev/null || true
  sudo rm -rf "$work" "$units/spoolcenter.container"
}
trap cleanup EXIT

fail() {
  echo "::group::Container log"
  podman logs "$name" 2>&1 | grep -viE 'setup code|token' | tail -n 80 || true
  systemctl --user status spoolcenter --no-pager 2>&1 | tail -n 20 || true
  echo "::endgroup::"
  echo "::error title=Podman::$1"
  exit 1
}

# A printer on port 9109 (the smoke test leaves a queue for 9100 behind) that stores what it gets; the queue prints to it through CUPS
print_job() {
  rm -f "$HOME/printed"
  python3 -c 'import socket, sys
s = socket.socket(); s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
s.bind(("0.0.0.0", 9109)); s.listen(1); s.settimeout(120)
c, _ = s.accept(); data = b""
while True:
    part = c.recv(65536)
    if not part: break
    data += part
open(sys.argv[1], "wb").write(data)' "$HOME/printed" &
  printer=$!
  podman exec -u spool "$name" sh -c "lpadmin -p podman-test -E -v socket://$1:9109 -m raw && echo 'hello printer' | lp -d podman-test -o raw" \
    || fail "the print job was not accepted"
  wait "$printer" || fail "nothing arrived at the printer"
  printer=""
  grep -q 'hello printer' "$HOME/printed" || fail "wrong data at the printer"
  echo "--> print job arrived at the printer"
}

wait_web() {
  i=0
  until curl -fsk https://127.0.0.1:8631/healthz >/dev/null 2>&1; do
    i=$((i + 1)); [ "$i" -lt 60 ] || fail "$1"; sleep 1
  done
}

podman --version
[ "$(podman info --format '{{.Host.Security.Rootless}}')" = true ] || { echo "not rootless"; exit 1; }
sudo sysctl -q -w net.ipv4.ip_unprivileged_port_start=631
sudo loginctl enable-linger "$(id -un)"

echo "=== systemd service (Quadlet), host network ==="
mkdir -p "$work/data" "$units"
# the image under test instead of the published one
sed -e "s|^Image=.*|Image=$img|" -e '/^AutoUpdate=/d' podman/spoolcenter.container > "$units/spoolcenter.container"
systemctl --user daemon-reload
systemctl --user start spoolcenter || fail "the service did not start"
sudo python3 tests/smoke.py https://127.0.0.1:8631 "$work/data" || fail "smoke test"
print_job 127.0.0.1
podman exec "$name" avahi-daemon -c || fail "avahi (Bonjour) is not running"
echo "--> Bonjour announcements run"
systemctl --user restart spoolcenter || fail "restart"
wait_web "not back after a restart"
podman exec "$name" lpstat -p podman-test >/dev/null || fail "queues are gone after a restart"
echo "--> restart keeps the queues"
systemctl --user stop spoolcenter
sudo rm -rf "$work"

echo "=== published ports, own network ==="
mkdir -p "$work/data"
podman run -d --name "$name" --init --security-opt no-new-privileges -e BONJOUR=false \
  -p 631:631 -p 8631:8631 -v "$work/data:/data" "$img" >/dev/null || fail "podman run"
# not the smoke test: it checks what only applies when 127.0.0.1 really is this machine
wait_web "web interface not reachable over the published port"
curl -fs http://127.0.0.1:631/ >/dev/null || fail "printing port not reachable"
[ "$(podman inspect --format '{{.State.Running}}' "$name")" = true ] || fail "container stopped"
podman exec "$name" /opt/spoolcenter/docker/cluster-check.sh 8631 || fail "health check"
# the address of this machine means the container itself there; Podman has a name for the host
print_job host.containers.internal
echo "::notice title=Podman::rootless Podman $(podman version --format '{{.Client.Version}}') works: systemd service and published ports"
