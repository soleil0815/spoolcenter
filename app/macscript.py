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
  default printer.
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
#   May run any number of times. Log: /Library/Logs/SpoolCenter/deployment.log""",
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
        "default_fail": "ERROR: could not set the default printer: $out",
        "done": "Done, errors: $ERRORS",
    },
    "de": {
        "title": "Spool Center – Druckerverteilung (Mac)",
        "created": "Erstellt",
        "usage": """#   Einsatz: sudo sh DATEI   – oder als Skript in der MDM-Lösung (läuft als root).
#   Darf beliebig oft laufen. Protokoll: /Library/Logs/SpoolCenter/verteilung.log""",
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
        "default_fail": "FEHLER: Standarddrucker konnte nicht gesetzt werden: $out",
        "done": "Fertig, Fehler: $ERRORS",
    },
}

PREFIX = "SpoolCenter-"


def sh_quote(text: str) -> str:
    """A safe single-quoted sh word (no control characters)."""
    text = re.sub(r"[\x00-\x1f\x7f]", "", text)
    return "'" + text.replace("'", "'\\''") + "'"


def mac_name(queue: str, unique: bool = False) -> str:
    """The printer's internal name on the Mac: letters, digits, - and _ only.

    unique: add a short checksum of the queue name – for names that would otherwise collide
    ("Floor.1" and "Floor_1" both become "SpoolCenter-Floor_1")."""
    name = PREFIX + re.sub(r"[^A-Za-z0-9_-]", "_", queue)[:100]
    if unique:
        name += "-" + hashlib.sha256(queue.encode()).hexdigest()[:6]
    return name


def mac_names(queues: list[str]) -> dict[str, str]:
    """Mac names of the queues; colliding ones are made unique (the others keep their usual name)."""
    plain: dict[str, list[str]] = {}
    queues = list(dict.fromkeys(queues))
    for q in queues:
        plain.setdefault(mac_name(q).lower(), []).append(q)
    return {q: mac_name(q, unique=len(plain[mac_name(q).lower()]) > 1) for q in queues}


def client_url(public_host: str, port: int, queue: str, tls: bool = False) -> str:
    host = f"[{public_host}]" if ":" in public_host and not public_host.startswith("[") else public_host
    return f"{'ipps' if tls else 'ipp'}://{host}:{port}/printers/{queue}"


def safe_title(text: str) -> str:
    return re.sub(r"[^\w .()+&-]", "", text or "")[:80] or "Printers"


def script(title: str, server_id: str, printers: list[dict], remove_unlisted: bool, default: str = "",
           lang: str = "en") -> str:
    """printers: [{"queue", "display", "location", "url", "generation"}]; default: a queue name or ''.
    The printer rows hold literal text in single quotes, hence the shellcheck note SC2016 in the script."""
    t = TEXT["de" if lang == "de" else "en"]

    def msg(key: str) -> str:
        return '"' + t[key].replace('"', '\\"') + '"'
    names = mac_names([p["queue"] for p in printers] + ([default] if default else []))
    rows = []
    for p in printers:
        rows.append("printer " + " ".join(sh_quote(str(v)) for v in (
            names[p["queue"]], p["url"], p.get("generation") or 1, p["display"], p.get("location") or "")))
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
STATE="${{SPOOLCENTER_STATE:-/Library/Application Support/SpoolCenter}}/printers"
LOG="${{SPOOLCENTER_LOGDIR:-/Library/Logs/SpoolCenter}}/{t["log"]}"
ERRORS=0
WANTED=" "

log() {{
    line="$(date '+%Y-%m-%d %H:%M:%S')  $*"
    printf '%s\\n' "$line"
    printf '%s\\n' "$line" >> "$LOG" 2>/dev/null || true
}}

if [ "$(id -u)" != 0 ]; then
    echo {msg("root")} >&2
    exit 1
fi
mkdir -p "$STATE" "$(dirname "$LOG")"

# printer NAME URL VERSION DISPLAY LOCATION
printer() {{
    name=$1 url=$2 version=$3 display=$4 location=$5
    entry="$SERVER_ID $url $version"
    file="$STATE/$name"
    WANTED="$WANTED$name "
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
{chr(10).join(rows)}

if [ "$REMOVE_UNLISTED" = 1 ]; then
    for file in "$STATE"/*; do
        [ -f "$file" ] || continue
        name=${{file##*/}}
        read -r sid _ < "$file" || sid=""
        [ "$sid" = "$SERVER_ID" ] || continue
        case "$WANTED" in *" $name "*) continue ;; esac
        if ! lpstat -p "$name" >/dev/null 2>&1 || out=$(lpadmin -x "$name" 2>&1); then
            rm -f "$file"
            log {msg("removed")}
        else
            ERRORS=$((ERRORS + 1))
            log {msg("remove_error")}
        fi
    done
fi

if [ -n "$DEFAULT_PRINTER" ] && lpstat -p "$DEFAULT_PRINTER" >/dev/null 2>&1; then
    if out=$(lpadmin -d "$DEFAULT_PRINTER" 2>&1); then
        log {msg("default")}
    else
        ERRORS=$((ERRORS + 1))
        log {msg("default_fail")}
    fi
fi

log {msg("done")}
[ "$ERRORS" = 0 ]
"""
