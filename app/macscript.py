"""Generates a shell script that sets up Spool Center printers on Macs.

Configuration profiles do not get there: the AirPrint payload only lists printers for selection, and
the Printing payload (com.apple.mcxprinting) falls back to a generic driver without duplex. The
script uses what "Add printer → IP → AirPrint" does: `lpadmin -m everywhere` asks the queue in Spool
Center what it can (duplex, trays, paper sizes) and builds the printer description from that.

It works like the Windows script:
* sets the printers up for the whole Mac; may run any number of times - existing printers stay,
  changed ones (address, or reread / driver changed on the server = new version) are set up again,
  removed ones come back;
* remembers its printers in /Library/Application Support/SpoolCenter/printers/<name> (server,
  address, version) and never touches other printers;
* optionally removes Spool Center printers of this server that are no longer included, and sets the
  default printer. macOS prefers "last printer used" to any default, so this setting is switched off:
  for the whole Mac, and once per user and default printer for users who have it on themselves -
  whoever switches it on again afterwards keeps it;
* AD groups like the Windows script: on a Mac bound to Active Directory, a printer with AD groups is
  only set up if the computer account is a member of one of them (nested groups count, read with
  dscl). Without a domain controller the last known groups count and nothing is removed because of
  groups; a Mac that is not bound (MDM only) gets only the printers without groups - or, if chosen
  (outside_all), every printer of the script;
* "--check" shows the groups and what the script would do, without changing anything.
POSIX sh (/bin/sh exists on every macOS); run as root: by hand with sudo or via MDM.
"""

from __future__ import annotations

import hashlib
import re
import time

