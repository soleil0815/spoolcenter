#!/bin/sh
# Spool Center – container start (POSIX sh)
#
# Starts dbus/avahi (Bonjour), cupsd and the web interface and watches them. If a service dies, the
# container exits so that Docker restarts it.
#
# Redundancy is set up in the web interface, which writes data/app/cluster.conf. This script (root)
# follows that file: a master without partner holds the floating address itself, two paired servers
# run keepalived, and avahi (Bonjour) runs only on the server holding the address.

set -eu

DATA="${SPOOLCENTER_DATA_ROOT:-/data}"
CUPS_PORT="${CUPS_PORT:-631}"
WEB_PORT="${WEB_PORT:-8631}"
BONJOUR="${BONJOUR:-true}"
WEB_HTTPS="${WEB_HTTPS:-true}"
ALLOW_FROM="${ALLOW_FROM:-all}"
JOB_HISTORY="${JOB_HISTORY:-30d}"
CUPS_LOGLEVEL="${CUPS_LOGLEVEL:-warn}"
APP_USER="${APP_USER:-spool}"
APP_DIR="${APP_DIR:-/opt/spoolcenter}"
TEMPLATES="${TEMPLATES:-/opt/spoolcenter/docker}"
CUPS_SOCKET="${CUPS_SOCKET:-/run/cups/cups.sock}"
RUNDIR="${SPOOLCENTER_RUN:-/run/spoolcenter}"
CONFIG_FILE="${CONFIG_FILE:-}"
AVAHI_CONF="${AVAHI_CONF:-/etc/avahi/avahi-daemon.conf}"

# Messages go to the container log and – once the run folder exists – to start.log, which the
# diagnostic package reads (this run only; root-owned folder, so nobody can redirect the file)
START_LOG=""
SAID=0
say() {
    line="$(date '+%Y-%m-%d %H:%M:%S') spoolcenter: $*"
    printf '%s\n' "$line"
    [ -n "$START_LOG" ] || return 0
    printf '%s\n' "$line" >> "$START_LOG" 2>/dev/null || true
    SAID=$((SAID + 1))
    # a long run with repeated messages: keep the file small
    if [ $((SAID % 200)) = 0 ] && [ "$(wc -c < "$START_LOG" 2>/dev/null || echo 0)" -gt 1000000 ]; then
        tail -n 2000 "$START_LOG" > "$START_LOG.tmp" 2>/dev/null && mv -f "$START_LOG.tmp" "$START_LOG" || true
    fi
}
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
case "$WEB_HTTPS" in true|1|yes|false|0|no) ;; *) die "WEB_HTTPS must be true or false" ;; esac
case "$CUPS_LOGLEVEL" in none|emerg|alert|crit|error|warn|notice|info|debug|debug2) ;; *) die "CUPS_LOGLEVEL invalid" ;; esac
case "$BONJOUR" in
    true|1|yes) BROWSING=Yes; OWN_AVAHI=1 ;;
    host) BROWSING=Yes; OWN_AVAHI=0 ;;
    false|0|no) BROWSING=No; OWN_AVAHI=0 ;;
    *) die "BONJOUR must be true, host or false" ;;
esac
if [ -n "${CLUSTER_PEER:-}${CLUSTER_KEY:-}${CLUSTER_VIP:-}" ]; then
    say "WARNING: CLUSTER_PEER, CLUSTER_KEY and CLUSTER_VIP in .env are no longer used." \
        "Set the redundancy up in the web interface: Settings → Redundancy. Then remove them from .env."
fi
# Several networks separated by spaces or commas: one line "Allow a b c"
ALLOW_FROM=$(printf '%s' "$ALLOW_FROM" | tr ',' ' ')

# --- directories ---
SERVERROOT="$DATA/cups"
SPOOLDIR="$DATA/spool"
mkdir -p "$SERVERROOT/ppd" "$SERVERROOT/ssl" "$SPOOLDIR/tmp" "$DATA/app" "$(dirname "$CUPS_SOCKET")" "$RUNDIR"
chmod 0755 "$RUNDIR"
START_LOG="$RUNDIR/start.log"
rm -f "$START_LOG" "$START_LOG.tmp"
: > "$START_LOG"
chmod 0644 "$START_LOG"
say "Starting Spool Center ${SPOOLCENTER_VERSION:-dev}"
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

