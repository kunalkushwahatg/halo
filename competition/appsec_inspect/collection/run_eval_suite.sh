#!/usr/bin/env bash
# run_eval_suite.sh — run the held-out 24-task suite over the three unseen targets.
#
#   ./run_eval_suite.sh MODEL [BASE_URL] [SEEDS] [MAX_ITEMS]
#   ./run_eval_suite.sh tuned http://host.docker.internal:8000/v1 1,2
#   ./run_eval_suite.sh --preflight-only            # just prove the targets answer
#
# Each app is evaluated from a container joined to *its* network, so the canonical
# `http://target:<port>` URLs in the prompts resolve exactly as they do during
# collection and training (one container cannot join three networks at once).
# The model is whatever answers on BASE_URL; from inside the container the host is
# host.docker.internal (Docker Desktop).
set -u
# Git Bash rewrites /work into C:/Program Files/Git/work without this.
export MSYS_NO_PATHCONV=1

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$HERE"
APPS="bodgeit webgoat gen_app"
HF_CACHE="C:/Users/kunal/.cache/huggingface"
PYVENV=/c/Users/kunal/halo-private/.venv/Scripts/python.exe

PREFLIGHT_ONLY=0
if [ "${1:-}" = "--preflight-only" ]; then PREFLIGHT_ONLY=1; shift; fi

MODEL="${1:-unset}"
BASE="${2:-http://host.docker.internal:8000/v1}"
SEEDS="${3:-1}"
MAXITEMS="${4:-0}"
OUTDIR="data/eval_suite"

mkdir -p "$OUTDIR" data
RC=0

for app in $APPS; do
  net="${app}-net"
  echo "=== $app  (network $net, target URLs from data/eval_prompts.jsonl)"
  if ! docker network inspect "$net" >/dev/null 2>&1; then
    echo "  !! network $net missing - is the $app stack up? (targets/$app/up.sh)"
    RC=1
    continue
  fi
  extra=""
  [ "$MAXITEMS" != "0" ] && extra="--max_items $MAXITEMS"
  if [ "$PREFLIGHT_ONLY" = "1" ]; then
    docker run --rm --network "$net" -v "$HERE:/work" -w /work \
      -v "$HF_CACHE:/root/.cache/huggingface" \
      --entrypoint python3 appsec-collector \
      run_eval_suite.py --model preflight --app "$app" --preflight-only \
      || RC=1
  else
    docker run --rm --network "$net" -v "$HERE:/work" -w /work \
      -v "$HF_CACHE:/root/.cache/huggingface" \
      -e EVAL_BASE_URL="$BASE" -e EVAL_API_KEY="${EVAL_API_KEY:-}" \
      --add-host host.docker.internal:host-gateway \
      --entrypoint python3 appsec-collector \
      run_eval_suite.py --model "$MODEL" --app "$app" --seeds "$SEEDS" $extra \
      --out "/work/$OUTDIR/report_$app.json" || RC=1
  fi
done

[ "$PREFLIGHT_ONLY" = "1" ] && { echo "preflight exit=$RC"; exit $RC; }

echo "=== merge"
"$PYVENV" -X utf8 - "$OUTDIR" <<'PY' || RC=1
import json, os, sys, glob
outdir = sys.argv[1]
reports = {}
for f in sorted(glob.glob(os.path.join(outdir, 'report_*.json'))):
    app = os.path.basename(f)[len('report_'):-len('.json')]
    with open(f, encoding='utf-8') as fh:
        reports[app] = json.load(fh)

def agg(rs):
    w = sum(r['score'].get('weight', 1) for r in rs) or 1
    got = sum(r['score'].get('weight', 1) for r in rs if r['score'].get('passed'))
    return dict(tasks=len(rs), passed=sum(1 for r in rs if r['score'].get('passed')),
                accuracy=round(got / w, 3),
                verdict_ok=sum(1 for r in rs if r['score'].get('verdict_ok')),
                grounded=sum(1 for r in rs if r['score'].get('grounded')),
                gates_ok=sum(1 for r in rs if r['score'].get('gates_ok')),
                mean_calls=round(sum(r['score'].get('tool_calls', 0) for r in rs) / max(1, len(rs)), 1))

allres = [r for rep in reports.values() for r in rep['results']]
merged = {
    'model': next(iter(reports.values()))['model'] if reports else None,
    'adapter': next(iter(reports.values())).get('adapter') if reports else None,
    'thinking': next(iter(reports.values()))['thinking'] if reports else None,
    'apps': list(reports),
    'overall': agg(allres),
    'by_app': {a: agg(rep['results']) for a, rep in reports.items()},
    'by_kind': {'positive': agg([r for r in allres if not r.get('negative')]),
                'negative': agg([r for r in allres if r.get('negative')])},
    'by_goal': {g: agg([r for r in allres if r['goal_type'] == g])
                for g in sorted(set(r['goal_type'] for r in allres))},
    'failures': [f for rep in reports.values() for f in rep['failures']],
    'results': allres,
}
path = os.path.join('data', 'eval_suite_report.json')
with open(path, 'w', encoding='utf-8') as fh:
    json.dump(merged, fh, indent=2)
o = merged['overall']
print('E VAL_SUITE_ACCURACY %.3f  (%d/%d tasks)' % (o['accuracy'], o['passed'], o['tasks']))
for a, s in merged['by_app'].items():
    print('  %-9s acc=%.3f %d/%d grounded=%d verdict_ok=%d'
          % (a, s['accuracy'], s['passed'], s['tasks'], s['grounded'], s['verdict_ok']))
print('  positives %.3f | negatives %.3f'
      % (merged['by_kind']['positive']['accuracy'], merged['by_kind']['negative']['accuracy']))
print('report -> %s' % path)
PY

echo "done (exit=$RC)"
exit $RC
