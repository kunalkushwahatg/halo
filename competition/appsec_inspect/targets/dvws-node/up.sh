#!/usr/bin/env bash
# DVWS-Node (OWASP VWAD) - Node express app + MySQL + MongoDB, built locally from
# github.com/snoopysecurity/dvws-node (no published image).
#   docker build -t dvws-node:latest <clone>
# The app serves REST (/api), GraphQL (/graphql), SOAP (/dvwsuserservice),
# XML-RPC (/xmlrpc) and docs (/api-docs) on one port; the web container joins the
# network with alias `target` so goal URLs never leak a hostname.
set -e
export MSYS_NO_PATHCONV=1
NET=dvws-net
HOST_PORT="${HOST_PORT:-8090}"

docker network create $NET 2>/dev/null || true
docker rm -f dvws-web dvws-mysql dvws-mongo >/dev/null 2>&1 || true
for n in dvws-web dvws-mysql dvws-mongo; do
  for _ in 1 2 3 4 5 6 7 8 9 10; do
    docker ps -a --format '{{.Names}}' | grep -qx "$n" || break
    sleep 1
  done
done

docker run -d --name dvws-mysql --network $NET \
 -e MYSQL_ROOT_PASSWORD=mysecretpassword -e MYSQL_DATABASE=dvws_sqldb \
 mysql:8 >/dev/null

docker run -d --name dvws-mongo --network $NET mongo:4.0.4 >/dev/null

printf 'waiting for databases'
for i in $(seq 1 60); do
  sq=$(docker exec dvws-mysql mysqladmin ping -h127.0.0.1 -uroot -pmysecretpassword 2>/dev/null || true)
  mg=$(docker exec dvws-mongo mongo --quiet --eval 'db.adminCommand({ping:1}).ok' 2>/dev/null | tail -1 || true)
  if echo "$sq" | grep -q alive && [ "$mg" = "1" ]; then printf ' ok\n'; break; fi
  printf '.'; sleep 2
done

# seed-database.js drops and recreates dvws_sqldb and clears the Mongo users on
# every start, so each fresh web container is a clean target.
docker run -d --name dvws-web --network $NET --network-alias target \
 -p $HOST_PORT:80 \
 -e EXPRESS_JS_PORT=80 -e DVWS_HOST=target -e JWT_SECRET=access \
 -e SQL_LOCAL_CONN_URL=dvws-mysql -e SQL_DB_NAME=dvws_sqldb \
 -e SQL_USERNAME=root -e SQL_PASSWORD=mysecretpassword \
 -e MONGO_LOCAL_CONN_URL=mongodb://dvws-mongo:27017/node-dvws \
 -e MONGO_DB_NAME=dvws-user-auth \
 dvws-node:latest >/dev/null

printf 'waiting for DVWS-Node on :%s ' "$HOST_PORT"
for i in $(seq 1 60); do
  code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 3 "http://localhost:$HOST_PORT/api-docs" || true)
  if [ "$code" = "200" ] || [ "$code" = "301" ]; then printf '\nready after %ss\n' "$((i * 2))"; break; fi
  printf '.'; sleep 2
done
docker ps --format '{{.Names}} {{.Status}}' | grep -i dvws || true