# Automatic backup of the configuration (off until switched on). Another disk or a network share may be
# mounted here; it may refuse chown, then the web interface says whether it can write.
if mkdir -p "$DATA/backup" 2>/dev/null; then
    [ -z "$APP_USER" ] || chown "$APP_USER:$APP_USER" "$DATA/backup" 2>/dev/null || :
else
    say "The folder $DATA/backup cannot be created: no automatic backup"
fi

# --- redundancy: the settings the web interface wrote (checked strictly: this script is root) ---
CONF="$DATA/app/cluster.conf"
STATE_FILE="$RUNDIR/cluster.state"
C_ROLE="" C_PEER="" C_VIP="" C_NAME="" C_RID=""
read_conf() {
    C_ROLE="" C_PEER="" C_VIP="" C_NAME="" C_RID=""
    [ -f "$CONF" ] || return 1
    C_ROLE=$(sed -n 's/^ROLE=//p' "$CONF" | head -n 1)
    C_PEER=$(sed -n 's/^PEER=//p' "$CONF" | head -n 1)
    C_VIP=$(sed -n 's/^VIP=//p' "$CONF" | head -n 1)
    C_NAME=$(sed -n 's/^NAME=//p' "$CONF" | head -n 1)
    C_RID=$(sed -n 's/^ROUTER_ID=//p' "$CONF" | head -n 1)
    case "$C_ROLE" in primary) ;; secondary) [ -n "$C_PEER" ] || return 1 ;; *) return 1 ;; esac
    if [ -n "$C_PEER" ]; then
        printf '%s' "$C_PEER" | grep -Eq '^([0-9]{1,3}\.){3}[0-9]{1,3}$' || return 1
    fi
    printf '%s' "$C_VIP" | grep -Eq '^([0-9]{1,3}\.){3}[0-9]{1,3}/[0-9]{1,2}$' || return 1
    printf '%s' "$C_NAME" | grep -Eq '^[a-z0-9]([a-z0-9-]{0,38}[a-z0-9])?$' || return 1
    case "$C_RID" in ''|*[!0-9]*) return 1 ;; esac
    [ "$C_RID" -ge 1 ] && [ "$C_RID" -le 255 ] || return 1
    return 0
}
CLUSTER=0
if read_conf; then CLUSTER=1; fi

# keepalived needs CAP_NET_ADMIN to add the floating address (docker-compose.yml: cap_add NET_ADMIN)
CAPS=$(sed -n 's/^CapEff:[[:space:]]*//p' /proc/self/status)
NET_ADMIN=0
[ $(( 0x${CAPS:-0} & 0x1000 )) -ne 0 ] && NET_ADMIN=1
printf '%s\n' "$NET_ADMIN" > "$RUNDIR/net_admin"
chmod 0644 "$RUNDIR/net_admin"
# Only this script, ip and keepalived need it: CUPS, dbus, avahi and the web interface start without it
DROP=""
[ "$NET_ADMIN" = 1 ] && DROP="setpriv --bounding-set=-net_admin --"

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
        -e "s|@ENCRYPTION@|$ENCRYPTION|g" \
        "$1" > "$2"
    chown root:lp "$2"
    chmod 0640 "$2"
}
# Redundancy: the same Bonjour host name on both servers, so clients find the printers after a switch
dnssd_line() {
    if [ "$CLUSTER" = 1 ]; then DNSSDHOST="DNSSDHostName $C_NAME.local"; else DNSSDHOST="# DNSSDHostName: from avahi"; fi
}
dnssd_line
# "Only encrypted" (web interface or configuration file): CUPS refuses clients without TLS. The local
# socket Spool Center itself uses is not affected.
PRINT_CONF="$DATA/app/print.conf"
encryption_line() {
    if grep -qxF 'ENCRYPTION=required' "$PRINT_CONF" 2>/dev/null; then
        ENCRYPTION="Encryption Required"
    else
        ENCRYPTION="# Encryption: clients may choose"
    fi
}
encryption_line
render "$TEMPLATES/cupsd.conf.in" "$SERVERROOT/cupsd.conf"
render "$TEMPLATES/cups-files.conf.in" "$SERVERROOT/cups-files.conf"

write_state() {
    printf '%s %s\n' "$1" "${2:-$(date +%s)}" > "$STATE_FILE.tmp"
    chmod 0644 "$STATE_FILE.tmp"
    mv -f "$STATE_FILE.tmp" "$STATE_FILE"
}
current_state() { cut -d ' ' -f 1 "$STATE_FILE" 2>/dev/null || true; }

