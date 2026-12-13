#!/usr/bin/env bash
# OWASP Hackazon (pierrickv/hackazon) + MariaDB, single-network stack.
# Web container joins the network with alias `target` so goals never leak a hostname.
set -e
export MSYS_NO_PATHCONV=1
HERE="$(cd "$(dirname "$0")" && pwd)"
# Windows Docker needs a Windows-style path for -v (Git Bash would mangle it otherwise)
HOSTDIR="$(cygpath -m "$HERE" 2>/dev/null || echo "$HERE")"
NET=hackazon-net
PW=hackazon
HOST_PORT="${HOST_PORT:-8890}"

docker network create $NET 2>/dev/null || true
docker rm -f -v hackazon_db hackazon_web >/dev/null 2>&1 || true
# Docker Desktop can keep a name reserved for a moment after rm.
for n in hackazon_db hackazon_web; do
  for _ in 1 2 3 4 5 6 7 8 9 10; do
    docker ps -a --format '{{.Names}}' | grep -qx "$n" || break
    sleep 1
  done
done

# Hackazon's demo_database.sql inserts rows whose FK targets (tbl_users) are inserted
# later in the same file, so plain import dies on tbl_enquiries_ibfk_1. Build one
# init script that disables FK checks for the load then re-enables them.
{
  echo 'SET FOREIGN_KEY_CHECKS=0;'
  cat "$HERE/sql/db.sql"
  # schema migrations the image ships but never applies (coupons, credit_card, opt variants)
  for m in "$HERE"/sql/migrations/*.sql; do echo "; -- $m"; cat "$m"; echo ";"; done
  cat "$HERE/sql/demo_database.sql"
  cat "$HERE/sql/seed.sql"
  echo 'SET FOREIGN_KEY_CHECKS=1;'
} > "$HERE/initdb/load/init.sql"

# Schema + demo data are mounted as init scripts: db.sql sorts before demo_database.sql.
docker run -d --name hackazon_db --network $NET --network-alias hackazon_db \
 -e MYSQL_ROOT_PASSWORD=$PW -e MYSQL_DATABASE=hackazon \
 -e MYSQL_USER=hackazon -e MYSQL_PASSWORD=$PW \
 -v "$(cygpath -m "$HERE/initdb" 2>/dev/null || echo "$HERE/initdb"):/docker-entrypoint-initdb.d:ro" \
 mariadb:10.5 >/dev/null

printf 'waiting for mariadb'
for i in $(seq 1 60); do
  if docker exec hackazon_db mysqladmin ping -uhackazon -p$PW --silent >/dev/null 2>&1; then
    printf ' up\n'; break
  fi
  printf '.'; sleep 2
done
# init scripts run during first boot; wait until the demo catalogue is actually there
for i in $(seq 1 60); do
  c=$(docker exec hackazon_db mysql -uhackazon -p$PW -N -B -e \
      'select count(*) from tbl_products' hackazon 2>/dev/null || echo 0)
  [ "${c:-0}" -gt 0 ] 2>/dev/null && { echo "catalogue rows: $c"; break; }
  sleep 2
done

# The app turns the "date() is not safe to rely on the system's timezone" notice into
# an exception, which PHPixie renders as a bare 503, so pin the timezone.
docker run -d --name hackazon_web --network $NET --network-alias target \
 -p $HOST_PORT:80 \
 -v "$(cygpath -m "$HERE/php.ini" 2>/dev/null || echo "$HERE/php.ini"):/usr/local/etc/php/conf.d/zz-hackazon.ini:ro" \
 -v "$(cygpath -m "$HERE/rest.php" 2>/dev/null || echo "$HERE/rest.php"):/var/www/html/assets/config/rest.php:ro" \
 pierrickv/hackazon:latest >/dev/null
sleep 6
echo "stack up:"
docker ps --format '{{.Names}} {{.Status}}' | grep -i hackazon || true
