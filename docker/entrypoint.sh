#!/bin/sh
# Spool Center – container start (POSIX sh)
#
# Starts dbus/avahi (Bonjour), cupsd and the web interface and watches them.
# If a service dies, the container exits so that Docker restarts it.

set -eu

DATA="${SPOOLCENTER_DATA_ROOT:-/data}"
CUPS_PORT="${CUPS_PORT:-631}"
WEB_PORT="${WEB_PORT:-8631}"
BONJOUR="${BONJOUR:-true}"
ALLOW_FROM="${ALLOW_FROM:-all}"
JOB_HISTORY="${JOB_HISTORY:-30d}"
CUPS_LOGLEVEL="${CUPS_LOGLEVEL:-warn}"
APP_USER="${APP_USER:-spool}"
APP_DIR="${APP_DIR:-/opt/spoolcenter}"
TEMPLATES="${TEMPLATES:-/opt/spoolcenter/docker}"
CUPS_SOCKET="${CUPS_SOCKET:-/run/cups/cups.sock}"

say() { printf '%s spoolcenter: %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*"; }
die() { say "ERROR: $*" >&2; exit 1; }

# --- validate input (it ends up in configuration files) ---
case "$CUPS_PORT" in ''|*[!0-9]*) die "CUPS_PORT must be a number" ;; esac
case "$WEB_PORT" in ''|*[!0-9]*) die "WEB_PORT must be a number" ;; esac
[ "$CUPS_PORT" -ge 1 ] && [ "$CUPS_PORT" -le 65535 ] || die "CUPS_PORT outside 1-65535"
[ "$WEB_PORT" -ge 1 ] && [ "$WEB_PORT" -le 65535 ] || die "WEB_PORT outside 1-65535"
[ "$CUPS_PORT" != "$WEB_PORT" ] || die "CUPS_PORT and WEB_PORT must differ"
case "$ALLOW_FROM" in ''|*[!A-Za-z0-9./:\ ,*-]*) die "ALLOW_FROM contains invalid characters" ;; esac
case "$JOB_HISTORY" in
    Yes|No) ;;
    *) printf '%s' "$JOB_HISTORY" | grep -Eq '^[0-9]{1,6}[smhdw]?$' || die "JOB_HISTORY invalid (e.g. 30d, Yes, No)" ;;
esac
case "$CUPS_LOGLEVEL" in none|emerg|alert|crit|error|warn|notice|info|debug|debug2) ;; *) die "CUPS_LOGLEVEL invalid" ;; esac
case "$BONJOUR" in
    true|1|yes) BROWSING=Yes; OWN_AVAHI=1 ;;
    host) BROWSING=Yes; OWN_AVAHI=0 ;;
    false|0|no) BROWSING=No; OWN_AVAHI=0 ;;
    *) die "BONJOUR must be true, host or false" ;;
esac
# Several networks separated by spaces or commas: one line "Allow a b c"
ALLOW_FROM=$(printf '%s' "$ALLOW_FROM" | tr ',' ' ')

# --- directories ---
SERVERROOT="$DATA/cups"
SPOOLDIR="$DATA/spool"
mkdir -p "$SERVERROOT/ppd" "$SERVERROOT/ssl" "$SPOOLDIR/tmp" "$DATA/app" "$(dirname "$CUPS_SOCKET")"
for f in raw.types raw.convs snmp.conf; do
    if [ ! -e "$SERVERROOT/$f" ] && [ -e "/etc/cups/$f" ]; then
        cp "/etc/cups/$f" "$SERVERROOT/$f"
    fi
done
chown root:lp "$SERVERROOT" "$SERVERROOT/ppd"
chmod 0755 "$SERVERROOT" "$SERVERROOT/ppd"
chown root:lp "$SERVERROOT/ssl"
chmod 0700 "$SERVERROOT/ssl"
chown root:lp "$SPOOLDIR" "$SPOOLDIR/tmp"
chmod 0710 "$SPOOLDIR"
chmod 1770 "$SPOOLDIR/tmp"
if [ -n "$APP_USER" ]; then
    chown "$APP_USER:$APP_USER" "$DATA/app"
    # The web interface must be able to reach data/app: the data folder needs the search bit
    # (a folder created with 0700, e.g. by mktemp, would lock it out)
    chmod a+x "$DATA"
fi
chmod 0700 "$DATA/app"

