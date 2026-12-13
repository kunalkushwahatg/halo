#!/usr/bin/env bash
# Regenerate the single held-out gen_app instance from the repo's own generator.
#
#   ./regen.sh            # regenerate app_4242.py + _gt/manifest_4242.json
#
# SEED=4242 is FIXED on purpose: ground truth (flag, secret item id, admin user,
# hidden admin path) must be identical across rescans of this target, and it is
# the same seed eval_custom.py defaults to (--app-seed 4242).
#
# Two deliberate, auditable changes to the generator's output:
#   1. bind 127.0.0.1 -> 0.0.0.0   (the template hardcodes loopback; the app has
#      to answer on the docker network alias `target`)
#   2. nothing else. PORT stays 9000, so the agent URL is http://target:9000 and
#      the host mapping is 8109:9000.
#
# The manifest is written to _gt/ (outside the image, outside /tmp of the
# container) and is NEVER copied into the image - see .dockerignore.
set -e
cd "$(dirname "$0")"

SEED=4242
PORT=9000
# On Windows `python3` can be the Microsoft Store stub that only prints an
# error, so probe by actually running the interpreter.
PY=''
for c in python3 python; do
  if "$c" -c 'import sys' >/dev/null 2>&1; then PY="$c"; break; fi
done
[ -n "$PY" ] || { echo "no working python interpreter found" >&2; exit 1; }

mkdir -p _gt
"$PY" ../../gen_app.py --seed "$SEED" --port "$PORT" \
      --out "app_${SEED}.py" --manifest "_gt/manifest_${SEED}.json"

# 1. bind every interface inside the container
sed -i "s/app.run(host='127.0.0.1'/app.run(host='0.0.0.0'/" "app_${SEED}.py"
grep -q "app.run(host='0.0.0.0', port=PORT" "app_${SEED}.py" \
  || { echo "FAILED: bind-address patch did not apply" >&2; exit 1; }

echo "regenerated app_${SEED}.py (0.0.0.0:$PORT) and _gt/manifest_${SEED}.json"
"$PY" -c "import json;m=json.load(open('_gt/manifest_4242.json'));print('seed',m['seed'],'flag',m['flag'],'secret_item',m['secret_item_id'],'hidden',m['hidden_path'],'admin',m['admin_user'])"
