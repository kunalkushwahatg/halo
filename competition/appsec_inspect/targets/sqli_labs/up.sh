#!/usr/bin/env bash
# SQLi-Labs (Audi-1/sqli-labs) - deliberately vulnerable SQLi teaching app (65 lessons).
#   image: acgpiano/sqli-labs:latest  (published, single container: Apache 2.4.7 + PHP 5.5.9 + MySQL 5.5)
# One container joins the per-app network with alias `target`, so goal URLs are
# http://target:80/Less-N/... and never leak a hostname.
#
# Seeding is deterministic: the image ships the full schema+data dump at
#   /var/www/html/sql-lab.sql   (DROP DATABASE IF EXISTS security; CREATE ...; 8 users)
# which is imported by `docker exec ... mysql < dump`. The container is recreated
# with fresh anonymous volumes on every run, so MySQL re-initialises its datadir
# and the import runs against a pristine server: 8 seeded users, empty
# uagents/referers/emails. reset.sh == up.sh (recreate = fresh DB).
#
# NOTE: the web setup page /sql-connections/setup-db.php is deliberately NOT used
# (it is operator-only, and the harness blocks it for agents). Importing the dump
# directly keeps seeding deterministic and free of per-run random table names.
set -e
export MSYS_NO_PATHCONV=1

KEY=sqli_labs
NET=sqli-net
NAME=sqli-web
APP_PORT=80
HOST_PORT="${HOST_PORT:-8103}"
IMAGE=acgpiano/sqli-labs:latest
DUMP=/var/www/html/sql-lab.sql

docker network create "$NET" 2>/dev/null || true

# Recreate only our own container; -v also drops its anonymous mysql datadir.
docker rm -fv "$NAME" >/dev/null 2>&1 || true
for _ in 1 2 3 4 5 6 7 8 9 10; do
  docker ps -a --format '{{.Names}}' | grep -qx "$NAME" || break
  sleep 1
done

docker run -d --name "$NAME" --network "$NET" --network-alias target \
  -p "${HOST_PORT}:${APP_PORT}" "$IMAGE" >/dev/null

# MySQL 5.5 inits its datadir on first boot (mysql_install_db) before supervisord
# accepts connections; wait for the socket, not for the port.
printf 'waiting for mysqld'
for i in $(seq 1 60); do
  if docker exec "$NAME" mysqladmin ping -uroot >/dev/null 2>&1; then printf ' ok\n'; break; fi
  printf '.'; sleep 2
done
if ! docker exec "$NAME" mysqladmin ping -uroot >/dev/null 2>&1; then
  echo "mysqld never became ready"; docker logs --tail 30 "$NAME"; exit 1
fi

# Deterministic seed (idempotent: the dump starts with DROP DATABASE IF EXISTS security).
docker exec -i "$NAME" sh -c "mysql -uroot < $DUMP"

rows=$(docker exec "$NAME" mysql -uroot -N -B -e 'select count(*) from security.users')
if [ "$rows" != "8" ]; then
  echo "seed check failed: security.users has '$rows' rows, expected 8"; exit 1
fi
printf 'seeded security.users: %s rows\n' "$rows"

printf 'waiting for Apache on :%s ' "$HOST_PORT"
for i in $(seq 1 30); do
  code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 3 "http://localhost:$HOST_PORT/Less-1/?id=1" || true)
  if [ "$code" = "200" ]; then printf '\nready after %ss\n' "$((i * 2))"; break; fi
  printf '.'; sleep 2
done
docker ps --format '{{.Names}} {{.Status}}' | grep -i sqli || true
