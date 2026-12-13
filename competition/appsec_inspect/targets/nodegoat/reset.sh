#!/usr/bin/env bash
# Full state reset for the NodeGoat stack.
#
# Everything an episode can write lives in MongoDB (`nodegoat` db: memos,
# contributions, profile edits, signups) or in the app container's own
# filesystem, so a reset means:
#   1. drop both containers of this stack,
#   2. drop the mongo data volume (all collections gone),
#   3. bring the stack back up -- the image entrypoint re-runs the upstream
#      seeder (`node artifacts/db-reset.js`), and up.sh re-asserts it.
#
# Touches only nodegoat / nodegoat-db / nodegoat-db-data / nodegoat-net.
set -e
export MSYS_NO_PATHCONV=1

HERE="$(cd "$(dirname "$0")" && pwd)"
NET=nodegoat-net
APP=nodegoat
DB=nodegoat-db
VOL=nodegoat-db-data

for name in "$APP" "$DB"; do
  docker rm -f "$name" >/dev/null 2>&1 || true
done
for _ in 1 2 3 4 5 6 7 8 9 10; do
  left=$(docker ps -a --format '{{.Names}}' | grep -cxE "($APP|$DB)" || true)
  [ "$left" = "0" ] && break
  sleep 1
done

docker volume rm -f "$VOL" >/dev/null 2>&1 || true
echo "reset: containers and volume $VOL removed"

exec "$HERE/up.sh"
