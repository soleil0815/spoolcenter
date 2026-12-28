#!/bin/sh
# Reads and maintains CHANGELOG.md. main only takes pull requests, so the section of a version is written in
# one (changelog.sh release …) before that version is published; the workflows only read it.
#   changelog.sh notes <version>             prints the section of that version (without heading); fails without one
#   changelog.sh release <version> <date>    moves "Unreleased" into a new "<version> – <date>" section
set -eu
f="CHANGELOG.md"
[ -f "$f" ] || { echo "changelog.sh: $f missing" >&2; exit 1; }

section() {
  awk -v v="$1" '/^## /{ if (on) exit; if ($2 == v) { on = 1; next } } on' "$f" | sed -e '/./,$!d'
}

case "${1:-}" in
  notes)
    text="$(section "${2:?version}")"
    [ -n "$text" ] || { echo "changelog.sh: no section for $2" >&2; exit 1; }
    printf '%s\n' "$text" ;;
  release)
    v="${2:?version}"; d="${3:?date}"
    [ -n "$(section Unreleased)" ] || { echo "changelog.sh: \"Unreleased\" is empty" >&2; exit 1; }
    awk -v v="$v" -v d="$d" '
      /^## Unreleased/ && !done { print; print ""; print "## " v " – " d; done=1; next }
      { print }' "$f" > "$f.tmp"
    mv "$f.tmp" "$f" ;;
  *)
    echo "usage: changelog.sh notes <version> | release <version> <date>" >&2; exit 2 ;;
esac
