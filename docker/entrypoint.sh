#!/bin/sh
# Spool Center – container start (POSIX sh)
#
# Starts dbus/avahi (Bonjour), cupsd, the web interface and – with redundancy – keepalived, and
# watches them. If a service dies, the container exits so that Docker restarts it.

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
RUNDIR="${SPOOLCENTER_RUN:-/run/spoolcenter}"
CLUSTER_PEER="${CLUSTER_PEER:-}"
CLUSTER_KEY="${CLUSTER_KEY:-}"
CLUSTER_VIP="${CLUSTER_VIP:-}"
CLUSTER_ROLE="${CLUSTER_ROLE:-primary}"
CLUSTER_NAME="${CLUSTER_NAME:-spoolcenter}"
CLUSTER_INTERFACE="${CLUSTER_INTERFACE:-}"
CLUSTER_ROUTER_ID="${CLUSTER_ROUTER_ID:-51}"
CLUSTER_SYNC_INTERVAL="${CLUSTER_SYNC_INTERVAL:-30}"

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

# --- redundancy (two servers, floating address) ---
CLUSTER=0
if [ -n "$CLUSTER_PEER$CLUSTER_KEY$CLUSTER_VIP" ]; then
    [ -n "$CLUSTER_PEER" ] && [ -n "$CLUSTER_KEY" ] && [ -n "$CLUSTER_VIP" ] \
        || die "Redundancy: CLUSTER_PEER, CLUSTER_KEY and CLUSTER_VIP must be set together"
    [ "${#CLUSTER_KEY}" -ge 32 ] || die "Redundancy: CLUSTER_KEY must be at least 32 characters long"
    printf '%s' "$CLUSTER_PEER" | grep -Eq '^[A-Za-z0-9]([A-Za-z0-9.-]{0,251}[A-Za-z0-9])?(:[0-9]{1,5})?$' \
        || die "Redundancy: CLUSTER_PEER must be a host name or IPv4 address, optionally with :port"
    printf '%s' "$CLUSTER_VIP" | grep -Eq '^([0-9]{1,3}\.){3}[0-9]{1,3}/[0-9]{1,2}$' \
        || die "Redundancy: CLUSTER_VIP must be an IPv4 address with prefix, e.g. 192.168.0.250/24"
    case "$CLUSTER_ROLE" in primary) PRIORITY=150 ;; secondary) PRIORITY=100 ;;
        *) die "Redundancy: CLUSTER_ROLE must be primary or secondary" ;; esac
    printf '%s' "$CLUSTER_NAME" | grep -Eq '^[a-z0-9]([a-z0-9-]{0,38}[a-z0-9])?$' \
        || die "Redundancy: CLUSTER_NAME: 1-40 characters a-z, 0-9 and -"
    case "$CLUSTER_ROUTER_ID" in ''|*[!0-9]*) die "Redundancy: CLUSTER_ROUTER_ID must be a number" ;; esac
    [ "$CLUSTER_ROUTER_ID" -ge 1 ] && [ "$CLUSTER_ROUTER_ID" -le 255 ] || die "Redundancy: CLUSTER_ROUTER_ID outside 1-255"
    case "$CLUSTER_SYNC_INTERVAL" in ''|*[!0-9]*) die "Redundancy: CLUSTER_SYNC_INTERVAL must be a number" ;; esac
    if [ -n "$CLUSTER_INTERFACE" ]; then
        printf '%s' "$CLUSTER_INTERFACE" | grep -Eq '^[A-Za-z0-9_.-]{1,15}$' \
            || die "Redundancy: CLUSTER_INTERFACE invalid"
    fi
    [ "$BONJOUR" != host ] || die "Redundancy needs BONJOUR=true or false (with BONJOUR=host the server's avahi would announce the printers on both servers)"
    CLUSTER=1
fi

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
        -e "s|@DNSSDHOST@|$DNSSDHOST|g" \
        "$1" > "$2"
    chown root:lp "$2"
    chmod 0640 "$2"
}
# Redundancy: the same Bonjour host name on both servers, so clients find the printers after a switch
if [ "$CLUSTER" = 1 ]; then DNSSDHOST="DNSSDHostName $CLUSTER_NAME.local"; else DNSSDHOST="# DNSSDHostName: from avahi"; fi
render "$TEMPLATES/cupsd.conf.in" "$SERVERROOT/cupsd.conf"
render "$TEMPLATES/cups-files.conf.in" "$SERVERROOT/cups-files.conf"

