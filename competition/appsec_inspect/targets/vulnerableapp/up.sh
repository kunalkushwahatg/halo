#!/usr/bin/env bash
# OWASP SasanLabs VulnerableApp (Java 17 / Spring Boot 2.7, v2.2.x line) as a
# pentest collection target.
#
# The project publishes a Jib-built image (sasanlabs/owasp-vulnerableapp:latest,
# tags are 2.2.<build-number>; there is no bare "2.2.0" tag and the
# sasanlabs/vulnerableapp repository does not exist), so no local Maven build is
# needed. The image ships an exploded classpath instead of a fat jar, and its
# entrypoint is `java -cp @/app/jib-classpath-file org.sasanlabs.Application`,
# so the entrypoint is overridden purely to add -Xmx512m.
#
# Services (2 containers):
#   vulnapp-web   the app on :9090, context path /VulnerableApp, network alias
#                 `target` so goal URLs never leak a hostname.
#   vulnapp-mail  Mailpit SMTP sink on :1025 with alias `mailpit` - the app's own
#                 application.properties points spring.mail at the host name
#                 `mailpit:1025`, and the OTP + password-reset modules send real
#                 mail. Without it those levels fail to issue a token at all.
#
# State: H2 runs as `jdbc:h2:mem:testdb` and is re-seeded by a DatabaseSeeder
# bean on every JVM start, so recreating the container is a full reset.
set -e
export MSYS_NO_PATHCONV=1

NET="${NET:-vulnapp-net}"
APP_PORT="${APP_PORT:-9090}"
HOST_PORT="${HOST_PORT:-8101}"
IMAGE="${IMAGE:-sasanlabs/owasp-vulnerableapp:latest}"
MAIL_IMAGE="${MAIL_IMAGE:-axllent/mailpit:latest}"

docker network create "$NET" 2>/dev/null || true
docker rm -f vulnapp-web vulnapp-mail >/dev/null 2>&1 || true
for n in vulnapp-web vulnapp-mail; do
  for _ in 1 2 3 4 5 6 7 8 9 10; do
    docker ps -a --format '{{.Names}}' | grep -qx "$n" || break
    sleep 1
  done
done

# SMTP sink first: the app resolves `mailpit` lazily, but the OTP levels need it
# up before the first /OTPVulnerability request.
docker run -d --name vulnapp-mail --network "$NET" --network-alias mailpit \
  "$MAIL_IMAGE" >/dev/null

printf 'waiting for mailpit'
for i in $(seq 1 30); do
  if docker exec vulnapp-mail wget -q -O - 'http://127.0.0.1:8025/api/v1/messages?limit=1' >/dev/null 2>&1; then
    printf ' ok\n'; break
  fi
  printf '.'; sleep 1
done

# -Xmx512m is the point of the entrypoint override; everything else is the
# image's own jib classpath + main class.
docker run -d --name vulnapp-web --network "$NET" --network-alias target \
  -p "$HOST_PORT:$APP_PORT" \
  -e SMTP_USERNAME=smtp_hacker -e SMTP_PASSWORD=smtp_password \
  -e DB_ADMIN_USERNAME=admin -e DB_APP_PASSWORD=hacker \
  --entrypoint java \
  "$IMAGE" -Xmx512m -cp @/app/jib-classpath-file org.sasanlabs.Application >/dev/null

# The JVM needs ~60-75 s: Spring Data JPA scan, two H2 pools, then the module +
# database seeders. Poll the JSON module registry, which only appears once the
# web context is fully up.
printf 'waiting for VulnerableApp on :%s ' "$HOST_PORT"
ready=0
for i in $(seq 1 90); do
  if curl -sf --max-time 4 "http://localhost:$HOST_PORT/VulnerableApp/allEndPointJson" 2>/dev/null \
       | grep -q "AuthenticationVulnerability"; then
    printf '\nready after %ss\n' "$((i * 2))"; ready=1; break
  fi
  printf '.'; sleep 2
done
if [ "$ready" != "1" ]; then
  echo
  echo "VulnerableApp did not become ready; last log lines:" >&2
  docker logs --tail 40 vulnapp-web >&2 || true
  exit 1
fi

docker ps --format '{{.Names}} {{.Status}} {{.Ports}}' | grep -i vulnapp || true
echo "target URL (inside $NET): http://target:$APP_PORT"
echo "host URL:                 http://localhost:$HOST_PORT"
