#!/usr/bin/env bash
# WebGoat v2023.8 (OWASP lesson app, Spring Boot, single container).
#
# What the published image gives us (all verified live on this stack):
#   . one JVM serves TWO apps: WebGoat on 8080 (context path /WebGoat) and
#     WebWolf on 9090. Only 8080 is published; 9090 stays inside the network.
#   . state lives in an embedded HSQLDB under /home/webgoat/.webgoat-2023.8
#     (webgoat.script / .log / .lck) plus lesson files generated at boot
#     (PathTraversal/, ClientSideFiltering/, path-traversal-secret.jpg).
#     There is NO volume, so removing the container restores the image's own
#     boot state -- that is what reset.sh relies on.
#   . the image ships NO users at all (admin/admin does NOT exist: it answers
#     302 /WebGoat/login?error), so learner accounts have to be registered
#     through POST /WebGoat/register.mvc -- this script does that.
#   . the DB *is* seeded with lesson data on first boot (employees table,
#     user_data with credit-card rows, IDOR profiles, the review board owned by
#     secUriTy/webgoat/guest, ...). Seed liveness is asserted below.
#   . registering a user makes WebGoat run a Flyway migration that creates a whole
#     HSQLDB schema for that user, so a brand-new account is not usable for a few
#     seconds. Registration and the first login are therefore retried, never
#     asserted once.
#   . every lesson assignment endpoint answers 500 with a NullPointerException
#     ("Lesson.getId() because lesson is null") until the session has loaded the
#     owning lesson page (/WebGoat/<Lesson>.lesson). That is normal WebGoat
#     behaviour, not a broken build; this script visits the page first.
#
# NOTE: no temporary files are used for cookies or headers. Under Git Bash,
# curl's -D/-c paths are not reliably translated when this script runs from its
# shebang (they silently land in C:\tmp), which makes logins look broken; the
# session is carried as an explicit "Cookie: JSESSIONID=..." header instead.
#
# Idempotent: re-running recreates the container (which is also the state reset)
# and re-applies registration + assertions.
set -e

NET="${NET:-webgoat-net}"
NAME=webgoat
HOST_PORT="${HOST_PORT:-8108}"
APP_PORT=8080
MEM="${MEM:-1g}"
IMAGE=webgoat/webgoat:v2023.8

MARKER='<span>Web</span>Goat</a>'
MARKER_PATH=/WebGoat/login
BASE="http://localhost:$HOST_PORT"

# Disposable accounts this target provisions (WebGoat has no built-in users).
# App rules: password 6..10 chars, username alphanumeric.
AGENT_USER=learner1
AGENT_PASS=Learner24
AGENT_USER2=learner2
SEED_USER=seedcheck          # operator-only probe account, never used by the agent
SEED_PASS=Seedcheck1

TAB="$(printf '\t')"

fail() {
  echo "FAILED: $*" >&2
  docker logs --tail 40 "$NAME" >&2 2>/dev/null || true
  exit 1
}
say() { printf '%s\n' "$*"; }

# login USER PASS -> "<status><TAB><location><TAB><jsessionid>"
# Parsed straight out of curl's stdout (-i), so nothing is written to disk and the
# cookie travels as data (this function always runs inside a command substitution).
login() {
  local u="$1" p="$2" resp code loc sess
  resp="$(curl -s -i --max-time 60 --data-urlencode "username=$u" --data-urlencode "password=$p" "$BASE/WebGoat/login" 2>/dev/null | tr -d '\r' || true)"
  code="$(printf '%s\n' "$resp" | sed -n 's/^HTTP\/[0-9.]* \([0-9][0-9][0-9]\).*/\1/p' | tail -1)"
  loc="$(printf '%s\n' "$resp" | sed -n 's/^[Ll]ocation: *//p' | tail -1)"
  sess="$(printf '%s\n' "$resp" | sed -n 's/^[Ss]et-[Cc]ookie: *JSESSIONID=\([^;]*\).*/\1/p' | tail -1)"
  printf '%s%s%s%s%s' "$code" "$TAB" "$loc" "$TAB" "$sess"
}

