#!/bin/sh
# Lists the Debian and Python packages of an image (sorted), to see whether a security update changes anything.
#   pkglist.sh <image>
# pip is removed from the image, so the Python packages are read with importlib.metadata.
set -eu
img="${1:?usage: pkglist.sh <image>}"
list=$(docker run --rm --entrypoint sh "$img" -c \
  "dpkg-query -W -f='deb \${Package} \${Version}\n'
   /opt/venv/bin/python -c 'import importlib.metadata as m
for d in m.distributions(): print(\"pip %s==%s\" % (d.metadata[\"Name\"], d.version))'")
# An empty Python list would hide every Python fix from the security update
if ! printf '%s\n' "$list" | grep -q '^pip '; then
  echo "pkglist.sh: no Python packages found in $img" >&2
  exit 1
fi
if ! printf '%s\n' "$list" | grep -q '^deb '; then
  echo "pkglist.sh: no Debian packages found in $img" >&2
  exit 1
fi
printf '%s\n' "$list" | LC_ALL=C sort
