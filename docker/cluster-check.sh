#!/bin/sh
# Spool Center – redundancy: keepalived health check (POSIX sh).
#   cluster-check.sh <web port>
# Healthy when the web interface answers and CUPS runs (GET /healthz). An unhealthy server gives up
# the floating address, so clients print on the partner.
port="${1:-8631}"
case "$port" in ''|*[!0-9]*) exit 1 ;; esac
exec /usr/bin/python3 -c 'import sys, urllib.request
urllib.request.urlopen("http://127.0.0.1:%s/healthz" % sys.argv[1], timeout=3)' "$port" >/dev/null 2>&1
