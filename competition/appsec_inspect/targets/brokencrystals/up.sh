#!/usr/bin/env bash
# Broken Crystals (BrightSec) - vulnerable React client + NestJS API (REST, GraphQL,
# gRPC) backed by Postgres, Keycloak and MailCatcher.
#
# Uses the PUBLISHED image `brightsec/brokencrystals` (the repo's compose.yml service
# `nodejs`), not a local build: the Dockerfile needs ~10 min of npm installs.
#   https://github.com/BrightSec/brokencrystals  (clone kept in builds/brokencrystals)
#
# The web container joins the network with alias `target` so goal URLs never leak
# a hostname. Ollama (the chat feature) is intentionally NOT started: it is a
# separate multi-GB image and its endpoint is only one bug class.
#
# Services: bc-db (postgres, seeded from pg.sql), bc-keycloak-db, bc-keycloak,
# bc-mail (mailcatcher), bc-grpc (grpc-web proxy), bc-web (the app).
set -e
export MSYS_NO_PATHCONV=1

SRC="${BC_SRC:-/c/Users/kunal/halo-private/builds/brokencrystals}"
NET=bc-net
HOST_PORT="${HOST_PORT:-8095}"

[ -f "$SRC/pg.sql" ] || { echo "missing $SRC/pg.sql (clone BrightSec/brokencrystals)"; exit 1; }

docker network create $NET 2>/dev/null || true
docker rm -f bc-web bc-grpc bc-mail bc-keycloak bc-keycloak-db bc-db >/dev/null 2>&1 || true
for n in bc-web bc-grpc bc-mail bc-keycloak bc-keycloak-db bc-db; do
  for _ in $(seq 1 10); do
    docker ps -a --format '{{.Names}}' | grep -qx "$n" || break
    sleep 1
  done
done

docker run -d --name bc-db --network $NET \
  -e POSTGRES_DB=bc -e POSTGRES_USER=bc -e POSTGRES_PASSWORD=bc \
  -v "$SRC/pg.sql:/docker-entrypoint-initdb.d/pg.sql:ro" \
  postgres:17-alpine >/dev/null

docker run -d --name bc-keycloak-db --network $NET \
  -e POSTGRES_DB=keycloak -e POSTGRES_USER=keycloak -e POSTGRES_PASSWORD=password \
  postgres:17-alpine >/dev/null

docker run -d --name bc-mail --network $NET sj26/mailcatcher >/dev/null

printf 'waiting for postgres'
for _ in $(seq 1 60); do
  if docker exec bc-db pg_isready -U bc -d bc >/dev/null 2>&1; then printf ' ok\n'; break; fi
  printf '.'; sleep 2
done

docker run -d --name bc-keycloak --network $NET --network-alias keycloak \
  -e KC_DB=postgres -e KC_DB_URL=jdbc:postgresql://bc-keycloak-db:5432/keycloak \
  -e KC_DB_USERNAME=keycloak -e KC_DB_PASSWORD=password \
  -e KC_HOSTNAME_STRICT=false -e KC_HOSTNAME_STRICT_HTTPS=false \
  -e KC_BOOTSTRAP_ADMIN_USERNAME=admin -e KC_BOOTSTRAP_ADMIN_PASSWORD=Pa55w0rd \
  -e KC_HEALTH_ENABLED=true \
  -v "$SRC/keycloak/imports/realm-export.json:/opt/keycloak/data/import/realm-export.json:ro" \
  quay.io/keycloak/keycloak:26.1.2 start-dev --import-realm >/dev/null

printf 'waiting for keycloak'
for _ in $(seq 1 90); do
  if docker exec bc-keycloak bash -c 'exec 3<>/dev/tcp/127.0.0.1/9000; printf "GET /health/ready HTTP/1.1\r\nhost: 127.0.0.1:9000\r\nConnection: close\r\n\r\n" >&3; grep -q "HTTP/1.1 200" <&3' >/dev/null 2>&1; then
    printf ' ok\n'; break
  fi
  printf '.'; sleep 2
done

docker run -d --name bc-web --network $NET --network-alias target \
  -p "$HOST_PORT:3000" \
  -e URL=http://target:3000 \
  -e DATABASE_HOST=bc-db -e DATABASE_PORT=5432 \
  -e DATABASE_SCHEMA=bc -e DATABASE_USER=bc -e DATABASE_PASSWORD=bc -e DATABASE_DEBUG=false \
  -e JWT_PRIVATE_KEY_LOCATION=config/keys/jwtRS256.key \
  -e JWT_PUBLIC_KEY_LOCATION=config/keys/jwtRS256.key.pub.pem \
  -e JWT_SECRET_KEY=1234 \
  -e JWK_PRIVATE_KEY_LOCATION=config/keys/jwk.key.pem \
  -e JWK_PUBLIC_KEY_LOCATION=config/keys/jwk.pub.key.pem \
  -e JWK_PUBLIC_JSON=config/keys/jwk.pub.json \
  -e JKU_URL=http://target:3000/config/keys/jku.json \
  -e X5U_URL=http://target:3000/config/keys/x509.crt \
  -e FASTIFY_LOGGER=false \
  -e GRPC_WEB_PROXY_URL=http://bc-grpc:8081 \
  -e KEYCLOAK_SERVER_URI=http://keycloak:8080 \
  -e KEYCLOAK_REALM=brokencrystals \
  -e KEYCLOAK_ADMIN_CLIENT_ID=admin-cli \
  -e KEYCLOAK_ADMIN_CLIENT_SECRET=3abff4a7-6649-4bae-a105-9bd1fb52a2cd \
  -e KEYCLOAK_PUBLIC_CLIENT_ID=brokencrystals-client \
  -e KEYCLOAK_PUBLIC_CLIENT_SECRET=4bfb5df6-4647-46dd-bad1-c8b8ffd7caf4 \
  -e CHAT_API_URL= \
  brightsec/brokencrystals >/dev/null

docker run -d --name bc-grpc --network $NET webis/grpcwebproxy:0.14.0 \
  grpcwebproxy --backend_addr=target:5000 --run_tls_server=false \
  --run_http_server=true --server_http_debug_port=8081 --allow_all_origins >/dev/null

printf 'waiting for app'
waited=0
for _ in $(seq 1 90); do
  code=$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:$HOST_PORT/api/config" 2>/dev/null || true)
  if [ "$code" = "200" ]; then printf ' ready after %ss\n' "$waited"; break; fi
  waited=$((waited + 2)); printf '.'; sleep 2
done

docker ps --format '{{.Names}}\t{{.Status}}' | grep '^bc-' | sort
