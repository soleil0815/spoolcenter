#!/bin/sh
# Redundancy test: two containers of an image on a throwaway Docker network with a floating address,
# then tests/cluster_e2e.py (sync, standby read-only, failover, no taking back, Bonjour only on the
# active server). Used by CI – never against real servers.
#   cluster-test.sh <image>
set -eu
img="${1:?usage: cluster-test.sh <image>}"
net="spoolcenter-cluster-$$"
subnet="172.31.240"
key="ci-cluster-key-$(od -An -N16 -tx1 /dev/urandom | tr -d ' \n')"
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
run() {  # run <name> <ip> <role> <peer ip> <data>
  docker run -d --name "$1" --hostname "$1" --network "$net" --ip "$2" --init --cap-add NET_ADMIN \
    -e BONJOUR=true -e CLUSTER_ROLE="$3" -e CLUSTER_PEER="$4" -e CLUSTER_KEY="$key" \
    -e CLUSTER_VIP="$subnet.100/24" -e CLUSTER_SYNC_INTERVAL=5 -v "$5:/data" "$img" >/dev/null
}
run "$a" "$subnet.11" primary "$subnet.12" "$data_a"
run "$b" "$subnet.12" secondary "$subnet.11" "$data_b"

rc=0
sudo python3 tests/cluster_e2e.py --a "http://$subnet.11:8631" --b "http://$subnet.12:8631" \
  --vip "http://$subnet.100:8631" --data-a "$data_a" --data-b "$data_b" \
  --stop-a "docker stop -t 20 $a >/dev/null" --start-a "docker start $a >/dev/null" || rc=$?

if [ "$rc" = 0 ]; then
  # Bonjour only on the active server (B after the switch)
  sleep 7
  if ! docker exec "$b" avahi-daemon -c; then
    echo "::error title=Redundancy test::avahi does not run on the active server"; rc=1
  fi
  if docker exec "$a" avahi-daemon -c; then
    echo "::error title=Redundancy test::avahi runs on the standby server"; rc=1
  fi
fi
if [ "$rc" != 0 ]; then
  for c in "$a" "$b"; do
    echo "::group::Container log $c"
    docker logs "$c" 2>&1 | grep -viE 'setup code|token|key' | tail -n 80
    echo "::endgroup::"
  done
  echo "::error title=Redundancy test::failed – see the container logs above"
  exit 1
fi
echo "OK – Bonjour follows the active server"
