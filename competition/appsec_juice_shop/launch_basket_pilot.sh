#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
lab=$(mktemp -d /tmp/halo-juice-live.XXXXXXXX)
cp capture_basket_pilot.mjs "$lab/capture.mjs"
cd "$lab"

curl -fLsS --max-time 150 https://github.com/juice-shop/juice-shop/releases/download/v20.5.0/juice-shop-20.5.0_node24_linux_x64.tgz -o juice.tgz </dev/null &
juice_download=$!
curl -fLsS --max-time 150 https://nodejs.org/dist/v24.14.0/node-v24.14.0-linux-x64.tar.xz -o node.tar.xz </dev/null &
node_download=$!
wait "$juice_download"
wait "$node_download"
tar -xzf juice.tgz
tar -xJf node.tar.xz

# Keep stdin open for the collector's one follow-up action.
exec unshare --user --map-root-user --net --mount --pid --fork --kill-child --mount-proc bash -c '
set -euo pipefail
lab=$1
mount --make-rprivate /
mount -t tmpfs -o size=1m tmpfs /mnt
mount -t tmpfs -o size=1m tmpfs /home
ip link set lo up
test "$(ip -o link show | wc -l)" -eq 1
node="$lab/node-v24.14.0-linux-x64/bin/node"
cd "$lab/juice-shop_20.5.0"
env -i PATH=/usr/bin:/bin HOME="$lab" PORT=3000 "$node" build/app </dev/null >"$lab/app.log" 2>&1 &
app=$!
trap "kill $app 2>/dev/null || true" EXIT
for attempt in {1..60}; do
  if curl -fs -o /dev/null http://127.0.0.1:3000/; then break; fi
  if ! kill -0 "$app" 2>/dev/null; then tail -n 12 "$lab/app.log" >&2; exit 1; fi
  sleep 1
done
env -i PATH=/usr/bin:/bin HOME="$lab" "$node" "$lab/capture.mjs" --interactive
' basket-pilot "$lab"
