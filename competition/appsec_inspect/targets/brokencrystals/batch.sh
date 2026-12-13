#!/usr/bin/env bash
# Collect dvws-node episodes in resettable chunks.
#
# Episodes on this target mutate real state (prototype/notification fields,
# wallet balances, created users, uploaded files), so the stack is recreated
# every CHUNK episodes (default 8) - the seeder drops/recreates MySQL + Mongo
# on web-container start, which also clears every write a chunk made.
#
# Usage: batch.sh [out_prefix] [total_episodes] [chunk] [seed]
#   batch.sh raw_dvws 24 8          -> 3 chunks of 8, one file per chunk
# Env: WORKER_ID, BROAD_RATIO, BLANK_RETRIES (forwarded to collect.py)
set -u

HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
PREFIX="${1:-raw_dvws}"
TOTAL="${2:-12}"
CHUNK="${3:-8}"
SEED="${4:-$(date +%s)}"
WID="${WORKER_ID:-0}"
BROAD="${BROAD_RATIO:-0.35}"
RETRIES="${BLANK_RETRIES:-3}"
PORT="${TARGET_PORT:-8090}"

# Teacher credentials come from the repo-level env file.
for envf in "$ROOT/../.env.teachers.txt" "$ROOT/../../.env.teachers.txt"; do
  [ -f "$envf" ] && . "$envf" && break
done
: "${TEACHER_API_KEY:?TEACHER_API_KEY is not set (source .env.teachers.txt)}"
: "${TEACHER_MODEL:?TEACHER_MODEL is not set (source .env.teachers.txt)}"

export MSYS_NO_PATHCONV=1
mkdir -p "$ROOT/data"

remaining="$TOTAL"
chunk_index=0
while [ "$remaining" -gt 0 ]; do
  n="$CHUNK"
  [ "$remaining" -lt "$n" ] && n="$remaining"
  echo "=== chunk $chunk_index: $n episodes (fresh database) ==="
  "$HERE/reset.sh" >/dev/null || { echo "reset failed"; exit 1; }
  docker run --rm --network bc-net \
    -v "$ROOT:/work" \
    -v "C:/Users/kunal/.cache/huggingface:/root/.cache/huggingface" \
    -e TARGET="http://target:3000" \
    -e MARKER="awsBucket" \
    -e MARKER_PATH="/api/config" \
    -e APP=brokencrystals \
    -e N_EPISODES="$n" \
    -e SEED=$((SEED + chunk_index * 101)) \
    -e WORKER_ID="$WID" \
    -e BROAD_RATIO="$BROAD" \
    -e BLANK_RETRIES="$RETRIES" \
    -e OUT="/work/data/${PREFIX}_c${chunk_index}.jsonl" \
    -e DISCARDS="/work/data/discards_${PREFIX}_c${chunk_index}.jsonl" \
    -e TEACHER_API_KEY="$TEACHER_API_KEY" \
    -e TEACHER_MODEL="$TEACHER_MODEL" \
    appsec-collector
  remaining=$((remaining - n))
  chunk_index=$((chunk_index + 1))
done

echo "=== merge ==="
cat_out="$ROOT/data/${PREFIX}.jsonl"
: > "$cat_out"
for f in "$ROOT"/data/${PREFIX}_c*.jsonl; do
  [ -s "$f" ] && cat "$f" >> "$cat_out"
done
echo "merged $(wc -l < "$cat_out") rows -> $cat_out"
