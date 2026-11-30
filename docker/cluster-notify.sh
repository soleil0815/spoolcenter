#!/bin/sh
# Spool Center – redundancy: keepalived calls this on every state change (POSIX sh).
#   cluster-notify.sh <state file> <GROUP|INSTANCE> <name> <MASTER|BACKUP|FAULT|STOP|DELETED> <priority>
# The web interface reads the state from the file; the entrypoint switches Bonjour accordingly.
set -eu
file="${1:?state file}"
state="${4:-}"
case "$state" in
    MASTER|BACKUP|FAULT|STOP) ;;
    DELETED) state=STOP ;;
    *) exit 0 ;;
esac
tmp="$file.tmp.$$"
printf '%s %s\n' "$state" "$(date +%s)" > "$tmp"
chmod 0644 "$tmp"
mv -f "$tmp" "$file"