# --- redundancy helpers ---
IFACE="" OWN_IP="" VIP_ADDR="" STATIC_VIP="" KEEPALIVED="" CUPSD=""

# MAC address that answers ARP for an address (empty if nobody answers)
arp_mac() {
    arping -c 2 -w 3 -I "$IFACE" "$1" 2>/dev/null \
        | sed -n 's/.*\[\([0-9A-Fa-f:]\{17\}\)\].*/\1/p' | head -n 1 | tr 'A-F' 'a-f'
}

# Network card and own address: towards the partner, or (master without partner) towards the
# floating address – or the card that already carries it
find_interface() {
    VIP_ADDR=${C_VIP%/*}
    IFACE=$(ip -4 -o addr show 2>/dev/null | awk -v a="$VIP_ADDR" '{split($4, p, "/"); if (p[1] == a) {print $2; exit}}')
    if [ -n "$IFACE" ] && [ -z "$C_PEER" ]; then
        OWN_IP=$(ip -4 -o addr show dev "$IFACE" 2>/dev/null \
            | awk -v a="$VIP_ADDR" '{split($4, p, "/"); if (p[1] != a) {print p[1]; exit}}')
    else
        ROUTE=$(ip -4 -o route get "${C_PEER:-$VIP_ADDR}" 2>/dev/null || true)
        IFACE=$(printf '%s\n' "$ROUTE" | sed -n 's/.* dev \([^ ]*\).*/\1/p' | head -n 1)
        OWN_IP=$(printf '%s\n' "$ROUTE" | sed -n 's/.* src \([0-9.]*\).*/\1/p' | head -n 1)
    fi
    [ -n "$IFACE" ] && [ -n "$OWN_IP" ] && [ "$IFACE" != lo ]
}

# 0 = the floating address is free (or answered by the partner); 1 = another device uses it
vip_free() {
    # arping -D: 0 = nobody answered, 1 = someone answered, anything else = could not check
    RC=0
    arping -D -q -c 2 -w 3 -I "$IFACE" "$VIP_ADDR" >/dev/null 2>&1 || RC=$?
    if [ "$RC" -gt 1 ]; then
        say "WARNING: Redundancy: could not check whether $VIP_ADDR is free (arping exit code $RC)"
        return 0
    fi
    [ "$RC" = 0 ] && return 0
    USED_BY=$(arp_mac "$VIP_ADDR")
    if [ -n "$C_PEER" ] && [ -n "$USED_BY" ] && [ "$USED_BY" = "$(arp_mac "$C_PEER")" ]; then
        return 0
    fi
    write_state CONFLICT "${USED_BY:-?}"
    say "ERROR: Redundancy: the floating address $VIP_ADDR is already used by another device (${USED_BY:-unknown MAC}). This server does not take it – choose a free address." >&2
    return 1
}

vip_present() { ip -4 -o addr show dev "$IFACE" 2>/dev/null | grep -q " $VIP_ADDR/"; }

remove_static_vip() {
    if [ -n "$STATIC_VIP" ]; then
        # shellcheck disable=SC2086
        ip addr del $STATIC_VIP 2>/dev/null || true
        STATIC_VIP=""
    fi
}

# A master without partner simply holds the floating address itself
hold_static_vip() {
    if ! vip_present; then
        vip_free || return 0
        if ! ip addr add "$C_VIP" dev "$IFACE"; then
            say "ERROR: Redundancy: could not add $C_VIP to $IFACE" >&2
            write_state FAULT add-address
            return 0
        fi
        arping -U -c 3 -I "$IFACE" "$VIP_ADDR" >/dev/null 2>&1 || true
    fi
    STATIC_VIP="$C_VIP dev $IFACE"
    write_state MASTER
    say "Redundancy: master, no standby paired yet – this server holds $C_VIP"
}

start_keepalived() {
    # keepalived adds the address itself on the server that wins; a leftover copy would only confuse it
    if vip_present; then ip addr del "$C_VIP" dev "$IFACE" 2>/dev/null || true; fi
    vip_free || return 0
    # The standby starts a little later, so that after pairing the master (higher priority) takes the
    # address first – with nopreempt it would otherwise stay with whoever came first
    case "$C_ROLE" in primary) PRIORITY=150; DELAY="" ;; *) PRIORITY=100; DELAY="vrrp_startup_delay 5" ;; esac
    KCONF="$RUNDIR/keepalived.conf"
    old_umask=$(umask)
    umask 077
    cat > "$KCONF" <<KEOF