# --- write configuration ---
render() {
    sed -e "s|@PORT@|$CUPS_PORT|g" \
        -e "s|@SOCKET@|$CUPS_SOCKET|g" \
        -e "s|@BROWSING@|$BROWSING|g" \
        -e "s|@ALLOW@|$ALLOW_FROM|g" \
        -e "s|@HISTORY@|$JOB_HISTORY|g" \
        -e "s|@LOGLEVEL@|$CUPS_LOGLEVEL|g" \
        -e "s|@SERVERROOT@|$SERVERROOT|g" \
        -e "s|@SPOOLDIR@|$SPOOLDIR|g" \
        -e "s|@DOCROOT@|$TEMPLATES/www|g" \
        "$1" > "$2"
    chown root:lp "$2"
    chmod 0640 "$2"
}
render "$TEMPLATES/cupsd.conf.in" "$SERVERROOT/cupsd.conf"
render "$TEMPLATES/cups-files.conf.in" "$SERVERROOT/cups-files.conf"

# --- services ---
PIDS=""
stop_all() {
    for p in $PIDS; do kill "$p" 2>/dev/null || true; done
    for p in $PIDS; do wait "$p" 2>/dev/null || true; done
}
trap 'say "Stopping ..."; stop_all; exit 0' TERM INT

if [ "$OWN_AVAHI" = 1 ]; then
    mkdir -p /run/dbus
    rm -f /run/dbus/pid /run/avahi-daemon/pid
    dbus-uuidgen --ensure
    dbus-daemon --system --nofork --nopidfile &
    PIDS="$PIDS $!"
    i=0
    while [ ! -S /run/dbus/system_bus_socket ] && [ $i -lt 50 ]; do sleep 0.1; i=$((i + 1)); done
    avahi-daemon --no-chroot --no-drop-root --no-rlimits &
    PIDS="$PIDS $!"
    say "Bonjour/AirPrint announcements on (own avahi-daemon)"
elif [ "$BROWSING" = Yes ]; then
    [ -S /run/dbus/system_bus_socket ] || die "BONJOUR=host, but /run/dbus is not mounted (see docker-compose.yml)"
    say "Bonjour/AirPrint announcements via the host's avahi-daemon"
else
    say "Bonjour is off (BONJOUR=false)"
fi

# Check the configuration first so that an error shows up in the log with its reason
if ! CHECK=$(cupsd -t -c "$SERVERROOT/cupsd.conf" -s "$SERVERROOT/cups-files.conf" 2>&1); then
    printf '%s\n' "$CHECK" >&2
    die "CUPS configuration invalid (see lines above)"
fi

rm -f "$CUPS_SOCKET"
cupsd -f -c "$SERVERROOT/cupsd.conf" -s "$SERVERROOT/cups-files.conf" &
CUPSD=$!
PIDS="$PIDS $CUPSD"
i=0
while [ ! -S "$CUPS_SOCKET" ] && [ $i -lt 100 ]; do
    if ! kill -0 "$CUPSD" 2>/dev/null; then
        RC=0
        wait "$CUPSD" || RC=$?
        die "cupsd crashed during startup (exit code $RC)"
    fi
    sleep 0.1
    i=$((i + 1))
done
[ -S "$CUPS_SOCKET" ] || die "cupsd socket missing"
say "CUPS is running, printing on port $CUPS_PORT"

export CUPS_SOCKET CUPS_PORT WEB_PORT
export SPOOLCENTER_DATA="$DATA/app"
cd "$APP_DIR"
if [ -n "$APP_USER" ]; then
    setpriv --reuid="$APP_USER" --regid="$APP_USER" --init-groups --no-new-privs \
        python3 -m uvicorn app.main:app --host 0.0.0.0 --port "$WEB_PORT" \
        --no-server-header --log-level warning &
else
    python3 -m uvicorn app.main:app --host 0.0.0.0 --port "$WEB_PORT" \
        --no-server-header --log-level warning &
fi
PIDS="$PIDS $!"
say "Web interface on port $WEB_PORT"

# --- watch: if a service dies, end the container ---
while :; do
    for p in $PIDS; do
        if ! kill -0 "$p" 2>/dev/null; then
            say "A service died (PID $p), restarting the container"
            stop_all
            exit 1
        fi
    done
    sleep 5 &
    wait $! || true
done
