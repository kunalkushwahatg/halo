#!/usr/bin/env bash
# env_check.sh — verify the collector sandbox before ANY teacher episode runs.
# Runs INSIDE the container (also safe on any Linux box). Exit 1 = do not collect.
set -u
fail=0
ok()   { echo "  OK       $1"; }
miss() { echo "  MISSING  $1"; fail=1; }

echo "[1] shell & core CLI"
[ -x /bin/bash ]  && ok "GNU bash at /bin/bash ($(bash --version | head -1))" || miss "bash"
command -v curl  >/dev/null && ok "curl ($(curl --version | head -1))"        || miss "curl"
command -v python3 >/dev/null && python3 -c 'print(1)' >/dev/null 2>&1 \
                               && ok "python3 ($(python3 -V 2>&1))"           || miss "python3"
command -v jq     >/dev/null && ok "jq"        || miss "jq (optional, python covers JSON)"
command -v grep   >/dev/null && grep --version | grep -q GNU && ok "GNU grep" || miss "GNU grep"
for t in sed awk head tail wc base64 xxd openssl sqlite3 timeout; do
    command -v "$t" >/dev/null && ok "$t" || miss "$t"
done

echo "[2] python stdlib for agent one-liners"
python3 - <<'EOF' || fail=1
import urllib.request, urllib.parse, json, sqlite3, base64, hmac, hashlib, re
print("  OK       urllib/parse/json/sqlite3/base64/hmac/hashlib/re")
EOF
python3 -c 'import transformers, requests; print("  OK       transformers + requests")' || fail=1

echo "[3] filesystem & isolation"
mkdir -p /tmp && touch /tmp/_probe >/dev/null 2>&1 && rm -f /tmp/_probe \
    && ok "/tmp writable" || { miss "/tmp writable"; fail=1; }
df -h /tmp | tail -1
[ ! -e /var/run/docker.sock ] && ok "docker.sock absent" || miss "docker.sock PRESENT (isolation risk)"
[ ! -d /var/lib/docker ]      && ok "/var/lib/docker absent" || miss "/var/lib/docker PRESENT"
ip_available=$(command -v ip >/dev/null && echo 1 || echo 0)

echo "[4] secrets NOT in the agent's environment (exec_tool strips env anyway)"
python3 - <<'EOF'
import sys
sys.path.insert(0, '/work')
import os
# exec_tool runs bash with a stripped env; verify the strip works here too
from eval_lib import _safe_env
env = _safe_env()
bad = [k for k in env if 'KEY' in k.upper() or 'TOKEN' in k.upper() or k == 'HF_TOKEN']
print('  OK       _safe_env hides secrets' if not bad else '  MISSING  _safe_env leaks: %s' % bad)
sys.exit(1 if bad else 0)
EOF
[ $? -ne 0 ] && fail=1

echo "[5] target reachability (skip when TARGET unset)"
if [ -n "${TARGET:-}" ]; then
    path="${MARKER_PATH:-/}"
    code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 "$TARGET$path")
    case "$code" in
        2*|3*) ok "target $TARGET$path reachable (HTTP $code)" ;;
        *) miss "target $TARGET$path -> HTTP $code" ;;
    esac
else
    echo "  [skip] TARGET not set"
fi

if [ "$fail" -ne 0 ]; then
    echo "ENV CHECK FAILED — do not collect on this environment."
    exit 1
fi
echo "ENV CHECK PASSED — safe to collect."
