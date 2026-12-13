#!/usr/bin/env bash
# run_eval.sh — score one model on the 24 held-out AppSec tasks. This is the command in
# competition/submission.yaml (`run.command`), and it needs no Docker, no target
# containers and no API tokens:
#
#   bash competition/appsec_inspect/run_eval.sh kunalkushwaha/gpt-oss-20b-appsec-lora
#   bash competition/appsec_inspect/run_eval.sh                # the base model
#
# The three targets (BodgeIt, WebGoat, the generated Flask app) are served from
# fixtures/replay_cache.json.gz, a frozen snapshot recorded off the live apps
# (`record_fixtures.py`). The same snapshot answers the base model and the adapter, so
# the two are compared on identical evidence.
#
# What the first argument may be:
#   <org>/<repo>[/<checkpoint>]   a PEFT adapter  -> base model + LoRA
#                                 a merged export -> served directly
#   "" | base                     openai/gpt-oss-20b, untouched
#
# Env: SEEDS (1,2,3), MAX_TURNS (24), OUT (data/eval_report.json),
#      BASE_MODEL (openai/gpt-oss-20b), PORTS (18107,18108,18109),
#      ENGINE (auto|vllm|hf), PREFLIGHT_ONLY (0|1)
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$HERE"

TARGET="${1:-}"
TARGET="${TARGET#hf://models/}"
TARGET="${TARGET%/}"
SEEDS="${SEEDS:-1,2,3}"
MAX_TURNS="${MAX_TURNS:-24}"
BASE_MODEL="${BASE_MODEL:-openai/gpt-oss-20b}"
PORTS="${PORTS:-18107,18108,18109}"
OUT="${OUT:-$HERE/data/eval_report.json}"
ENGINE="${ENGINE:-auto}"
PREFLIGHT_ONLY="${PREFLIGHT_ONLY:-0}"
if [ -n "${PYTHON:-}" ]; then
  PY="$PYTHON"
elif command -v python3 >/dev/null 2>&1 && python3 -c "import sys" >/dev/null 2>&1; then
  PY=python3
else
  PY=python
fi

say() { printf '[run_eval] %s\n' "$*"; }

CACHE="$HERE/fixtures/replay_cache.json.gz"
PROMPTS="$HERE/evaldata/eval_prompts.jsonl"
[ -f "$CACHE" ] || { say "missing $CACHE"; exit 2; }
[ -f "$PROMPTS" ] || { say "missing $PROMPTS"; exit 2; }
mkdir -p "$HERE/data"

# ---------------------------------------------------------------- targets (replay)
say "starting the replay targets on $PORTS"
"$PY" "$HERE/replay_server.py" --cache "$CACHE" --ports "$PORTS" \
      --miss-log "$HERE/data/replay_misses.log" &
REPLAY_PID=$!
VLLM_PID=""
cleanup() {
  kill "$REPLAY_PID" 2>/dev/null || true
  [ -n "$VLLM_PID" ] && kill "$VLLM_PID" 2>/dev/null || true
  wait 2>/dev/null || true
}
trap cleanup EXIT

READY=0
for _ in $(seq 1 60); do
  if "$PY" -c "
import socket, sys
for port in [int(p) for p in '$PORTS'.split(',')]:
    try:
        socket.create_connection(('127.0.0.1', port), timeout=2).close()
    except Exception:
        sys.exit(1)
" 2>/dev/null; then READY=1; break; fi
  sleep 1
done
[ "$READY" = "1" ] || { say "replay targets did not come up"; exit 2; }
say "replay targets up"

P1=$(echo "$PORTS" | cut -d, -f1); P2=$(echo "$PORTS" | cut -d, -f2); P3=$(echo "$PORTS" | cut -d, -f3)
MAP="bodgeit=http://127.0.0.1:$P1/bodgeit,webgoat=http://127.0.0.1:$P2/WebGoat,gen_app=http://127.0.0.1:$P3"

# ---------------------------------------------------------------- which model
MODE="base"; ADAPTER_DIR=""; HF_MODEL="$BASE_MODEL"
if [ -n "$TARGET" ] && [ "$TARGET" != "base" ]; then
  KIND="$("$PY" - "$TARGET" <<'PYKIND'
import sys
from huggingface_hub import HfApi
t = sys.argv[1]
parts = t.split('/')
repo = '/'.join(parts[:2])
sub = '/'.join(parts[2:])
files = HfApi().list_repo_files(repo, repo_type='model')
want = (sub + '/') if sub else ''
names = [f[len(want):] for f in files if f.startswith(want)]
if any(n == 'adapter_config.json' for n in names):
    print('lora')
elif any(n == 'model.safetensors.index.json' for n in names) or any(n == 'config.json' for n in names):
    print('full')
else:
    print('none')
PYKIND
)"
  say "target $TARGET -> $KIND"
  case "$KIND" in
    lora|full)
      ADAPTER_DIR="$HERE/.adapter"
      rm -rf "$ADAPTER_DIR"; mkdir -p "$ADAPTER_DIR"
      "$PY" - "$TARGET" "$ADAPTER_DIR" <<'PYDL'
