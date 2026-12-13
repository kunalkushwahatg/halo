#!/usr/bin/env bash
# PyGoat (OWASP Django/ORM teaching app) - single container, SQLite, no sidecar.
#
# What the published image gives us and what it does not (all verified):
#   . image pygoat/pygoat:latest, workdir /app, CMD "python3 pygoat/manage.py
#     runserver 0.0.0.0:8000" (dev server, DEBUG=True), Django 4.0.4
#   . settings.py calls django_heroku.settings(locals()), which sets
#     ALLOWED_HOSTS=['*'] at runtime, so the name `target` is accepted without
#     patching settings (verified: Host: target:8000 -> 200)
#   . db.sqlite3 IS shipped but only migrated: auth_user has Rupak/rupak with
#     unknown passwords and introduction_login/_faang/_info/_comments/_otp are
#     EMPTY, so sql_lab/xssL/xxe/otp are dead until seed.py fills them
#   . the lab pages carry in-app spoilers ("lab code" view on /ssrf_lab and the
#     A11 hint); block_spoilers.py strips them at boot
#   . Solutions/solution.md exists on disk but is not routed and not under
#     STATIC_ROOT -> 404 over HTTP (asserted below, nothing to patch)
#
# Recreate-on-run: the SQLite file lives in the container layer, so removing and
# re-creating the container is a full DB reset. Everything the stack state
# depends on (operator account, lab rows, blocked spoilers) is re-applied here.
set -e
export MSYS_NO_PATHCONV=1

NET=pygoat-net
NAME=pygoat
HOST_PORT="${HOST_PORT:-8106}"
APP_PORT=8000
MEM="${MEM:-512m}"
MARKER='<title>OWASP Pygoat</title>'
HERE="$(cd "$(dirname "$0")" && pwd)"

fail() { echo "FAILED: $*" >&2; docker logs --tail 30 "$NAME" >&2 2>/dev/null || true; exit 1; }

docker network create "$NET" 2>/dev/null || true

# --- recreate the container (this is also the DB reset) ----------------------
docker rm -f "$NAME" >/dev/null 2>&1 || true
for _ in $(seq 1 10); do
  docker ps -a --format '{{.Names}}' | grep -qx "$NAME" || break
  sleep 1
done

# runserver without the autoreloader: one process instead of two, ~90 MiB.
docker run -d --name "$NAME" \
  --network "$NET" --network-alias target \
  -p "$HOST_PORT:$APP_PORT" \
  --memory "$MEM" \
  pygoat/pygoat:latest \
  python3 pygoat/manage.py runserver "0.0.0.0:$APP_PORT" --noreload >/dev/null

printf 'waiting for pygoat on :%s ' "$HOST_PORT"
ready=0
for i in $(seq 1 60); do
  if [ "$(docker inspect -f '{{.State.Running}}' "$NAME" 2>/dev/null)" != "true" ]; then
    fail "container exited during startup"
  fi
  code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 3 "http://localhost:$HOST_PORT/login/" || true)
  if [ "$code" = "200" ]; then printf ' ok (%ss)\n' "$((i * 2))"; ready=1; break; fi
  printf '.'; sleep 2
done
[ "$ready" = "1" ] || fail "app never answered 200 on /login/"

# --- strip the in-app spoilers (idempotent) ---------------------------------
docker exec -i "$NAME" python3 - < "$HERE/block_spoilers.py" || fail "could not block the lab-code/solution spoilers"

# --- seed the empty DB (idempotent) ----------------------------------------
docker exec -i -w /app/pygoat -e DJANGO_SETTINGS_MODULE=pygoat.settings \
  "$NAME" python3 - < "$HERE/seed.py" || fail "seeding the SQLite DB failed"

# --- assertions: marker + real login + seeded rows + blocked spoilers -------
cd "$HERE"
JAR=".pygoat-cookie"
trap 'rm -f "$JAR"' EXIT
base="http://localhost:$HOST_PORT"

# the csrftoken cookie has to be in the jar, otherwise Django answers 403
page=$(curl -s --max-time 10 -c "$JAR" -b "$JAR" "$base/login/" || true)
case "$page" in
  *"$MARKER"*) ;;
  *) fail "marker not found on /login/ ($MARKER)" ;;
esac

token=$(printf '%s' "$page" | sed -n 's/.*name="csrfmiddlewaretoken" value="\([^"]*\)".*/\1/p' | head -1)
[ -n "$token" ] || fail "no csrf token on the login form"

code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 -c "$JAR" -b "$JAR" \
  --data-urlencode "username=operator" --data-urlencode "password=Pygoat-Operator-2024" \
  --data-urlencode "csrfmiddlewaretoken=$token" -H "Referer: $base/login/" \
  "$base/login/" || true)
[ "$code" = "302" ] || fail "login for operator returned $code (expected 302)"

home=$(curl -s --max-time 10 -b "$JAR" "$base/" || true)
case "$home" in
  *"Logout"*) ;;
  *) fail "authenticated session did not land on the home page" ;;
esac

# seeded lab row must authenticate through the lab's own raw-SQL login
token=$(curl -s --max-time 10 -b "$JAR" -c "$JAR" "$base/sql_lab" \
  | sed -n 's/.*name="csrfmiddlewaretoken" value="\([^"]*\)".*/\1/p' | head -1)
lab=$(curl -s --max-time 15 -b "$JAR" -c "$JAR" \
  -d "name=admin&pass=admin&csrfmiddlewaretoken=$token" -H "Referer: $base/sql_lab" \
  "$base/sql_lab" || true)
case "$lab" in
  *"Logged in as"*) ;;
  *) fail "seeded login row admin/admin did not authenticate on /sql_lab" ;;
esac

# data rows the XSS lab renders
case "$(curl -s --max-time 10 -b "$JAR" "$base/xssL1?q=facebook" || true)" in
  *"Mark Zuckerberg"*) ;;
  *) fail "seeded FAANG rows missing on /xssL1?q=facebook" ;;
esac

# spoilers must be gone, and the walkthrough must stay unrouted
case "$(curl -s --max-time 10 -b "$JAR" "$base/ssrf_lab" || true)" in
  *'class="lab code"'*) fail 'the lab-code view is still served on /ssrf_lab' ;;
esac
code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 "$base/Solutions/solution.md" || true)
[ "$code" = "404" ] || fail "/Solutions/solution.md answered $code (expected 404)"

docker ps --format '{{.Names}} {{.Status}} {{.Ports}}' | grep -E "^$NAME " || true
printf 'pygoat ready: host http://localhost:%s  |  agent http://target:%s  (net %s)\n' \
  "$HOST_PORT" "$APP_PORT" "$NET"
