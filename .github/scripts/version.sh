#!/bin/sh
# Version numbers from git tags (releases vX.Y.Z, security updates vX.Y.Z-sN).
#   version.sh release            highest release X.Y.Z (empty if none)
#   version.sh next <patch|minor|major>   next release number (first release: FIRST)
#   version.sh security <X.Y.Z>   next security update name X.Y.Z-sN
# Needs all tags (actions/checkout with fetch-depth: 0).
set -eu
FIRST="0.2.0"   # number of the very first release
releases() { git tag -l 'v[0-9]*' | sed -n 's/^v\([0-9]\{1,\}\.[0-9]\{1,\}\.[0-9]\{1,\}\)$/\1/p' | sort -V; }

case "${1:-}" in
  release)
    releases | tail -n 1 ;;
  next)
    cur="$(releases | tail -n 1)"
    if [ -z "$cur" ]; then echo "$FIRST"; exit 0; fi
    major="${cur%%.*}"; rest="${cur#*.}"; minor="${rest%%.*}"; patch="${rest#*.}"
    case "${2:-}" in
      patch) patch=$((patch + 1)) ;;
      minor) minor=$((minor + 1)); patch=0 ;;
      major) major=$((major + 1)); minor=0; patch=0 ;;
      *) echo "version.sh next: expected patch, minor or major" >&2; exit 2 ;;
    esac
    echo "${major}.${minor}.${patch}" ;;
  security)
    v="${2:?version.sh security <X.Y.Z>}"
    n="$(git tag -l "v${v}-s*" | sed -n "s/^v${v}-s\([0-9]\{1,\}\)$/\1/p" | sort -n | tail -n 1)"
    echo "${v}-s$(( ${n:-0} + 1 ))" ;;
  *)
    echo "usage: version.sh release | next <patch|minor|major> | security <X.Y.Z>" >&2; exit 2 ;;
esac
