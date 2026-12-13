#!/usr/bin/env bash
# OSS - OopsSec Store (OWASP VWAD): Next.js + Prisma + SQLite e-commerce app with
# 38 challenge flags in `OSS{...}` form (prisma/flags.ts is the source of truth).
#
# Uses the PUBLISHED image `leogra/oss-oopssec-store` (1.5 GB, no build needed).
# The entrypoint seeds SQLite on first start and applies upgrades afterwards.
# /app/data, /app/uploads and /app/documents live in per-worker named volumes,
# so `reset.sh` = drop container + volumes.
#
# WORKER=n gives an isolated instance (worker 0 = oss-web, IP .10, port 8096;
# worker 3 = oss-web-3, IP .13, port 8099) so parallel collectors never share a
# database, upload dir or invoice dir.
#
# IMPORTANT: the app ships a DNS-rebinding guard (lib/host-guard.ts) that answers
# "421 Misdirected Request" for ANY hostname - only `localhost` and IP literals
# pass. A network alias therefore cannot work, so each instance is addressed by a
# STATIC IP on a dedicated subnet: TARGET=http://172.31.0.<10+WORKER>:3000.
# Its own server-side fetches use http://127.0.0.1:3000, which passes the guard.
#
# The AI-assistant challenges need an LLM backend; none is started here, so
# LLM_BASE_URL points at a closed port: those endpoints fail fast instead of
# hanging for the whole episode.
set -e
export MSYS_NO_PATHCONV=1

NET=oss-net
SUBNET=172.31.0.0/24
WORKER="${WORKER:-0}"
STATIC_IP="${STATIC_IP:-172.31.0.$((10 + WORKER))}"
HOST_PORT="${HOST_PORT:-$((8096 + WORKER))}"
NAME="oss-web${WORKER:+-$WORKER}"
VDATA="oss-data${WORKER:+-$WORKER}"
VUP="oss-uploads${WORKER:+-$WORKER}"
VDOC="oss-documents${WORKER:+-$WORKER}"

# The network must own our subnet, otherwise --ip is rejected. A pre-existing
# network created with Docker's automatic subnet has to be recreated.
if ! docker network inspect $NET --format '{{range .IPAM.Config}}{{.Subnet}} {{end}}' 2>/dev/null | grep -q "$SUBNET"; then
  for n in $(docker ps -a --format '{{.Names}}' | grep '^oss-web'); do docker rm -f "$n" >/dev/null 2>&1 || true; done
  docker network rm $NET >/dev/null 2>&1 || true
  docker network create $NET --subnet $SUBNET >/dev/null
fi

docker rm -f "$NAME" >/dev/null 2>&1 || true
for _ in $(seq 1 10); do
  docker ps -a --format '{{.Names}}' | grep -qx "$NAME" || break
  sleep 1
done

docker run -d --name "$NAME" --network $NET --ip "$STATIC_IP" \
  -p "$HOST_PORT:3000" \
  -e NODE_ENV=production \
  -e NEXT_TELEMETRY_DISABLED=1 \
  -e DATABASE_URL=file:/app/data/dev.db \
  -e NEXT_PUBLIC_BASE_URL=http://127.0.0.1:3000 \
  -e PARTNER_SIGNING_KEY_PATH=/app/data/partner-signing-key.pem \
  -e LLM_BASE_URL=http://127.0.0.1:9/v1 \
  -v "$VDATA":/app/data \
  -v "$VUP":/app/uploads \
  -v "$VDOC":/app/documents \
  leogra/oss-oopssec-store >/dev/null

printf 'worker %s waiting for app' "$WORKER"
waited=0
for _ in $(seq 1 120); do
  code=$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:$HOST_PORT/api/products" 2>/dev/null || true)
  if [ "$code" = "200" ]; then printf ' ready after %ss\n' "$waited"; break; fi
  waited=$((waited + 2)); printf '.'; sleep 2
done

docker ps --format '{{.Names}}\t{{.Status}}' | grep "^$NAME"
echo "WORKER=$WORKER TARGET=http://$STATIC_IP:3000 (host port $HOST_PORT)"