global_defs {
    router_id spoolcenter_$C_NAME
    enable_script_security
    script_user root
    vrrp_garp_master_refresh 60
    $DELAY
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
    virtual_router_id $C_RID
    priority $PRIORITY
    advert_int 1
    unicast_src_ip $OWN_IP
    unicast_peer {
        $C_PEER
    }
    check_unicast_src
    virtual_ipaddress {
        $C_VIP dev $IFACE
    }
    track_script {
        spoolcenter_health
    }
    notify "$TEMPLATES/cluster-notify.sh $STATE_FILE"
}
KEOF
    umask "$old_umask"
    if ! keepalived -t -f "$KCONF" >/dev/null 2>&1; then
        keepalived -t -f "$KCONF" >&2 || true
        say "ERROR: Redundancy: keepalived configuration invalid (see above)" >&2
        write_state FAULT keepalived-config
        return 0
    fi
    write_state STARTING
    keepalived --dont-fork --log-console --vrrp --use-file="$KCONF" \
        --pid="$RUNDIR/keepalived.pid" --vrrp_pid="$RUNDIR/vrrp.pid" &
    KEEPALIVED=$!
    say "Redundancy: paired with $C_PEER – keepalived started ($C_ROLE, floating address $C_VIP on $IFACE)"
}

stop_keepalived() {
    if [ -n "$KEEPALIVED" ]; then
        kill "$KEEPALIVED" 2>/dev/null || true
        wait "$KEEPALIVED" 2>/dev/null || true
        KEEPALIVED=""
    fi
}

# The certificate for encrypted printing (ipps on the CUPS port; iPhones and Macs print that way).
# CUPS picks its certificate per connection from $SERVERROOT/ssl/NAME.crt/.key, NAME being the
# reverse-DNS name of the address the client connected to, or else the server's host name, and makes
# a new self-signed one – with a new key – for a name it does not know yet. So the certificate used
# to change whenever the name service answered differently (IPv4/IPv6, DNS not reachable for a
# moment, a new DNS entry), and an iPhone asked whether this is still the same printer.
# Therefore ONE certificate is kept under every name: the own one from the web interface, otherwise
# one self-signed certificate that stays the same across restarts and updates. Files are replaced in
# one step and never removed: a missing file would make CUPS create yet another certificate.
TLS_SYNCED=""
TLS_LOOKUP=0
TLS_NAMES="$RUNDIR/tls-names"

tls_pair_ok() {   # certificate and key belong together, valid for another 30 days
    [ -f "$1" ] && [ -f "$2" ] || return 1
    openssl x509 -in "$1" -noout -checkend 2592000 >/dev/null 2>&1 || return 1
    pub=$(openssl x509 -in "$1" -noout -pubkey 2>/dev/null) && [ -n "$pub" ] || return 1
    [ "$pub" = "$(openssl pkey -in "$2" -pubout 2>/dev/null </dev/null)" ]
}

tls_put() {       # certificate key target (without .crt/.key); 1 = was up to date
    cmp -s "$1" "$3.crt" && cmp -s "$2" "$3.key" && return 1
    # a fresh file moved into place, never written through what might be in the folder already
    rm -f "$3.crt.new" "$3.key.new"
    (umask 077 && cp "$2" "$3.key.new" && cp "$1" "$3.crt.new") || return 1
    chmod 0600 "$3.key.new" && chmod 0644 "$3.crt.new"
    mv -f "$3.key.new" "$3.key" && mv -f "$3.crt.new" "$3.crt"
}

# Names of our own addresses. Asking DNS may take seconds: call it in the background
tls_lookup() {
    for ip in $(ip -o addr show 2>/dev/null | awk '$3 ~ /^inet/ {sub("/.*", "", $4); print $4}' | grep -vE '^(127\.|::1$)'); do
        timeout 3 getent hosts "$ip" 2>/dev/null | awk '{for (i = 2; i <= NF; i++) print $i}'
    done
}

