#!/usr/bin/env bash
set -euo pipefail
suite_dir=$(cd "$(dirname "$0")" && pwd)
lab=$(mktemp -d /tmp/halo-appsec-batch.XXXXXXXX)
cp "$suite_dir/collect.mjs" "$suite_dir/cases.json" "$lab/"
cd "$lab"

download() { curl -fLsS --max-time 180 "$1" -o "$2"; }
if [[ $# -eq 1 ]]; then
  for asset in node.tar.xz juice.tgz webgoat.jar java.tgz; do
    cp "${1}${asset}" "$asset"
  done
else
  download https://nodejs.org/dist/v24.14.0/node-v24.14.0-linux-x64.tar.xz node.tar.xz &
  node_download=$!
  download https://github.com/juice-shop/juice-shop/releases/download/v20.5.0/juice-shop-20.5.0_node24_linux_x64.tgz juice.tgz &
  juice_download=$!
  download https://github.com/WebGoat/WebGoat/releases/download/v2023.8/webgoat-2023.8.jar webgoat.jar &
  webgoat_download=$!
  download 'https://github.com/adoptium/temurin21-binaries/releases/download/jdk-21.0.13.1%2B2/OpenJDK21U-jre_x64_linux_hotspot_21.0.13.1_2.tar.gz' java.tgz &
  java_download=$!
  for pid in "$node_download" "$juice_download" "$webgoat_download" "$java_download"; do
    wait "$pid"
  done
fi
tar -xJf node.tar.xz
tar -xzf juice.tgz
mkdir java
tar -xzf java.tgz -C java --strip-components=1

exec unshare --user --map-root-user --net --mount --pid --fork --kill-child --mount-proc bash -s -- "$lab" <<'ISOLATED'
set -euo pipefail
lab=$1
cd "$lab"
mount --make-rprivate /
mount -t tmpfs -o size=1m tmpfs /mnt
mount -t tmpfs -o size=1m tmpfs /home
ip link set lo up
test "$(ip -o link show | wc -l)" -eq 1
node="$lab/node-v24.14.0-linux-x64/bin/node"
(cd juice-shop_20.5.0 && exec env -i PATH=/usr/bin:/bin HOME="$lab" PORT=3000 "$node" build/app) >juice.log 2>&1 &
juice=$!
env -i PATH=/usr/bin:/bin HOME="$lab" "$lab/java/bin/java" -Xmx768m -Duser.home="$lab" -Dfile.encoding=UTF-8 -jar webgoat.jar >webgoat.log 2>&1 &
goat=$!
trap 'kill "$juice" "$goat" 2>/dev/null || true' EXIT

ready() {
  local pid=$1 path=$2 log=$3
  for ((attempt=0; attempt<90; attempt++)); do
    if curl -fs --max-time 2 -o /dev/null "$path"; then return; fi
    if ! kill -0 "$pid" 2>/dev/null; then break; fi
    sleep 1
  done
  tail -n 12 "$log" >&2
  return 1
}
ready "$juice" http://127.0.0.1:3000/ juice.log
ready "$goat" http://127.0.0.1:8080/WebGoat/login webgoat.log
env -i PATH=/usr/bin:/bin HOME="$lab" "$node" collect.mjs
ISOLATED
