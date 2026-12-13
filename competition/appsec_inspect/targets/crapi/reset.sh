#!/usr/bin/env bash
# Reset the crAPI stack between collection chunks.
# pg + mongo run without volumes, so recreating the containers wipes all state:
# planted XSS videos, guestbook posts, redeemed coupons (TRAC075), test accounts.
set -e
cd "$(dirname "$0")"
HOST_PORT="${HOST_PORT:-8888}"

./up.sh >/dev/null

printf 'waiting for crAPI on :%s ' "$HOST_PORT"
for i in $(seq 1 90); do
  body=$(curl -s --max-time 3 "http://localhost:$HOST_PORT/" || true)
  if printf '%s' "$body" | grep -q "crAPI"; then
    printf '\nready after %ss\n' "$((i * 2))"
    exit 0
  fi
  printf '.'
  sleep 2
done
printf '\nERROR: crAPI did not come up on :%s\n' "$HOST_PORT" >&2
exit 1
