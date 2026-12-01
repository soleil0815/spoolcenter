#!/bin/sh
# Redundancy test: two containers of an image on a throwaway Docker network, paired through the web
# interface by tests/cluster_e2e.py (pairing code, sync, standby read-only, failover, no taking back,
# Bonjour only on the active server, new code, standby made master). Used by CI – never against real
# servers.
#   cluster-test.sh <image>
set -eu
img="${1:?usage: cluster-test.sh <image>}"
net="spoolcenter-cluster-$$"
subnet="172.31.240"
data_a="$(mktemp -d)"
data_b="$(mktemp -d)"
chmod 0755 "$data_a" "$data_b"
a="spoolcenter-a-$$"
b="spoolcenter-b-$$"
cleanup() {
  docker rm -f "$a" "$b" >/dev/null 2>&1 || true
  docker network rm "$net" >/dev/null 2>&1 || true
  sudo rm -rf "$data_a" "$data_b" 2>/dev/null || rm -rf "$data_a" "$data_b" 2>/dev/null || true
}
trap cleanup EXIT

docker network create --subnet "$subnet.0/24" "$net" >/dev/null
run() {  # run <name> <ip> <data>
  docker run -d --name "$1" --hostname "$1" --network "$net" --ip "$2" --init --cap-add NET_ADMIN \
    -e BONJOUR=true -e CLUSTER_SYNC_INTERVAL=5 -v "$3:/data" "$img" >/dev/null
}
run "$a" "$subnet.11" "$data_a"
run "$b" "$subnet.12" "$data_b"

rc=0
sudo python3 tests/cluster_e2e.py --a "https://$subnet.11:8631" --b "https://$subnet.12:8631" \
  --vip "https://$subnet.100:8631" --data-a "$data_a" --data-b "$data_b" \
  --stop-a "docker stop -t 20 $a >/dev/null" --start-a "docker start $a >/dev/null" \
  --exec-a "docker exec $a" --exec-b "docker exec $b" || rc=$?

if [ "$rc" != 0 ]; then
  for c in "$a" "$b"; do
    echo "::group::Container log $c"
    docker logs "$c" 2>&1 | grep -viE 'setup code|token|key' | tail -n 80
    echo "::endgroup::"
  done
  echo "::error title=Redundancy test::failed – see the container logs above"
  exit 1
fi
