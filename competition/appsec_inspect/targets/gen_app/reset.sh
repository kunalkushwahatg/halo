#!/usr/bin/env bash
# Full state reset for the gen_app target.
#
# gen_app keeps 100% of its mutable state inside the container filesystem and
# has no volume and no seeder service:
#   /app/appdata_4242.db   the seeded SQLite rows (created by the app on boot)
#   /app/uploads/*         files an episode uploaded
# so removing the container and re-running up.sh restores the exact same seeded
# instance: the DB is rebuilt from the image's own app.py + the fixed seed, and
# uploads/ starts empty again. Nothing an evaluation episode wrote survives.
# The image itself is untouched (no rebuild), and no other stack is touched.
set -e
export MSYS_NO_PATHCONV=1
cd "$(dirname "$0")"
NAME=gen_app
NET=gen_app-net

docker rm -f "$NAME" >/dev/null 2>&1 || true

# up.sh recreates the container, recreates (only if missing) the network, waits
# for readiness and re-asserts marker + seed + live-bug state.
./up.sh

# Assert the reset really produced a clean state: exactly one seeded DB file,
# an empty uploads dir, and no leftover probe artefacts.
docker exec "$NAME" sh -c 'ls /app/appdata_4242.db >/dev/null && echo db-present'
leftovers=$(docker exec "$NAME" sh -c 'ls -A /app/uploads 2>/dev/null | wc -l' | tr -d '[:space:]')
[ "$leftovers" = "0" ] || { echo "FAILED: uploads dir not empty after reset ($leftovers files)" >&2; exit 1; }
echo "gen_app reset clean: fresh container on $NET, seeded DB present, uploads/ empty"
