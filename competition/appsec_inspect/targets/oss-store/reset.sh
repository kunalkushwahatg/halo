#!/usr/bin/env bash
# Full reset for one OopsSec Store worker: SQLite, uploads and invoices live in
# per-worker named volumes, so a reset drops the container AND those volumes.
#   WORKER=2 ./reset.sh      # only worker 2's instance
set -e
export MSYS_NO_PATHCONV=1
WORKER="${WORKER:-0}"
NAME="oss-web${WORKER:+-$WORKER}"
VDATA="oss-data${WORKER:+-$WORKER}"
VUP="oss-uploads${WORKER:+-$WORKER}"
VDOC="oss-documents${WORKER:+-$WORKER}"
docker rm -f "$NAME" >/dev/null 2>&1 || true
docker volume rm -f "$VDATA" "$VUP" "$VDOC" >/dev/null 2>&1 || true
cd "$(dirname "$0")"
WORKER="$WORKER" ./up.sh