# --- redundancy helpers ---
STATE_FILE="$RUNDIR/cluster.state"
write_state() {
    printf '%s %s\n' "$1" "${2:-$(date +%s)}" > "$STATE_FILE.tmp"
    chmod 0644 "$STATE_FILE.tmp"
    mv -f "$STATE_FILE.tmp" "$STATE_FILE"
}

# MAC address that answers ARP for an address (empty if nobody answers)
arp_mac() {
    arping -c 2 -w 3 -I "$IFACE" "$1" 2>/dev/null \
        | sed -n 's/.*\[\([0-9A-Fa-f:]\{17\}\)\].*/\1/p' | head -n 1 | tr 'A-F' 'a-f'
}

cluster_prepare() {
    mkdir -p "$RUNDIR"
    chmod 0755 "$RUNDIR"
    write_state STARTING
    PEER_HOST=${CLUSTER_PEER%:*}
    if printf '%s' "$PEER_HOST" | grep -Eq '^([0-9]{1,3}\.){3}[0-9]{1,3}$'; then
        PEER_IP=$PEER_HOST
    else
        PEER_IP=$(getent ahostsv4 "$PEER_HOST" | awk 'NR == 1 { print $1 }')
        [ -n "$PEER_IP" ] || die "Redundancy: cannot resolve CLUSTER_PEER $PEER_HOST (an IP address avoids this)"
    fi
    if [ -n "$CLUSTER_INTERFACE" ]; then
        IFACE=$CLUSTER_INTERFACE
        OWN_IP=$(ip -4 -o addr show dev "$IFACE" scope global 2>/dev/null | awk '{ split($4, a, "/"); print a[1]; exit }')
    else
        ROUTE=$(ip -4 -o route get "$PEER_IP" 2>/dev/null || true)
        IFACE=$(printf '%s\n' "$ROUTE" | sed -n 's/.* dev \([^ ]*\).*/\1/p' | head -n 1)
        OWN_IP=$(printf '%s\n' "$ROUTE" | sed -n 's/.* src \([0-9.]*\).*/\1/p' | head -n 1)
    fi
    [ -n "$IFACE" ] && [ -n "$OWN_IP" ] || die "Redundancy: no network interface towards $PEER_IP found (set CLUSTER_INTERFACE)"
    VIP_ADDR=${CLUSTER_VIP%/*}
    [ "$VIP_ADDR" != "$OWN_IP" ] && [ "$VIP_ADDR" != "$PEER_IP" ] \
        || die "Redundancy: CLUSTER_VIP must be a third, free address – not the address of this server or the partner"
    # keepalived needs CAP_NET_ADMIN to add the floating address (docker-compose.yml: cap_add NET_ADMIN)
    CAPS=$(sed -n 's/^CapEff:[[:space:]]*//p' /proc/self/status)
    [ $(( 0x$CAPS & 0x1000 )) -ne 0 ] || die "Redundancy needs the capability NET_ADMIN (docker-compose.yml: cap_add: [NET_ADMIN])"
    export CLUSTER_PEER_IP="$PEER_IP" CLUSTER_OWN_IP="$OWN_IP"
    say "Redundancy: $CLUSTER_ROLE server, interface $IFACE ($OWN_IP), partner $PEER_IP, floating address $CLUSTER_VIP"
}

cluster_start() {
    # A floating address left over from a hard stop is removed first
    if ip -4 -o addr show dev "$IFACE" | grep -q " $VIP_ADDR/"; then
        ip addr del "$CLUSTER_VIP" dev "$IFACE" 2>/dev/null || true
        say "Redundancy: removed the floating address left over from the last run"
    fi
    # Is the floating address already used by another device (not the partner)?
    # arping -D: 0 = nobody answered, 1 = someone answered, anything else = could not check
    RC=0
    arping -D -q -c 2 -w 3 -I "$IFACE" "$VIP_ADDR" >/dev/null 2>&1 || RC=$?
    if [ "$RC" -gt 1 ]; then
        say "WARNING: Redundancy: could not check whether $VIP_ADDR is free (arping exit code $RC)"
    elif [ "$RC" = 1 ]; then
        USED_BY=$(arp_mac "$VIP_ADDR")
        PEER_MAC=$(arp_mac "$PEER_IP")
        if [ -z "$USED_BY" ] || [ "$USED_BY" != "$PEER_MAC" ]; then
            write_state CONFLICT "${USED_BY:-?}"
            say "ERROR: Redundancy: the floating address $VIP_ADDR is already used by another device (${USED_BY:-unknown MAC}). This server stays passive – choose a free address and restart." >&2
            return 0
        fi
    fi
    KCONF="$RUNDIR/keepalived.conf"
    umask 077
    cat > "$KCONF" <<KEOF
global_defs {
    router_id spoolcenter_$CLUSTER_NAME
    enable_script_security
    script_user root
    vrrp_garp_master_refresh 60
}
vrrp_script spoolcenter_health {
    script "$TEMPLATES/cluster-check.sh $WEB_PORT"
    interval 5
    timeout 4
    fall 2
    rise 2
}
vrrp_instance spoolcenter {
    state BACKUP
    nopreempt
    interface $IFACE
    virtual_router_id $CLUSTER_ROUTER_ID
    priority $PRIORITY
    advert_int 1
    unicast_src_ip $OWN_IP
    unicast_peer {
        $PEER_IP
    }
    check_unicast_src
    virtual_ipaddress {
        $CLUSTER_VIP dev $IFACE
    }
    track_script {
        spoolcenter_health
    }
    notify "$TEMPLATES/cluster-notify.sh $STATE_FILE"
}
KEOF
    umask 022
    keepalived -t -f "$KCONF" >/dev/null 2>&1 || { keepalived -t -f "$KCONF" >&2 || true; die "Redundancy: keepalived configuration invalid (see above)"; }
    keepalived --dont-fork --log-console --vrrp --use-file="$KCONF" \
        --pid="$RUNDIR/keepalived.pid" --vrrp_pid="$RUNDIR/vrrp.pid" &
    PIDS="$PIDS $!"
    say "Redundancy: keepalived started (priority $PRIORITY, no taking back after a switch)"
}

# Bonjour only on the active server: start or stop avahi to follow the keepalived state
bonjour_follow_state() {
    st=$(cut -d ' ' -f 1 "$STATE_FILE" 2>/dev/null || true)
    if [ "$st" = MASTER ]; then
        if ! avahi-daemon -c >/dev/null 2>&1; then
            rm -f /run/avahi-daemon/pid
            avahi-daemon -D --no-chroot --no-drop-root --no-rlimits >/dev/null 2>&1 \
                && say "Redundancy: active – Bonjour announcements on"
        fi
    elif avahi-daemon -c >/dev/null 2>&1; then
        avahi-daemon -k >/dev/null 2>&1 && say "Redundancy: not active – Bonjour announcements off"
    fi
}

if [ "$CLUSTER" = 1 ]; then cluster_prepare; fi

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
    if [ "$CLUSTER" = 1 ]; then
        # Both servers announce under the same name, but only the active one runs avahi (see below)
        sed -i "s/^#\{0,1\}host-name=.*/host-name=$CLUSTER_NAME/" /etc/avahi/avahi-daemon.conf
        say "Bonjour/AirPrint announcements as \"$CLUSTER_NAME\", only while this server is active"
    else
        avahi-daemon --no-chroot --no-drop-root --no-rlimits &
        PIDS="$PIDS $!"
        say "Bonjour/AirPrint announcements on (own avahi-daemon)"
    fi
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
export CLUSTER_STATE_FILE="$RUNDIR/cluster.state"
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

# --- redundancy: floating address with keepalived (VRRP, unicast between the two servers) ---
if [ "$CLUSTER" = 1 ]; then
    cluster_start
fi

# --- watch: if a service dies, end the container ---
while :; do
    if [ "$CLUSTER" = 1 ] && [ "$OWN_AVAHI" = 1 ]; then bonjour_follow_state || true; fi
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