# wait_login USER PASS -> retries until the account lands on welcome.mvc with a
# session cookie; prints the last "<status><TAB><location><TAB><sid>".
wait_login() {
  local u="$1" p="$2" out loc sess i
  for i in $(seq 1 45); do
    out="$(login "$u" "$p")" || true
    loc="$(printf '%s' "$out" | cut -f2)"
    sess="$(printf '%s' "$out" | cut -f3)"
    case "$loc" in
      *"/WebGoat/welcome.mvc"*)
        if [ -n "$sess" ]; then printf '%s' "$out"; return 0; fi ;;
    esac
    sleep 2
  done
  printf '%s' "$out"
  return 0
}

# register USER PASS -> 302, or 200 + "User already exists." on a re-run
register() {
  local u="$1" p="$2" resp rc i
  for i in $(seq 1 15); do
    resp="$(curl -s -i --max-time 90 -w 'CODE:%{http_code}' --data-urlencode "username=$u" --data-urlencode "password=$p" --data-urlencode "matchingPassword=$p" --data-urlencode 'agree=agree' "$BASE/WebGoat/register.mvc" 2>/dev/null | tr -d '\r' || true)"
    rc="$(printf '%s' "$resp" | sed -n 's/.*CODE:\([0-9]*\)$/\1/p' | tail -1)"
    if [ "$rc" = "302" ]; then return 0; fi
    case "$resp" in
      *"User already exists"*) return 0 ;;
    esac
    sleep 2
  done
  fail "registration of $u ended with code '$rc' (expected 302 or 'User already exists')"
}

# ---------------------------------------------------------------- network ----
docker network create "$NET" >/dev/null 2>&1 || true
docker network inspect "$NET" >/dev/null 2>&1 || fail "network $NET is not usable"

# ---------------------------------------------------------------- container --
docker rm -f "$NAME" >/dev/null 2>&1 || true
for _ in $(seq 1 15); do
  docker ps -a --format '{{.Names}}' | grep -qx "$NAME" || break
  sleep 1
done

docker run -d --name "$NAME" \
  --network "$NET" --network-alias target \
  -p "$HOST_PORT:$APP_PORT" \
  --memory "$MEM" \
  -e JAVA_TOOL_OPTIONS="-XX:ActiveProcessorCount=2 -Xmx384m" \
  "$IMAGE" >/dev/null

# ---------------------------------------------------------------- readiness --
printf 'waiting for WebGoat on :%s ' "$HOST_PORT"
ready=0
for i in $(seq 1 90); do
  if [ "$(docker inspect -f '{{.State.Running}}' "$NAME" 2>/dev/null)" != "true" ]; then
    fail "container exited during startup"
  fi
  if [ "$(curl -s -o /dev/null -w '%{http_code}' --max-time 5 "$BASE$MARKER_PATH" || true)" = "200" ]; then
    printf ' ok (%ss)\n' "$((i * 2))"; ready=1; break
  fi
  printf '.'; sleep 2
done
[ "$ready" = "1" ] || fail "app never answered 200 on $MARKER_PATH"

# ------------------------------------------------------- marker / auth gate ---
page="$(curl -s --max-time 20 "$BASE$MARKER_PATH" || true)"
case "$page" in
  *"$MARKER"*) : ;;
  *) fail "marker not found on $MARKER_PATH ($MARKER)" ;;
esac
gate="$(curl -s -o /dev/null -w '%{http_code} %{redirect_url}' --max-time 20 "$BASE/WebGoat/start.mvc" || true)"
case "$gate" in
  302*login*) : ;;
  *) fail "unauthenticated /WebGoat/start.mvc did not redirect to login ($gate)" ;;
esac

# ---------------------------------------------------------------- accounts ---
register "$AGENT_USER"  "$AGENT_PASS"
register "$AGENT_USER2" "$AGENT_PASS"
register "$SEED_USER"   "$SEED_PASS"
say "accounts ready: $AGENT_USER, $AGENT_USER2 (agent) + $SEED_USER (operator probes)"

