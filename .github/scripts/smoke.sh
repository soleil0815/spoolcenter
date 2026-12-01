#!/bin/sh
# Starts an image in a throwaway container (host network, test data only) and runs tests/smoke.py
# against it. Used by CI, release and security update – never against real servers.
#   smoke.sh <image>
set -eu
img="${1:?usage: smoke.sh <image>}"
data="$(mktemp -d)"
chmod 0755 "$data"   # like a normal ./data folder (mktemp creates 0700)
name="spoolcenter-smoke-$$"
cleanup() {
  docker rm -f "$name" >/dev/null 2>&1 || true
  sudo rm -rf "$data" 2>/dev/null || rm -rf "$data" 2>/dev/null || true
}
trap cleanup EXIT
# CUPS on another port, so nothing on the runner collides with it
docker run -d --name "$name" --network host --init \
  -e BONJOUR=false -e CUPS_PORT=6631 -e WEB_PORT=8631 -v "$data:/data" "$img" >/dev/null
rc=0
# the setup code file belongs to the container user: read it with sudo
sudo python3 tests/smoke.py https://127.0.0.1:8631 "$data" || rc=$?
if [ "$rc" != 0 ]; then
  echo "::group::Container log"
  docker logs "$name" 2>&1 | grep -viE 'setup code|token' | tail -n 80
  echo "::endgroup::"
  echo "::error title=Smoke test::failed – see the container log above"
  exit 1
fi
docker exec "$name" sh -c 'printf "version: %s\n" "$SPOOLCENTER_VERSION"'