TEXT = {
    "en": {
        "title": "Spool Center – printer deployment (Mac)",
        "created": "Created",
        "usage": """#   Usage: sudo sh FILE   – or as a script in your MDM solution (runs as root).
#   May run any number of times. Log: /Library/Logs/SpoolCenter/deployment.log
#   Test without changes: sh FILE --check""",
        "log": "deployment.log",
        "root": "Please run as administrator: sudo sh $0",
        "start": "Start: {n} printers",
        "ok": "OK: $display is already set up",
        "skip": "SKIPPED: $display – a printer named $name exists but was not set up by Spool Center",
        "renew": "RENEW: $display (address or printer changed)",
        "readd": "MISSING: $display was removed, setting it up again",
        "new": "NEW: $display -> $url",
        "error": "ERROR: $display: $out",
        "removed": "REMOVED: $name",
        "remove_error": "ERROR removing $name: $out",
        "default": "Default printer: $DEFAULT_PRINTER",
        "last_off": "Setting \"Last Printer Used\" switched off for $user",
        "last_fail": "NOTE: could not switch off \"Last Printer Used\" ($user): $out",
        "last_all": "all users",
        "default_fail": "ERROR: could not set the default printer: $out",
        "done": "Done, errors: $ERRORS",
        "check": "CHECK ONLY - nothing is changed",
        "g_nobind": "Not bound to Active Directory: all printers of this script apply (AD groups are not checked)",
        "g_nobind_strict": "Not bound to Active Directory: only printers without AD groups apply",
        "g_live": "AD groups of this computer: $(count_groups) (from the domain controller)",
        "g_cached": "No domain controller reached: using the AD groups known since $cached_time ($(count_groups)); nothing is removed because of groups",
        "g_unknown": "No domain controller reached and no AD groups known yet: only printers without AD groups now; nothing is removed because of groups",
        "g_unassigned": "NOT ASSIGNED: $display (AD groups: $groups_text)",
        "g_removed": "REMOVED: $display - this computer is in none of its AD groups",
        "check_wants": "WOULD BE SET UP: $display",
        "check_remove": "WOULD BE REMOVED: $display - this computer is in none of its AD groups",
        "check_unlisted": "WOULD BE REMOVED: $name (no longer in the script)",
    },
    "de": {
        "title": "Spool Center – Druckerverteilung (Mac)",
        "created": "Erstellt",
        "usage": """#   Einsatz: sudo sh DATEI   – oder als Skript in der MDM-Lösung (läuft als root).
#   Darf beliebig oft laufen. Protokoll: /Library/Logs/SpoolCenter/verteilung.log
#   Testen ohne Änderungen: sh DATEI --check""",
        "log": "verteilung.log",
        "root": "Bitte als Administrator starten: sudo sh $0",
        "start": "Start: {n} Drucker",
        "ok": "OK: $display ist schon eingerichtet",
        "skip": "ÜBERSPRUNGEN: $display – es gibt schon einen Drucker $name, den nicht Spool Center eingerichtet hat",
        "renew": "ERNEUERN: $display (Adresse oder Drucker geändert)",
        "readd": "FEHLT: $display wurde entfernt, wird neu eingerichtet",
        "new": "NEU: $display -> $url",
        "error": "FEHLER: $display: $out",
        "removed": "ENTFERNT: $name",
        "remove_error": "FEHLER beim Entfernen von $name: $out",
        "default": "Standarddrucker: $DEFAULT_PRINTER",
        "last_off": "Einstellung \"Zuletzt verwendeter Drucker\" ausgeschaltet für $user",
        "last_fail": "HINWEIS: \"Zuletzt verwendeter Drucker\" ließ sich nicht ausschalten ($user): $out",
        "last_all": "alle Benutzer",
        "default_fail": "FEHLER: Standarddrucker konnte nicht gesetzt werden: $out",
        "done": "Fertig, Fehler: $ERRORS",
        "check": "NUR PRÜFEN – es wird nichts geändert",
        "g_nobind": "Nicht an Active Directory gebunden: alle Drucker dieses Skripts gelten (AD-Gruppen werden nicht geprüft)",
        "g_nobind_strict": "Nicht an Active Directory gebunden: nur Drucker ohne AD-Gruppen gelten",
        "g_live": "AD-Gruppen dieses Rechners: $(count_groups) (vom Domänencontroller)",
        "g_cached": "Kein Domänencontroller erreichbar: nehme die AD-Gruppen vom $cached_time ($(count_groups)); wegen Gruppen wird nichts entfernt",
        "g_unknown": "Kein Domänencontroller erreichbar und noch keine AD-Gruppen bekannt: jetzt nur Drucker ohne AD-Gruppen; wegen Gruppen wird nichts entfernt",
        "g_unassigned": "NICHT ZUGEWIESEN: $display (AD-Gruppen: $groups_text)",
        "g_removed": "ENTFERNT: $display – dieser Rechner ist in keiner seiner AD-Gruppen",
        "check_wants": "WÜRDE EINGERICHTET: $display",
        "check_remove": "WÜRDE ENTFERNT: $display – dieser Rechner ist in keiner seiner AD-Gruppen",
        "check_unlisted": "WÜRDE ENTFERNT: $name (nicht mehr im Skript)",
    },
}

PREFIX = "SpoolCenter-"


def sh_quote(text: str) -> str:
    """A safe single-quoted sh word (no control characters)."""
    text = re.sub(r"[\x00-\x1f\x7f]", "", text)
    return "'" + text.replace("'", "'\\''") + "'"


def mac_name(queue: str) -> str:
    """The printer's internal name on the Mac: letters, digits, - and _ only.

    A queue name that had to be changed for that ("Floor.1") gets a short checksum of the real name,
    so it can never meet another queue ("Floor_1") – the same name in every script."""
    clean = re.sub(r"[^A-Za-z0-9_-]", "_", queue)[:100]
    if clean != queue:
        clean += "-" + hashlib.sha256(queue.encode()).hexdigest()[:6]
    return PREFIX + clean


def mac_names(queues: list[str]) -> dict[str, str]:
    return {q: mac_name(q) for q in queues}


def client_url(public_host: str, port: int, queue: str, tls: bool = False) -> str:
    host = f"[{public_host}]" if ":" in public_host and not public_host.startswith("[") else public_host
    return f"{'ipps' if tls else 'ipp'}://{host}:{port}/printers/{queue}"


def safe_title(text: str) -> str:
    return re.sub(r"[^\w .()+&-]", "", text or "")[:80] or "Printers"


