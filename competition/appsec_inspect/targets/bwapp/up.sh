#!/usr/bin/env bash
# OWASP bWAPP (raesene/bwapp) - Apache + PHP 5.5 + MySQL 5.5 in ONE container.
# The published image ships the code in /app but NO database: the schema and the
# seed rows are created by install.php?install=yes. The entrypoint only
# initialises the MySQL data directory on first boot, so up.sh does the seeding
# itself and a recreate (rm container + rm volume) always yields the same
# login-ready app.
#
#   . /var/www/html -> /app                         document root
#   . admin/settings.php                            db root@localhost, db "bWAPP"
#   . install.php?install=yes                       creates bWAPP + users/blog/
#                                                   visitors/movies, seed users
#   . /create_mysql_admin_user.sh (entrypoint)      mysql_install_db on empty volume
#
# The web container joins the network with alias `target`, so goal URLs are
# http://target:80 and never leak a host name.
set -e
export MSYS_NO_PATHCONV=1

NET=bwapp-net
HOST_PORT="${HOST_PORT:-8102}"
NAME=bwapp
VOL=bwapp-mysql
HERE="$(cd "$(dirname "$0")" && pwd)"

docker network create $NET 2>/dev/null || true

# Recreate = fresh DB: drop the container AND its data volume.
docker rm -f $NAME >/dev/null 2>&1 || true
for _ in $(seq 1 10); do
  docker ps -a --format '{{.Names}}' | grep -qx "$NAME" || break
  sleep 1
done
docker volume rm -f $VOL >/dev/null 2>&1 || true

# MYSQL_PASS is fixed so the entrypoint never generates a random admin password.
# level_pin.php + the php.ini drop-in pin the bWAPP security level server-side.
docker run -d --name $NAME --network $NET --network-alias target \
  -p $HOST_PORT:80 \
  -e MYSQL_PASS=bwapppass \
  -v $VOL:/var/lib/mysql \
  -v "$HERE/level_pin.php:/app/level_pin.php:ro" \
  -v "$HERE/99-level-pin.ini:/etc/php5/apache2/conf.d/99-level-pin.ini:ro" \
  raesene/bwapp:latest >/dev/null

# First boot runs mysql_install_db, then supervisord brings up mysqld+apache2.
printf 'waiting for apache + mysql'
db=0; web=0
for i in $(seq 1 90); do
  code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 3 "http://localhost:$HOST_PORT/login.php" || true)
  [ "$code" = "200" ] && web=1
  if docker exec $NAME mysql -uroot -e 'select 1' >/dev/null 2>&1; then db=1; fi
  if [ "$web" = "1" ] && [ "$db" = "1" ]; then printf ' ok (%ss)\n' "$((i * 2))"; break; fi
  printf '.'; sleep 2
done
if [ "$web" != "1" ] || [ "$db" != "1" ]; then
  echo "FAILED: web=$web db=$db"; docker logs --tail 40 $NAME; exit 1
fi

# Seed the database through the app's own installer (it creates bWAPP and inserts
# the default users bee/bug and A.I.M., the movie stock, etc.).
if ! docker exec $NAME mysql -uroot -e 'select count(*) from bWAPP.users' >/dev/null 2>&1; then
  printf 'seeding bWAPP database'
  for i in $(seq 1 20); do
    curl -s -o /dev/null --max-time 30 "http://localhost:$HOST_PORT/install.php?install=yes" || true
    if docker exec $NAME mysql -uroot -e 'select count(*) from bWAPP.users' >/dev/null 2>&1; then printf ' ok\n'; break; fi
    printf '.'; sleep 2
  done
fi

# Records the agent can read instead of creating: two blog entries and two
# visitor rows. Whoever logs in visits the portal anyway, so this only fills the
# stored-content tables the modules read.
docker exec -i $NAME mysql -uroot bWAPP <<'SQL' >/dev/null
INSERT INTO blog (owner, entry, date) VALUES
 ('bee', 'Seeded entry: the bees are back in the hive.', '2024-01-04 10:00:00'),
 ('A.I.M.', 'Seeded entry: tickets for the midnight screening are on sale.', '2024-01-05 11:30:00');
INSERT INTO visitors (ip_address, user_agent, date) VALUES
 ('127.0.0.1', 'Mozilla/5.0 (seeded) bWAPP-collector', '2024-01-04 10:00:00'),
 ('10.0.0.7', 'Mozilla/5.0 (seeded) bWAPP-collector', '2024-01-05 11:30:00');
SQL

# Fail loudly if the seed did not land.
users=$(docker exec $NAME mysql -uroot -N -B -e 'select count(*) from bWAPP.users' 2>/dev/null || echo 0)
movies=$(docker exec $NAME mysql -uroot -N -B -e 'select count(*) from bWAPP.movies' 2>/dev/null || echo 0)
blog=$(docker exec $NAME mysql -uroot -N -B -e 'select count(*) from bWAPP.blog' 2>/dev/null || echo 0)
[ "$users" -ge 2 ] && [ "$movies" -ge 10 ] || { echo "FAILED: seed incomplete users=$users movies=$movies"; exit 1; }
echo "seeded: users=$users movies=$movies blog=$blog"

# Login smoke test (bee/bug) + readiness poll on the authenticated portal.
# The cookie jar stays relative to this directory: the curl on this host is a
# native mingw build, so an msys "/tmp/..." path would be rewritten to C:\tmp.
cd "$HERE"
JAR=".bwapp-login-cookie"
code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 -c "$JAR" -b "$JAR" \
  -d 'login=bee&password=bug&security_level=0&form=submit' "http://localhost:$HOST_PORT/login.php" || true)
if [ "$code" != "302" ]; then echo "FAILED: login returned $code"; rm -f "$JAR"; exit 1; fi
portal=$(curl -s --max-time 10 -b "$JAR" "http://localhost:$HOST_PORT/portal.php" || true)
rm -f "$JAR"
case "$portal" in
  *"Welcome Bee"*) echo "login ok: bee/bug -> portal.php (Welcome Bee)";;
  *) echo "FAILED: portal.php did not show an authenticated session"; exit 1;;
esac

printf 'waiting for marker on :%s ' "$HOST_PORT"
for i in $(seq 1 30); do
  if curl -s --max-time 5 "http://localhost:$HOST_PORT/login.php" | grep -q "an extremely buggy web app"; then
    printf 'ok\n'; break
  fi
  printf '.'; sleep 2
done

docker ps --format '{{.Names}} {{.Status}} {{.Ports}}' | grep -E "^$NAME " || true
echo "bWAPP ready: host http://localhost:$HOST_PORT  |  agent http://target:80"