# The self-signed certificate: once chosen, it stays. Installations from before this rule keep the
# one CUPS made for the name clients most likely got, so that they need not ask again.
tls_self() {
    self="$SERVERROOT/ssl/.spoolcenter-self"
    tls_pair_ok "$self.crt" "$self.key" && return 0
    old="$SERVERROOT/ssl/.spoolcenter-names"    # copies of an own certificate (up to 0.17.0)
    for n in $(tls_lookup) "$(hostname)"; do
        case "$n" in ''|.*|*/*) continue ;; esac
        for f in "$n" "$(printf '%s' "$n" | tr '[:upper:]' '[:lower:]')"; do
            if [ -f "$old" ] && grep -qxF -- "$f" "$old"; then continue; fi
            if tls_pair_ok "$SERVERROOT/ssl/$f.crt" "$SERVERROOT/ssl/$f.key"; then
                tls_put "$SERVERROOT/ssl/$f.crt" "$SERVERROOT/ssl/$f.key" "$self" || true
                return 0
            fi
        done
    done
    cn=$(hostname | tr -cd 'A-Za-z0-9.-' | cut -c1-63)
    [ -n "$cn" ] || cn=spoolcenter
    rm -f "$self.crt.new" "$self.key.new"
    (umask 077 && openssl req -x509 -newkey rsa:2048 -nodes -sha256 -days 3650 \
        -keyout "$self.key.new" -out "$self.crt.new" -subj "/CN=$cn/O=Spool Center" \
        -addext "subjectAltName=DNS:$cn,DNS:${cn%%.*}.local" -addext "basicConstraints=critical,CA:FALSE" \
        -addext "keyUsage=critical,digitalSignature,keyEncipherment" -addext "extendedKeyUsage=serverAuth" \
        >/dev/null 2>&1) || return 1
    chmod 0644 "$self.crt.new"
    mv -f "$self.key.new" "$self.key" && mv -f "$self.crt.new" "$self.crt"
}

cups_tls_sync() {
    tls_dir="$DATA/app/tls"
    ssl_dir="$SERVERROOT/ssl"
    if [ -f "$tls_dir/own" ] && [ -f "$tls_dir/server.crt" ] && [ -f "$tls_dir/server.key" ]; then
        tls_kind=own; tls_crt="$tls_dir/server.crt"; tls_key="$tls_dir/server.key"
    else
        tls_kind=self; tls_crt="$ssl_dir/.spoolcenter-self.crt"; tls_key="$ssl_dir/.spoolcenter-self.key"
        if [ "${TLS_SYNCED%% *}" != self ] || [ ! -f "$tls_crt" ] || [ ! -f "$tls_key" ]; then
            if ! tls_self; then
                [ "$TLS_SYNCED" = failed ] || say "WARNING: no certificate for encrypted printing could be made" >&2
                TLS_SYNCED=failed
                return 0
            fi
        fi
    fi
    # Addresses and names may change while running: ask again now and then (about every 5 minutes)
    if [ "$TLS_LOOKUP" -le 0 ]; then
        TLS_LOOKUP=150
        (tls_lookup > "$TLS_NAMES.new" && mv -f "$TLS_NAMES.new" "$TLS_NAMES") &
    fi
    TLS_LOOKUP=$((TLS_LOOKUP - 1))
    tls_state="$tls_kind $(cat "$tls_crt" "$tls_key" "$TLS_NAMES" 2>/dev/null | cksum)"
    if [ "$tls_state" != "$TLS_SYNCED" ]; then
        names=$( {
            hostname
            printf '%s.local\n' "$(hostname -s 2>/dev/null || hostname)"
            openssl x509 -in "$tls_crt" -noout -ext subjectAltName 2>/dev/null | tr ',' '\n' | sed -n 's/^ *DNS://p'
            cat "$TLS_NAMES" 2>/dev/null
        } | while read -r n; do printf '%s\n%s\n' "$n" "$(printf '%s' "$n" | tr '[:upper:]' '[:lower:]')"; done \
          | grep -E '^[A-Za-z0-9][A-Za-z0-9.-]{0,252}$' | sort -u)
        for n in $names; do tls_put "$tls_crt" "$tls_key" "$ssl_dir/$n" || true; done
        rm -f "$ssl_dir/.spoolcenter-names"
        if [ "$tls_kind" = own ]; then
            say "Printing (ipps): own certificate used for $(printf '%s' "$names" | tr '\n' ' ')"
        elif [ "${TLS_SYNCED%% *}" != self ]; then
            say "Printing (ipps): one self-signed certificate for all names of this server"
        fi
        TLS_SYNCED="$tls_state"
    fi
    # A name nobody knew before: CUPS has just made a certificate for it – replace it
    for f in "$ssl_dir"/*.crt; do
        [ -f "$f" ] || continue
        tls_put "$tls_crt" "$tls_key" "${f%.crt}" || true
    done
}

# Avahi: the same host name on both servers while redundancy is set up; the default otherwise
avahi_name() {
    if [ "$CLUSTER" = 1 ]; then
        sed -i "s/^#\{0,1\}host-name=.*/host-name=$C_NAME/" "$AVAHI_CONF"
    else
        sed -i "s/^host-name=.*/#host-name=foo/" "$AVAHI_CONF"
    fi
}