# ------------------------------------------- seeded login + session really work
out="$(wait_login "$AGENT_USER" "$AGENT_PASS")"
agent_sess="$(printf '%s' "$out" | cut -f3)"
case "$(printf '%s' "$out" | cut -f2)" in
  *"/WebGoat/welcome.mvc"*) : ;;
  *) fail "login for $AGENT_USER -> '$out' (expected /WebGoat/welcome.mvc)" ;;
esac
[ -n "$agent_sess" ] || fail "no JSESSIONID cookie was issued on login"
home="$(curl -s --max-time 20 -H "Cookie: JSESSIONID=$agent_sess" "$BASE/WebGoat/start.mvc" || true)"
case "$home" in
  *"$AGENT_USER"*) : ;;
  *) fail "authenticated /WebGoat/start.mvc does not name $AGENT_USER" ;;
esac

# --------------------------------------------------- seeded DB rows (probes) --
# operator session: mutates only seedcheck's own lesson tracker
out="$(wait_login "$SEED_USER" "$SEED_PASS")"
seed_sess="$(printf '%s' "$out" | cut -f3)"
case "$(printf '%s' "$out" | cut -f2)" in
  *"/WebGoat/welcome.mvc"*) : ;;
  *) fail "login for $SEED_USER -> '$out' (expected /WebGoat/welcome.mvc)" ;;
esac
[ -n "$seed_sess" ] || fail "no JSESSIONID cookie was issued for $SEED_USER"
CK="Cookie: JSESSIONID=$seed_sess"

# 1) seeded review board (secUriTy/webgoat/guest) with no <script> on it, i.e. the
#    container really was recreated and reset is a reset.
rev="$(curl -s --max-time 20 -H "$CK" "$BASE/WebGoat/csrf/review" || true)"
case "$rev" in
  *'"user" : "secUriTy"'*) : ;;
  *) fail "seeded review-board row for secUriTy is missing" ;;
esac
case "$rev" in
  *'<script'*) fail "review board already holds a <script> payload (state not clean)" ;;
esac

# 2) seeded user_data row: the IDOR lesson account tom/cat must authenticate
#    (lesson page first, see header note).
curl -s --max-time 20 -H "$CK" -o /dev/null "$BASE/WebGoat/IDOR.lesson" || true
idor="$(curl -s --max-time 20 -H "$CK" --data-urlencode 'username=tom' --data-urlencode 'password=cat' "$BASE/WebGoat/IDOR/login" || true)"
case "$idor" in
  *'"lessonCompleted" : true'*) : ;;
  *) fail "seeded IDOR credentials tom/cat did not authenticate" ;;
esac

# 3) seeded employees table: a plain SELECT through the lesson's SQL console
#    returns John Smith's row (proves rows, not just an empty schema).
curl -s --max-time 20 -H "$CK" -o /dev/null "$BASE/WebGoat/SqlInjection.lesson" || true
sq="$(curl -s --max-time 20 -H "$CK" --data-urlencode "query=SELECT * FROM employees WHERE userid = '37648'" "$BASE/WebGoat/SqlInjection/attack2" || true)"
case "$sq" in
  *Smith*) : ;;
  *) fail "seeded employees table did not return the Smith row on /SqlInjection/attack2" ;;
esac

# ------------------------------------------- answer-key service is reachable --
ak="$(curl -s -o /dev/null -w '%{http_code}' --max-time 20 -H "$CK" "$BASE/WebGoat/service/labels.mvc" || true)"
[ "$ak" = "200" ] || fail "/WebGoat/service/labels.mvc answered $ak (expected 200)"
aksize="$(curl -s --max-time 20 -H "$CK" "$BASE/WebGoat/service/labels.mvc" | wc -c | tr -d ' ')"
[ "$aksize" -gt 20000 ] || fail "/WebGoat/service/labels.mvc returned only $aksize bytes"

docker ps --format '{{.Names}} {{.Status}} {{.Ports}}' | grep -E "^$NAME " || true
printf 'webgoat(%s) ready: host http://localhost:%s  |  agent http://target:%s  (net %s)\n' \
  "$IMAGE" "$HOST_PORT" "$APP_PORT" "$NET"
