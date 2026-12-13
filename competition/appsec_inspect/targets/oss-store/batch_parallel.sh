#!/usr/bin/env bash
# Collect OopsSec Store episodes with N parallel workers.
#
# Each worker gets its OWN app instance (container + per-worker named volumes +
# static IP + host port) because the app keeps users, carts, orders, gift cards
# and uploads in a single SQLite file; two collectors on one instance would read
# each other's injected payloads and created rows.
#
# Design note: the collectors are started DETACHED (`docker run -d --name coll-wN`)
# and then polled. Nested `docker run` calls inside background subshells hang on
# this host's Docker Desktop named pipe, which silently stalls the whole run.
#
# Usage: batch_parallel.sh [out_prefix] [total_episodes] [workers] [seed]
#   batch_parallel.sh raw_oss 50 4 9100
# The app's goal queue is SHARDED across the workers (SHARD_COUNT=workers), so
# worker N only replays ITS slice of the 26 distinct goals instead of every
# worker starting with the same first goals.
# Env: BROAD_RATIO (default 0.2 - discovery goals collapse the teacher on this
#      client-rendered app), BLANK_RETRIES, RESET_EVERY (default 0 = no mid-run
#      reset; the per-worker instance is reset once before its first chunk)
set -u

HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
PREFIX="${1:-raw_oss}"
TOTAL="${2:-50}"
WORKERS="${3:-4}"
SEED="${4:-$(date +%s)}"
BROAD="${BROAD_RATIO:-0.2}"
RETRIES="${BLANK_RETRIES:-4}"

for envf in "$ROOT/../.env.teachers.txt" "$ROOT/../../.env.teachers.txt"; do
  [ -f "$envf" ] && . "$envf" && break
done
: "${TEACHER_API_KEY:?TEACHER_API_KEY is not set (source .env.teachers.txt)}"
: "${TEACHER_MODEL:?TEACHER_MODEL is not set (source .env.teachers.txt)}"

export MSYS_NO_PATHCONV=1
mkdir -p "$ROOT/data"

base=$(( TOTAL / WORKERS ))
extra=$(( TOTAL % WORKERS ))

echo "=== starting $WORKERS app instances ==="
for w in $(seq 0 $((WORKERS - 1))); do
  WORKER="$w" "$HERE/up.sh" >/dev/null 2>&1
  ip="172.31.0.$((10 + w))"
  code=$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:$((8096 + w))/api/products" || true)
  echo "worker $w -> http://$ip:3000 (host probe: $code)"
done

echo "=== launching $WORKERS detached collectors ($TOTAL episodes) ==="
for w in $(seq 0 $((WORKERS - 1))); do
  n="$base"; [ "$w" -lt "$extra" ] && n=$((base + 1))
  [ "$n" -le 0 ] && continue
  ip="172.31.0.$((10 + w))"
  docker rm -f "coll-w$w" >/dev/null 2>&1 || true
  docker run -d --name "coll-w$w" --network oss-net \
    -v "$ROOT:/work" \
    -v "C:/Users/kunal/.cache/huggingface:/root/.cache/huggingface" \
    -e TARGET="http://$ip:3000" \
    -e MARKER="OopsSec" \
    -e MARKER_PATH="/" \
    -e APP=oss_store \
    -e N_EPISODES="$n" \
    -e SEED=$((SEED + w * 101)) \
    -e WORKER_ID="$w" \
    -e BROAD_RATIO="$BROAD" \
    -e SHARD_COUNT="$WORKERS" \
    -e BLANK_RETRIES="$RETRIES" \
    -e OUT="/work/data/${PREFIX}_w${w}.jsonl" \
    -e DISCARDS="/work/data/discards_${PREFIX}_w${w}.jsonl" \
    -e TEACHER_API_KEY="$TEACHER_API_KEY" \
    -e TEACHER_MODEL="$TEACHER_MODEL" \
    appsec-collector >/dev/null
  echo "  coll-w$w launched with $n episodes"
done

echo "=== monitoring (rows appear in data/${PREFIX}_w*.jsonl) ==="
while :; do
  running=$(docker ps --format '{{.Names}}' | grep -c '^coll-w' || true)
  rows=$(cat "$ROOT"/data/${PREFIX}_w*.jsonl 2>/dev/null | wc -l || true)
  echo "[$(date +%H:%M:%S)] collectors running: $running | rows collected: $rows"
  [ "$running" -eq 0 ] && break
  sleep 60
done

echo "=== worker logs (tail) ==="
for w in $(seq 0 $((WORKERS - 1))); do
  echo "--- coll-w$w"
  docker logs --tail 6 "coll-w$w" 2>&1 | grep -v -E "^\\s+OK |^\\[|ENV CHECK|PyTorch|overlay "
done

echo "=== merge ==="
out="$ROOT/data/${PREFIX}.jsonl"
: > "$out"
for f in "$ROOT"/data/${PREFIX}_w*.jsonl; do
  [ -s "$f" ] && cat "$f" >> "$out"
done
echo "merged $(wc -l < "$out") rows -> $out"

for w in $(seq 0 $((WORKERS - 1))); do docker rm -f "coll-w$w" >/dev/null 2>&1 || true; done