avahi_stop() {
    avahi-daemon -k >/dev/null 2>&1 || true
    i=0
    while [ $i -lt 50 ] && avahi-daemon -c >/dev/null 2>&1; do sleep 0.1; i=$((i + 1)); done
}

# After a SIGHUP: wait until cupsd answers again (at most about 15 seconds)
cups_wait_ready() {
    sleep 1
    i=0
    while [ $i -lt 28 ] && ! lpstat -h "$CUPS_SOCKET" -r >/dev/null 2>&1; do sleep 0.5; i=$((i + 1)); done
}

# Bonjour only where the printers are: always without redundancy, otherwise on the server with the address
bonjour_follow_state() {
    want=1
    if [ "$CLUSTER" = 1 ] && [ "$(current_state)" != MASTER ]; then want=0; fi
    if [ "$want" = 1 ]; then
        if ! avahi-daemon -c >/dev/null 2>&1; then
            rm -f /run/avahi-daemon/pid
            # shellcheck disable=SC2086
            if $DROP avahi-daemon -D --no-chroot --no-drop-root --no-rlimits >/dev/null 2>&1; then
                say "Bonjour/AirPrint announcements on"
            fi
        fi
    elif avahi-daemon -c >/dev/null 2>&1; then
        avahi-daemon -k >/dev/null 2>&1 && say "Redundancy: this server is not active – Bonjour announcements off"
    fi
}

# The web interface confirms a pairing (the partner answered as partner, or cannot be reached) by
# writing the checksum of cluster.conf to cluster.ready. Until then keepalived does not start, so a
# server that was unpaired while it was off cannot take the floating address from the new pair.
READY="$DATA/app/cluster.ready"
PENDING=0
# Confirmed anew at every start: the partner may have ended the pairing while this server was off
rm -f "$READY"
is_ready() {
    [ -f "$READY" ] && [ "$(head -c 64 "$READY")" = "$(sha256sum "$CONF" | head -c 64)" ]
}

# Follow data/app/cluster.conf: called at start, when the file changes and when keepalived stopped
apply_cluster() {
    stop_keepalived
    PENDING=0
    CLUSTER=0
    if read_conf; then
        CLUSTER=1
    elif [ -f "$CONF" ]; then
        say "ERROR: Redundancy: $CONF is invalid – ignored" >&2
    fi
    # Keep an address this server holds alone only while the setting still names it
    case "$STATIC_VIP" in "$C_VIP dev "*) [ "$CLUSTER" = 1 ] || remove_static_vip ;; *) remove_static_vip ;; esac
    # Bonjour host name and the DNS-SD name of CUPS follow the setting. Order matters: avahi stops
    # first, then cupsd reads its configuration again; avahi starting or stopping while cupsd reloads
    # makes cupsd crash. bonjour_follow_state starts avahi again afterwards.
    if [ "$OWN_AVAHI" = 1 ]; then
        avahi_name
        avahi_stop
    fi
    dnssd_line
    if ! grep -qxF "$DNSSDHOST" "$SERVERROOT/cupsd.conf"; then
        render "$TEMPLATES/cupsd.conf.in" "$SERVERROOT/cupsd.conf"
        if [ -n "$CUPSD" ] && kill -HUP "$CUPSD" 2>/dev/null; then cups_wait_ready; fi
    fi
    if [ "$CLUSTER" = 0 ]; then
        write_state OFF
        return 0
    fi
    if [ "$BONJOUR" = host ]; then
        remove_static_vip
        say "ERROR: Redundancy needs BONJOUR=true or false (with BONJOUR=host the server's avahi would announce the printers on both servers)" >&2
        write_state FAULT bonjour-host
        return 0
    fi
    if [ "$NET_ADMIN" != 1 ]; then
        remove_static_vip
        say "ERROR: Redundancy needs the capability NET_ADMIN (docker-compose.yml: cap_add: [NET_ADMIN])" >&2
        write_state NOCAP
        return 0
    fi
    if ! find_interface; then
        remove_static_vip
        say "ERROR: Redundancy: no network card towards ${C_PEER:-${C_VIP%/*}} found" >&2
        write_state FAULT no-interface
        return 0
    fi
    if [ -z "$C_PEER" ]; then
        hold_static_vip
    elif ! is_ready; then
        # Waiting for the confirmation: keep the address only if this server holds it already (the
        # master that just got its standby); never take it now
        PENDING=1
        if [ -n "$STATIC_VIP" ]; then
            write_state MASTER
        else
            # A copy left over from before a restart: the partner may hold the address by now
            if vip_present; then ip addr del "$C_VIP" dev "$IFACE" 2>/dev/null || true; fi
            write_state STARTING
        fi
        say "Redundancy: paired with $C_PEER – waiting for the partner's confirmation"
    else
        remove_static_vip
        start_keepalived
    fi
}

