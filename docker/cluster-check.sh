#!/bin/sh
# Spool Center – redundancy: keepalived health check (POSIX sh).
#   cluster-check.sh <web port>
# Healthy when the web interface answers and CUPS runs (GET /healthz). An unhealthy server gives up
# the floating address, so clients print on the partner. Also the container's health check.
# HTTPS first (the server's own, often self-signed certificate is not checked: this is a local
# question to itself), plain HTTP when WEB_HTTPS=false.
port="${1:-8631}"
case "$port" in ''|*[!0-9]*) exit 1 ;; esac
exec /usr/bin/python3 -c 'import ssl, sys, urllib.request
ctx = ssl._create_unverified_context()
# straight to the local server, never through a proxy from the environment
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPSHandler(context=ctx))
for url in ("https://127.0.0.1:%s/healthz", "http://127.0.0.1:%s/healthz"):
    try:
        opener.open(url % sys.argv[1], timeout=3)
        sys.exit(0)
    except ssl.SSLError:
        continue
    except Exception:
        sys.exit(1)
sys.exit(1)' "$port" >/dev/null 2>&1
