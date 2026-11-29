#!/bin/sh
# Maintains CHANGELOG.md.
#   changelog.sh notes                       prints the "Unreleased" section (without heading)
#   changelog.sh release <version> <date>    moves "Unreleased" into a new "<version> – <date>" section
#   changelog.sh security <name> <date> <file>   adds a security update section, text from <file>
set -eu
f="CHANGELOG.md"
[ -f "$f" ] || { echo "changelog.sh: $f missing" >&2; exit 1; }

notes() {
  awk '/^## Unreleased/{on=1; next} /^## /{if(on) exit} on' "$f" | sed -e '/./,$!d'
}

case "${1:-}" in
  notes)
    notes ;;
  release)
    v="${2:?version}"; d="${3:?date}"
    [ -n "$(notes | tr -d '[:space:]')" ] || echo "changelog.sh: \"Unreleased\" is empty" >&2
    awk -v v="$v" -v d="$d" '
      /^## Unreleased/ && !done { print; print ""; print "## " v " – " d; done=1; next }
      { print }' "$f" > "$f.tmp"
    mv "$f.tmp" "$f" ;;
  security)
    n="${2:?name}"; d="${3:?date}"; body="${4:?file}"
    # inserted after "Unreleased", before the newest version
    awk -v n="$n" -v d="$d" -v body="$body" '
      /^## / && !/^## Unreleased/ && !done {
        print "## " n " – " d; print ""
        while ((getline line < body) > 0) print line
        print ""; done=1
      }
      { print }' "$f" > "$f.tmp"
    mv "$f.tmp" "$f" ;;
  *)
    echo "usage: changelog.sh notes | release <version> <date> | security <name> <date> <file>" >&2; exit 2 ;;
esac
