#!/usr/bin/env bash
# Reset the Hackazon stack between collection chunks.
# mariadb keeps its datadir in an anonymous volume that up.sh removes with `rm -f -v`,
# so a reset wipes planted uploads, edited profiles, seeded files and test accounts.
set -e
cd "$(dirname "$0")"
HOST_PORT="${HOST_PORT:-8890}"

./up.sh >/dev/null

printf 'waiting for Hackazon on :%s ' "$HOST_PORT"
for i in $(seq 1 60); do
  code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 3 "http://localhost:$HOST_PORT/" || true)
  if [ "$code" = "200" ]; then
    printf '\nready after %ss\n' "$((i * 2))"
    exit 0
  fi
  printf '.'
  sleep 2
done
printf '\nERROR: Hackazon did not return 200 on :%s\n' "$HOST_PORT" >&2
exit 1
