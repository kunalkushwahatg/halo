#!/usr/bin/env bash
# Collect SQLi-Labs episodes in resettable chunks.
#
# Episodes here write real state (Less-24 registers accounts, Less-18/19 append
# to the uagents/referers tables, stored XSS lands in the users table), so the
# stack is recreated every CHUNK episodes. reset.sh re-imports sql-lab.sql,
# which restores exactly the 8 seeded users and empties the log tables.
#
# Usage: batch.sh [out_prefix] [total_episodes] [chunk] [seed]
#   batch.sh raw_sqli 14 7            -> 2 chunks of 7
# Env: WORKER_ID, BROAD_RATIO, BLANK_RETRIES (forwarded to collect.py)
set -u

HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
PREFIX="${1:-raw_sqli}"
TOTAL="${2:-14}"
CHUNK="${3:-7}"
SEED="${4:-$(date +%s)}"
WID="${WORKER_ID:-0}"
BROAD="${BROAD_RATIO:-0.30}"
RETRIES="${BLANK_RETRIES:-3}"
NET="${NET:-sqli-net}"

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
  docker run --rm --network "$NET" \
    -v "$ROOT:/work" \
    -v "C:/Users/kunal/.cache/huggingface:/root/.cache/huggingface" \
    -e TARGET="http://target:80" \
    -e MARKER="Your Login name:Dumb" \
    -e MARKER_PATH="/Less-1/?id=1" \
    -e APP=sqli_labs \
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