import sys
from huggingface_hub import snapshot_download
t, dst = sys.argv[1], sys.argv[2]
parts = t.split('/')
repo = '/'.join(parts[:2]); sub = '/'.join(parts[2:])
snapshot_download(repo, repo_type='model', local_dir=dst,
                  allow_patterns=([sub + '/*'] if sub else None))
PYDL
      if [ "$KIND" = "lora" ]; then
        MODE="lora"
        CFG=$(find "$ADAPTER_DIR" -name adapter_config.json | head -1)
        [ -n "$CFG" ] || { say "adapter_config.json not found under $TARGET"; exit 2; }
        ADAPTER_DIR="$(dirname "$CFG")"
      else
        MODE="full"
        IDX=$(find "$ADAPTER_DIR" -name model.safetensors.index.json | head -1)
        [ -n "$IDX" ] || { say "merged weights not found under $TARGET"; exit 2; }
        HF_MODEL="$(dirname "$IDX")"
      fi
      ;;
    *)
      say "cannot tell what $TARGET holds (no adapter_config.json, no weights)"; exit 2
      ;;
  esac
fi

# ---------------------------------------------------------------- generation backend
USE_VLLM=0
if [ "$ENGINE" = "vllm" ]; then USE_VLLM=1
elif [ "$ENGINE" = "auto" ] && "$PY" -c "import vllm" >/dev/null 2>&1; then USE_VLLM=1; fi

COMMON=(--items "$PROMPTS" --map "$MAP" --seeds "$SEEDS" --max_turns "$MAX_TURNS"
        --creds "webgoat=seedcheck/Seedcheck1" --tokenizer openai/gpt-oss-20b
        --out "$OUT" --rows-out "${OUT%.json}.jsonl")
[ -n "${MAX_ITEMS:-}" ] && COMMON+=(--max_items "$MAX_ITEMS")

if [ "$PREFLIGHT_ONLY" = "1" ]; then
  say "preflight only"
  EVAL_FAMILY=gptoss "$PY" "$HERE/run_eval_suite.py" "${COMMON[@]}" --model target --preflight-only \
      --skip-preflight 2>/dev/null || true
  EVAL_FAMILY=gptoss "$PY" "$HERE/run_eval_suite.py" "${COMMON[@]}" --model target --preflight-only
  exit 0
fi

if [ "$USE_VLLM" = "1" ]; then
  say "engine: vLLM"
  SERVE=(vllm serve "$HF_MODEL" --port 8000 --served-model-name target
         --max-model-len 32768 --trust-remote-code --gpu-memory-utilization 0.85)
  SERVED="target"
  if [ "$MODE" = "lora" ]; then
    # a LoRA module may not carry the same name as the served base model
    # (vLLM: "The lora adapter ... conflicts with a served base model")
    SERVE+=(--enable-lora --lora-modules "target-lora=$ADAPTER_DIR" --max-lora-rank 64)
    SERVED="target-lora"
  fi
  "${SERVE[@]}" > "$HERE/data/vllm_eval.log" 2>&1 &
  VLLM_PID=$!
  OK=0
  for _ in $(seq 1 240); do
    if "$PY" -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8000/v1/models',timeout=3)" 2>/dev/null; then OK=1; break; fi
    sleep 5
  done
  if [ "$OK" != "1" ]; then
    say "vLLM did not come up — last lines of data/vllm_eval.log:"
    tail -30 "$HERE/data/vllm_eval.log" || true
    exit 3
  fi
  say "vLLM ready"
  EXTRA=(--model "$SERVED" --base-url http://127.0.0.1:8000/v1 --api completions)
else
  say "engine: transformers (this image has no vLLM)"
  EXTRA=(--model "$HF_MODEL" --backend hf --hf-model "$HF_MODEL")
  [ "$MODE" = "lora" ] && EXTRA+=(--hf-adapter "$ADAPTER_DIR")
fi

set +e
EVAL_FAMILY=gptoss "$PY" "$HERE/run_eval_suite.py" "${COMMON[@]}" "${EXTRA[@]}" \
    ${TARGET:+--adapter "$TARGET"}
RC=$?
set -e

"$PY" - "$OUT" <<'PYSUM' || true
import json, sys
d = json.load(open(sys.argv[1], encoding='utf-8'))
o = d['overall']
print('\n=== %s (adapter: %s) ===' % (d.get('model'), d.get('adapter') or 'none'))
print('passed %d/%d = %.3f | verdict_ok %d | grounded %d | gates_ok %d | mean_calls %.1f'
      % (o['passed'], o['tasks'], o['accuracy'], o['verdict_ok'], o['grounded'],
         o['gates_ok'], o['mean_calls']))
for app, v in sorted(d['by_app'].items()):
    print('  %-9s %d/%d' % (app, v['passed'], v['tasks']))
PYSUM
say "report: $OUT"
exit $RC