# Follow the setting "only encrypted" while running
apply_encryption() {
    encryption_line
    grep -qxF "  $ENCRYPTION" "$SERVERROOT/cupsd.conf" && return 0
    render "$TEMPLATES/cupsd.conf.in" "$SERVERROOT/cupsd.conf"
    if [ -n "$CUPSD" ] && kill -HUP "$CUPSD" 2>/dev/null; then cups_wait_ready; fi
    case "$ENCRYPTION" in
        "Encryption Required") say "Printing: only encrypted (ipps, https://)" ;;
        *) say "Printing: with and without encryption" ;;
    esac
}

# The configuration file (CONFIG_FILE) and the secrets it names usually belong to root: read them here
# and hand them to the web interface in one file only its user can read (see app/configfile.py)
CONFIG_OUT="$RUNDIR/config.json"
CONFIG_DEPS="$RUNDIR/config.deps"
CONFIG_SUM=""
rm -f "$CONFIG_OUT" "$CONFIG_DEPS"
config_sum() {
    {
        cksum "$CONFIG_FILE" 2>&1
        if [ -f "$CONFIG_DEPS" ]; then
            while read -r dep; do [ -f "$dep" ] && cksum "$dep" 2>&1; done < "$CONFIG_DEPS"
        fi
    } | cksum
}
config_read() {
    rm -f "$CONFIG_OUT.new" "$CONFIG_DEPS.new"
    if ! (cd "$APP_DIR" && python3 -m app.configfile resolve "$CONFIG_FILE" "$CONFIG_OUT.new" "$CONFIG_DEPS.new"); then
        say "ERROR: $CONFIG_FILE could not be read" >&2
        CONFIG_SUM=$(config_sum)
        return 0
    fi
    if [ -n "$APP_USER" ]; then chown "$APP_USER" "$CONFIG_OUT.new"; fi
    chmod 0400 "$CONFIG_OUT.new"
    mv -f "$CONFIG_DEPS.new" "$CONFIG_DEPS"
    mv -f "$CONFIG_OUT.new" "$CONFIG_OUT"
    CONFIG_SUM=$(config_sum)
}

# --- services ---
PIDS=""
NAMES=""
service_name() {
    for entry in $NAMES; do
        case "$entry" in "$1="*) printf '%s' "${entry#*=}"; return ;; esac
    done
    printf 'unknown'
}
stop_all() {
    stop_keepalived
    remove_static_vip
    if [ "$OWN_AVAHI" = 1 ]; then avahi-daemon -k >/dev/null 2>&1 || true; fi
    for p in $PIDS; do kill "$p" 2>/dev/null || true; done
    for p in $PIDS; do wait "$p" 2>/dev/null || true; done
}
trap 'say "Stopping ..."; stop_all; exit 0' TERM INT

