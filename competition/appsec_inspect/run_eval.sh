#!/usr/bin/env bash
# One command that scores a model on the held-out eval cases.
# The judges run this on the base model and on the trained checkpoint:
#   bash competition/appsec_inspect/run_eval.sh [MODEL_OR_ADAPTER_REPO]
# Resolution order: $1, then $MODEL_ID / $HF_MODEL_ID; default = base Inkling.
# A repo id other than the base model is treated as a LoRA adapter repo.
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
BASE="thinkingmachines/Inkling-2-Mini"
MODEL="${1:-${MODEL_ID:-${HF_MODEL_ID:-$BASE}}}"
CASES="${EVAL_CASES:-$HERE/eval_cases.json}"
SEEDS="${EVAL_SEEDS:-1,2,3}"
OUT="${EVAL_OUT:-/tmp/eval_results.json}"

ADAPTER_ARGS=()
if [[ "$MODEL" != "$BASE" ]]; then
  ADAPTER_ARGS=(--adapter "$MODEL")
fi

python "$HERE/eval.py" --model "$BASE" "${ADAPTER_ARGS[@]}" \
  --cases "$CASES" --seeds "$SEEDS" --out "$OUT"
