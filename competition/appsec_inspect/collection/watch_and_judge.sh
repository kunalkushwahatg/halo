#!/usr/bin/env bash
# Wait for the six generation runs to finish (each batch.sh writes data/raw_<app>.jsonl
# at the end), then run the LLM judge on every batch and leave data/EVAL_DONE.txt.
set -u
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$HERE"
PY=/c/Users/kunal/halo-private/.venv/Scripts/python.exe
APPS="sqli bwapp vulnapp pygoat nodegoat vapi"
DEADLINE=$(( $(date +%s) + 4 * 3600 ))

echo "[watch] $(date -u +%H:%M:%SZ) waiting for generation: $APPS"
for a in $APPS; do
  while [ ! -s "data/raw_$a.jsonl" ]; do
    if [ "$(date +%s)" -gt "$DEADLINE" ]; then
      echo "[watch] TIMEOUT waiting for $a"; break 2
    fi
    sleep 30
  done
  echo "[watch] generation done: $a ($(wc -l < "data/raw_$a.jsonl") rows) $(date -u +%H:%M:%SZ)"
done

echo "[watch] $(date -u +%H:%M:%SZ) starting judge"
for a in $APPS; do
  [ -s "data/raw_$a.jsonl" ] || continue
  echo "[judge] $a ($(wc -l < "data/raw_$a.jsonl") rows) $(date -u +%H:%M:%SZ)"
  "$PY" -X utf8 audit_judge.py --in "data/raw_$a.jsonl" --out "data/audit_$a.jsonl" \
      --workers 4 >> "data/log_judge_$a.txt" 2>&1
  echo "[judge] $a exited $? $(date -u +%H:%M:%SZ)"
done

"$PY" -X utf8 - <<'EOF' > data/EVAL_DONE.txt 2>&1
import json, glob, collections
print('app        rows  KEEP  SLICE  DROP  ERROR')
tot = collections.Counter()
for f in sorted(glob.glob('data/audit_*.jsonl')):
    app = f.split('audit_')[1].rsplit('.', 1)[0]
    c = collections.Counter()
    n = 0
    for line in open(f, encoding='utf-8'):
        line = line.strip()
        if not line:
            continue
        try:
            r = json.loads(line)
        except Exception:
            continue
        n += 1
        c[str(r.get('decision'))] += 1
    print('%-10s %4d %5d %6d %5d %6d' % (app, n, c['KEEP'], c['SLICE'], c['DROP'], c['ERROR']))
    for k, v in c.items():
        tot[k] += v
    tot['rows'] += n
print('%-10s %4d %5d %6d %5d %6d' % ('TOTAL', tot['rows'], tot['KEEP'], tot['SLICE'], tot['DROP'], tot['ERROR']))
EOF
echo "[watch] ALL DONE $(date -u +%H:%M:%SZ)"
