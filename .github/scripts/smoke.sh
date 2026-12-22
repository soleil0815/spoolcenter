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
# the health check of images before 0.7.0 – kept by containers recreated with their old settings
docker exec "$name" python3 -c "import os,urllib.request;urllib.request.urlopen('http://127.0.0.1:%s/healthz' % os.environ.get('WEB_PORT','8631'), timeout=8)"
# the diagnostic package from the command line, and it must not change who owns the data
docker exec "$name" spoolcenter-diagnose --lang en
docker exec "$name" spoolcenter-diagnose --zip > "$data/diag.zip"
python3 -c 'import sys, zipfile
names = sorted(zipfile.ZipFile(sys.argv[1]).namelist())
assert names == ["README.txt", "diagnose.json", "log.txt", "summary.txt"], names' "$data/diag.zip"
owners=$(docker exec "$name" sh -c 'stat -c %U /data/app /data/app/spoolcenter.db* /data/app/log/* | sort -u')
if [ "$owners" != spool ]; then
  echo "::error title=Smoke test::files in data/app not owned by spool after spoolcenter-diagnose: $owners"
  exit 1
fi
# set up from a file: a second container that nobody clicks through
docker rm -f "$name" >/dev/null
conf="$data/conf"
sudo mkdir -p "$conf" "$data/two" && sudo chmod 0755 "$conf" "$data/two" && sudo chown "$(id -u)" "$conf"
python3 tests/configfile_e2e.py prepare "$conf" 6631
docker run --rm -v "$conf:/config:ro" --entrypoint spoolcenter-config-check "$img" /config/spoolcenter.toml
docker run -d --name "$name" --network host --init -e CONFIG_FILE=/config/spoolcenter.toml \
  -e BONJOUR=false -e CUPS_PORT=6631 -e WEB_PORT=8631 -v "$data/two:/data" -v "$conf:/config:ro" "$img" >/dev/null
if ! python3 tests/configfile_e2e.py run "$conf" 6631; then
  docker logs "$name" 2>&1 | grep -viE 'setup code' | tail -n 80
  echo "::error title=Configuration file::failed – see the container log above"
  exit 1
fi
# the automatic backup is a valid configuration file; it is written some seconds after the last change
sleep 45
sudo cp "$data/two/backup/spoolcenter.toml" "$conf/saved.toml"
sudo chmod 0644 "$conf/saved.toml"
if ! docker exec "$name" spoolcenter-config-check /config/saved.toml || ! grep -q 'name = "auto2"' "$conf/saved.toml"; then
  sudo ls -l "$data/two/backup"
  echo "::error title=Automatic backup::missing, not valid or not up to date"
  exit 1
fi
# resources after the smoke test (for the requirements in the manual)
size=$(docker image inspect --format "{{.Size}}" "$img")
mem=$(docker stats --no-stream --format '{{.MemUsage}}' "$name" 2>/dev/null || echo unknown)
used=$(sudo du -sk "$data" 2>/dev/null | cut -f1 || echo 0)
echo "::notice title=Resources::image $((size / 1048576)) MB, memory after smoke test: $mem, data folder $((used / 1024)) MB"
