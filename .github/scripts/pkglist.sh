#!/bin/sh
# Lists the Debian and Python packages of an image (sorted), to see whether a security update changes anything.
#   pkglist.sh <image>
set -eu
docker run --rm --entrypoint sh "${1:?usage: pkglist.sh <image>}" -c \
  "dpkg-query -W -f='deb \${Package} \${Version}\n'; /opt/venv/bin/pip list --format=freeze 2>/dev/null | sed 's/^/pip /'" \
  | LC_ALL=C sort