def script(title: str, server_id: str, printers: list[dict], remove_unlisted: bool, default: str = "",
           lang: str = "en", outside_all: bool = False) -> str:
    """printers: [{"queue", "display", "location", "url", "generation"}]; default: a queue name or ''.
    The printer rows hold literal text in single quotes, hence the shellcheck note SC2016 in the script."""
    t = TEXT["de" if lang == "de" else "en"]

    def msg(key: str) -> str:
        return '"' + t[key].replace('"', '\\"') + '"'
    names = mac_names([p["queue"] for p in printers] + ([default] if default else []))
    rows = []
    for p in printers:
        rows.append("printer " + " ".join(sh_quote(str(v)) for v in (
            names[p["queue"]], p["url"], p.get("generation") or 1, p["display"], p.get("location") or "",
            "|".join(p.get("groups") or []))))
    uses_groups = any(p.get("groups") for p in printers)
    default_name = names[default] if default else ""
    return f"""#!/bin/sh
# shellcheck disable=SC2016
# {t["title"]}: {safe_title(title)}
# {t["created"]}: {time.strftime("%Y-%m-%d %H:%M")}
{t["usage"]}
set -u

SERVER_ID={sh_quote(server_id)}
REMOVE_UNLISTED={1 if remove_unlisted else 0}
DEFAULT_PRINTER={sh_quote(default_name)}
USES_GROUPS={1 if uses_groups else 0}
OUTSIDE_ALL={1 if outside_all else 0}
STATE_DIR="${{SPOOLCENTER_STATE:-/Library/Application Support/SpoolCenter}}"
STATE="$STATE_DIR/printers"
USERS="${{SPOOLCENTER_USERS:-/Users}}"
LOG="${{SPOOLCENTER_LOGDIR:-/Library/Logs/SpoolCenter}}/{t["log"]}"
ERRORS=0
WANTED=" "
CHECK=0
[ "${{1:-}}" = --check ] && CHECK=1

log() {{
    line="$(date '+%Y-%m-%d %H:%M:%S')  $*"
    printf '%s\\n' "$line"
    [ "$CHECK" = 1 ] || printf '%s\\n' "$line" >> "$LOG" 2>/dev/null || true
}}

if [ "$CHECK" = 0 ]; then
    if [ "$(id -u)" != 0 ]; then
        echo {msg("root")} >&2
        exit 1
    fi
    mkdir -p "$STATE" "$(dirname "$LOG")"
fi

# "Last Printer Used" (System Settings, Printers) wins over every default printer. The value for the
# whole Mac counts for everybody without an own one. An own one is changed once per default printer.
last_used_off() {{
    prefs=org.cups.PrintingPrefs
    user={msg("last_all")}
    if [ "$(defaults read "/Library/Preferences/$prefs" UseLastPrinter 2>/dev/null)" != 0 ]; then
        if out=$(defaults write "/Library/Preferences/$prefs" UseLastPrinter -bool false 2>&1); then
            log {msg("last_off")}
        else
            log {msg("last_fail")}
        fi
    fi
    mkdir -p "$STATE_DIR/default-printer"
    for home in "$USERS"/*; do
        [ -d "$home/Library/Preferences" ] && [ ! -L "$home" ] || continue
        user=$(stat -f %Su "$home" 2>/dev/null) || continue
        case "$user" in ""|root|.*|*/*) continue ;; esac
        mark="$STATE_DIR/default-printer/$user"
        [ "$(cat "$mark" 2>/dev/null)" = "$DEFAULT_PRINTER" ] && continue
        case "$(sudo -n -H -u "$user" defaults read "$prefs" UseLastPrinter 2>/dev/null </dev/null)" in
            ""|0) ;;
            *)
                if out=$(sudo -n -H -u "$user" defaults write "$prefs" UseLastPrinter -bool false 2>&1 </dev/null); then
                    log {msg("last_off")}
                else
                    log {msg("last_fail")}
                    continue
                fi ;;
        esac
        printf '%s\\n' "$DEFAULT_PRINTER" > "$mark"
    done
}}

lower() {{ printf '%s' "$1" | tr '[:upper:]' '[:lower:]'; }}

# Values of one attribute, one per line. dscl puts all values on the first line when none of them
# contains a space, otherwise one value per following line, indented by a space.
ad_values() {{   # NODE RECORD ATTRIBUTE
    out=$(dscl "$1" -read "$2" "$3" 2>/dev/null) || return 1
    first=$(printf '%s\\n' "$out" | head -n 1)
    rest=${{first#"$3:"}}
    if [ -n "${{rest# }}" ]; then
        set -f
        # shellcheck disable=SC2086
        printf '%s\\n' $rest
        set +f
    else
        printf '%s\\n' "$out" | sed '1d; s/^ //'
    fi
}}

# AD groups of this Mac's computer account, nested ones included, as |name|name|. Returns 2 when the
# Mac is not bound to Active Directory, 1 when no domain controller answers.
ad_groups() {{
    account=$(dsconfigad -show 2>/dev/null | sed -n 's/^ *Computer Account *= *//p' | head -n 1)
    [ -n "$account" ] || return 2
    node=$(dscl localhost -list "/Active Directory" 2>/dev/null | head -n 1)
    [ -n "$node" ] || return 1
    node="/Active Directory/$node/All Domains"
    dscl "$node" -read "/Computers/$account" RecordName >/dev/null 2>&1 || return 1
    todo=$(ad_values "$node" "/Computers/$account" dsAttrTypeNative:memberOf) || todo=""
    found="|" seen="|" n=0
    while [ -n "$todo" ] && [ "$n" -lt 200 ]; do
        dn=$(printf '%s\\n' "$todo" | head -n 1)
        todo=$(printf '%s\\n' "$todo" | sed '1d')
        [ -n "$dn" ] || continue
        key=$(lower "$dn")
        case "$seen" in *"|$key|"*) continue ;; esac
        seen="$seen$key|" n=$((n + 1))
        # the group's name (pre-Windows 2000 name) - from its distinguished name; CN=... if not found
        group=$(dscl "$node" -search /Groups dsAttrTypeNative:distinguishedName "$dn" 2>/dev/null | head -n 1 | cut -f 1)
        if [ -z "$group" ]; then
            group=${{dn#[Cc][Nn]=}}
            group=${{group%%,*}}
        fi
        found="$found$group|"
        if more=$(ad_values "$node" "/Groups/$group" dsAttrTypeNative:memberOf); then
            todo="$todo
$more"
        fi
    done
    MY_GROUPS=$found
}}

count_groups() {{ printf '%s' "$MY_GROUPS" | tr -cd '|' | wc -c | awk '{{ n = $1 - 1; print (n < 0 ? 0 : n) }}'; }}

GROUP_MODE=all      # all: groups are not checked; live / cached / unknown: see the log lines
MY_GROUPS="|"
GROUPS_FILE="$STATE_DIR/computer-groups"

assigned() {{   # GROUPS ("a|b"; empty = all computers)
    [ "$GROUP_MODE" = all ] && return 0
    [ -n "$1" ] || return 0
    mine=$(lower "$MY_GROUPS")
    old_ifs=$IFS
    IFS='|'
    set -f
    for g in $1; do
        case "$mine" in *"|$(lower "$g")|"*) IFS=$old_ifs; set +f; return 0 ;; esac
    done
    IFS=$old_ifs
    set +f
    return 1
}}

# printer NAME URL VERSION DISPLAY LOCATION GROUPS
printer() {{
    name=$1 url=$2 version=$3 display=$4 location=$5 groups=$6
    groups_text=$(printf '%s' "$groups" | sed 's/|/, /g')
    entry="$SERVER_ID $url $version"
    file="$STATE/$name"
    WANTED="$WANTED$name "
    if ! assigned "$groups"; then
        # removed because of groups only with groups fresh from the domain controller
        if [ "$GROUP_MODE" = live ] && [ -f "$file" ]; then
            if ! lpstat -p "$name" >/dev/null 2>&1; then
                [ "$CHECK" = 1 ] || rm -f "$file"
                log {msg("g_unassigned")}
            elif [ "$CHECK" = 1 ]; then
                log {msg("check_remove")}
            elif out=$(lpadmin -x "$name" 2>&1); then
                rm -f "$file"
                log {msg("g_removed")}
            else
                ERRORS=$((ERRORS + 1))
                log {msg("remove_error")}
            fi
        else
            log {msg("g_unassigned")}
        fi
        return 0
    fi
    if [ "$CHECK" = 1 ]; then
        log {msg("check_wants")}
        return 0
    fi
    if lpstat -p "$name" >/dev/null 2>&1; then
        if [ ! -f "$file" ]; then
            log {msg("skip")}
            return 0
        fi
        if [ "$(cat "$file")" = "$entry" ]; then
            log {msg("ok")}
            return 0
        fi
        log {msg("renew")}
        lpadmin -x "$name" >/dev/null 2>&1 || true
    elif [ -f "$file" ]; then
        log {msg("readd")}
    else
        log {msg("new")}
    fi
    # -m everywhere: the Mac asks the queue what it can (duplex, trays, sizes) - like "Add printer → AirPrint"
    if out=$(lpadmin -p "$name" -E -v "$url" -m everywhere -D "$display" -L "$location" \\
            -o printer-is-shared=false 2>&1) && out=$(cupsenable "$name" 2>&1) && out=$(cupsaccept "$name" 2>&1); then
        printf '%s\\n' "$entry" > "$file"
    else
        ERRORS=$((ERRORS + 1))
        log {msg("error")}
    fi
}}

log "{t["start"].format(n=len(printers))}"
[ "$CHECK" = 1 ] && log {msg("check")}
if [ "$USES_GROUPS" = 1 ]; then
    if ad_groups; then
        GROUP_MODE=live
        [ "$CHECK" = 1 ] || printf '%s\\n%s\\n' "$MY_GROUPS" "$(date '+%Y-%m-%d %H:%M')" > "$GROUPS_FILE"
        log {msg("g_live")}
    elif [ $? = 2 ]; then
        if [ "$OUTSIDE_ALL" = 1 ]; then
            log {msg("g_nobind")}
        else
            GROUP_MODE=live   # certainly in no AD group
            log {msg("g_nobind_strict")}
        fi
    elif [ -f "$GROUPS_FILE" ]; then
        GROUP_MODE=cached
        MY_GROUPS=$(sed -n 1p "$GROUPS_FILE")
        cached_time=$(sed -n 2p "$GROUPS_FILE")
        log {msg("g_cached")}
    else
        GROUP_MODE=unknown
        log {msg("g_unknown")}
    fi
    if [ "$CHECK" = 1 ]; then
        printf '%s\\n' "$MY_GROUPS" | tr '|' '\\n' | sed '/^$/d; s/^/  /' | sort
    fi
fi

{chr(10).join(rows)}

if [ "$REMOVE_UNLISTED" = 1 ]; then
    for file in "$STATE"/*; do
        [ -f "$file" ] || continue
        name=${{file##*/}}
        read -r sid _ < "$file" || sid=""
        [ "$sid" = "$SERVER_ID" ] || continue
        case "$WANTED" in *" $name "*) continue ;; esac
        if [ "$CHECK" = 1 ]; then
            log {msg("check_unlisted")}
            continue
        fi
        if ! lpstat -p "$name" >/dev/null 2>&1 || out=$(lpadmin -x "$name" 2>&1); then
            rm -f "$file"
            log {msg("removed")}
        else
            ERRORS=$((ERRORS + 1))
            log {msg("remove_error")}
        fi
    done
fi

if [ "$CHECK" = 0 ] && [ -n "$DEFAULT_PRINTER" ] && lpstat -p "$DEFAULT_PRINTER" >/dev/null 2>&1; then
    if out=$(lpadmin -d "$DEFAULT_PRINTER" 2>&1); then
        log {msg("default")}
        last_used_off
    else
        ERRORS=$((ERRORS + 1))
        log {msg("default_fail")}
    fi
fi

[ "$CHECK" = 1 ] || log {msg("done")}
[ "$ERRORS" = 0 ]
"""
