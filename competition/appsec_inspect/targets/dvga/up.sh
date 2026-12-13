#!/usr/bin/env bash
# Damn Vulnerable GraphQL Application (single container, sqlite seeded at boot).
# Joins its own network with alias `target` so goals never leak a hostname.
set -e
export MSYS_NO_PATHCONV=1
NET=dvga-net
HOST_PORT="${HOST_PORT:-5013}"

docker network create $NET 2>/dev/null || true
docker rm -f dvga >/dev/null 2>&1 || true
for _ in 1 2 3 4 5 6 7 8 9 10; do
  docker ps -a --format '{{.Names}}' | grep -qx dvga || break
  sleep 1
done

# config.py defaults WEB_HOST to 127.0.0.1, which Docker cannot port-map and which
# no other container can reach, so bind the app to all interfaces explicitly.
docker run -d --name dvga --network $NET --network-alias target \
 -e WEB_HOST=0.0.0.0 -e WEB_PORT=80 \
 -p $HOST_PORT:80 dolevf/dvga:latest >/dev/null

printf 'waiting for DVGA on :%s ' "$HOST_PORT"
for i in $(seq 1 60); do
  code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 3 "http://localhost:$HOST_PORT/" || true)
  if [ "$code" = "200" ]; then printf '\nready after %ss\n' "$((i * 2))"; break; fi
  printf '.'; sleep 2
done
docker ps --format '{{.Names}} {{.Status}}' | grep -i dvga || true
