#!/usr/bin/env bash
# Collect SasanLabs VulnerableApp episodes in resettable chunks.
#
# Episodes here hold real state (persisted comments for the stored-XSS module, a
# per-container poisoned cache fragment for the cache module), so the
# stack is recreated every CHUNK episodes (H2 is in-memory and reseeded by the app on
# startup, so a container recreate is a full reset). CachePoisoning is stateful.
#
# Usage: batch.sh [out_prefix] [total_episodes] [chunk] [seed]
#   batch.sh raw_vulnapp 14 7            -> 2 chunks of 7
# Env: WORKER_ID, BROAD_RATIO, BLANK_RETRIES (forwarded to collect.py)
set -u

HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
PREFIX="${1:-raw_vulnapp}"
TOTAL="${2:-14}"
CHUNK="${3:-7}"
SEED="${4:-$(date +%s)}"
WID="${WORKER_ID:-0}"
BROAD="${BROAD_RATIO:-0.30}"
RETRIES="${BLANK_RETRIES:-3}"
NET="${NET:-vulnapp-net}"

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
    -e TARGET="http://target:9090" \
    -e MARKER="AuthenticationVulnerability" \
    -e MARKER_PATH="/VulnerableApp/allEndPointJson" \
    -e APP=vulnerableapp \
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
