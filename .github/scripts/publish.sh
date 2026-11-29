#!/bin/sh
# Publishes tested images (saved with "docker save", one per architecture) as one multi-arch image.
# Nothing is rebuilt: exactly the tested images are pushed.
#   publish.sh <image> <dir with image-amd64.tar and image-arm64.tar> <build name> <tag> [<tag> ...]
# The per-architecture images are pushed as <build name>-amd64 / -arm64, then each tag points to both.
set -eu
image="${1:?image}"; dir="${2:?dir}"; name="${3:?build name}"; shift 3
[ "$#" -gt 0 ] || { echo "publish.sh: no tags" >&2; exit 2; }
refs=""
for arch in amd64 arm64; do
  loaded="$(docker load -q -i "$dir/image-$arch.tar" | sed -n 's/^Loaded image: //p' | head -n 1)"
  [ -n "$loaded" ] || { echo "::error title=Publish::image-$arch.tar could not be loaded"; exit 1; }
  got="$(docker image inspect -f '{{.Architecture}}' "$loaded")"
  [ "$got" = "$arch" ] || { echo "::error title=Publish::image-$arch.tar is $got"; exit 1; }
  docker tag "$loaded" "$image:$name-$arch"
  docker push -q "$image:$name-$arch"
  refs="$refs $image:$name-$arch"
done
for tag in "$@"; do
  # shellcheck disable=SC2086
  docker buildx imagetools create -t "$image:$tag" $refs
  echo "published $image:$tag"
done