if [ "$OWN_AVAHI" = 1 ]; then
    mkdir -p /run/dbus
    rm -f /run/dbus/pid /run/avahi-daemon/pid
    dbus-uuidgen --ensure
    # shellcheck disable=SC2086
    $DROP dbus-daemon --system --nofork --nopidfile &
    PIDS="$PIDS $!"
    NAMES="$NAMES $!=dbus"
    i=0
    while [ ! -S /run/dbus/system_bus_socket ] && [ $i -lt 50 ]; do sleep 0.1; i=$((i + 1)); done
    say "Bonjour/AirPrint announcements with own avahi-daemon"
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
# Before the first client can connect
cups_tls_sync || true
# CUPS registers every printer with colord (colour profiles) via D-Bus. colord is not in the image and not
# needed for a print server, so each start and each printer change logged "CreateDevice failed: …
# org.freedesktop.ColorManager …". Those lines are dropped; everything else from cupsd is passed on.
CUPS_LOG_PIPE="$RUNDIR/cupsd-log.fifo"
rm -f "$CUPS_LOG_PIPE"
mkfifo -m 600 "$CUPS_LOG_PIPE" || die "cannot create $CUPS_LOG_PIPE"
# Not in PIDS: stop_all must not end it before cupsd has written its last lines; it ends with cupsd.
grep -v --line-buffered -F 'org.freedesktop.ColorManager' <"$CUPS_LOG_PIPE" >&2 &
# shellcheck disable=SC2086
$DROP cupsd -f -c "$SERVERROOT/cupsd.conf" -s "$SERVERROOT/cups-files.conf" 2>"$CUPS_LOG_PIPE" &
CUPSD=$!
PIDS="$PIDS $CUPSD"
NAMES="$NAMES $CUPSD=cupsd"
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

export CUPS_SOCKET CUPS_PORT WEB_PORT WEB_HTTPS
export SPOOLCENTER_DATA="$DATA/app" SPOOLCENTER_START_LOG="$START_LOG"
if [ -n "$CONFIG_FILE" ]; then
    say "Configuration file: $CONFIG_FILE"
    config_read
    export SPOOLCENTER_CONFIG="$CONFIG_OUT"
fi
export CLUSTER_STATE_FILE="$STATE_FILE" CLUSTER_CAPS_FILE="$RUNDIR/net_admin"
cd "$APP_DIR"
if [ -n "$APP_USER" ]; then
    # shellcheck disable=SC2086
    $DROP setpriv --reuid="$APP_USER" --regid="$APP_USER" --init-groups --no-new-privs \
        python3 -m app.serve &
else
    # shellcheck disable=SC2086
    $DROP python3 -m app.serve &
fi
PIDS="$PIDS $!"
NAMES="$NAMES $!=web-interface"
case "$WEB_HTTPS" in
    false|0|no) say "Web interface on port $WEB_PORT (HTTP – WEB_HTTPS=false)" ;;
    *) say "Web interface on port $WEB_PORT (HTTPS; http:// on this port is redirected)" ;;
esac

# The floating address only once the web interface answers (keepalived's health check asks it)
i=0
while [ $i -lt 30 ] && ! "$TEMPLATES/cluster-check.sh" "$WEB_PORT" >/dev/null 2>&1; do sleep 1; i=$((i + 1)); done
apply_cluster
CONF_SUM=$(cksum "$CONF" 2>/dev/null || true)

# --- watch: follow the redundancy setting; if a service dies, end the container ---
RETRY=0
while :; do
    cups_tls_sync || true
    apply_encryption
    if [ -n "$CONFIG_FILE" ] && [ "$(config_sum)" != "$CONFIG_SUM" ]; then config_read; fi
    SUM=$(cksum "$CONF" 2>/dev/null || true)
    if [ "$SUM" != "$CONF_SUM" ]; then
        CONF_SUM=$SUM
        say "Redundancy setting changed"
        apply_cluster
    elif [ "$PENDING" = 1 ] && is_ready; then
        apply_cluster
    elif [ -n "$KEEPALIVED" ] && ! kill -0 "$KEEPALIVED" 2>/dev/null; then
        say "Redundancy: keepalived stopped – starting it again"
        KEEPALIVED=""
        apply_cluster
    elif [ "$CLUSTER" = 1 ] && [ "$(current_state)" = CONFLICT ]; then
        # Try again every 10 seconds: the other device may have given the address back
        RETRY=$((RETRY + 1))
        if [ "$RETRY" -ge 5 ]; then RETRY=0; apply_cluster; fi
    fi
    if [ "$OWN_AVAHI" = 1 ]; then bonjour_follow_state || true; fi
    for p in $PIDS; do
        if ! kill -0 "$p" 2>/dev/null; then
            say "A service died ($(service_name "$p"), PID $p), restarting the container"
            stop_all
            exit 1
        fi
    done
    sleep 2 &
    wait $! || true
done
