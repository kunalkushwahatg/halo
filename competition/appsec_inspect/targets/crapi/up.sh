#!/usr/bin/env bash
# crAPI local stack (identity + community + web + pg + mongo + mailhog)
set -e
NET=crapi-net
PW=crapisecretpassword
docker network create $NET 2>/dev/null || true
docker rm -f c-pg c-mongo c-mailhog c-identity c-community c-workshop c-web 2>/dev/null || true

# Docker Desktop can leave the name briefly reserved after rm; wait before re-creating.
for n in c-pg c-mongo c-mailhog c-identity c-community c-workshop c-web; do
  for _ in 1 2 3 4 5 6 7 8 9 10; do
    docker ps -a --format '{{.Names}}' | grep -qx "$n" || break
    sleep 1
  done
done

docker run -d --name c-pg --network $NET -e POSTGRES_USER=admin -e POSTGRES_PASSWORD=$PW -e POSTGRES_DB=crapi postgres:14 -c max_connections=500 >/dev/null
docker run -d --name c-mongo --network $NET -e MONGO_INITDB_ROOT_USERNAME=admin -e MONGO_INITDB_ROOT_PASSWORD=$PW mongo:4.4 >/dev/null
docker run -d --name c-mailhog --network $NET crapi/mailhog:latest >/dev/null
sleep 10

docker run -d --name c-identity --network $NET \
 -e LOG_LEVEL=INFO -e DB_NAME=crapi -e DB_USER=admin -e DB_PASSWORD=$PW -e DB_HOST=c-pg -e DB_PORT=5432 \
 -e SERVER_PORT=8080 -e ENABLE_SHELL_INJECTION=false -e JWT_SECRET=crapi \
 -e MAILHOG_HOST=c-mailhog -e MAILHOG_PORT=1025 -e MAILHOG_DOMAIN=example.com \
 -e SMTP_HOST=smtp.example.com -e SMTP_PORT=587 -e SMTP_EMAIL=user@example.com -e SMTP_PASS=xxxxxxxxxxxxxx \
 -e SMTP_FROM=no-reply@example.com -e SMTP_AUTH=true -e SMTP_STARTTLS=true -e JWT_EXPIRATION=604800000 \
 -e ENABLE_LOG4J=false -e API_GATEWAY_URL=http://target -e TLS_ENABLED=false \
 -e TLS_KEYSTORE_TYPE=PKCS12 -e TLS_KEYSTORE=classpath:certs/server.p12 -e TLS_KEYSTORE_PASSWORD=passw0rd \
 -e TLS_KEY_PASSWORD=passw0rd -e TLS_KEY_ALIAS=identity \
 crapi/crapi-identity:latest >/dev/null
sleep 45

docker run -d --name c-community --network $NET \
 -e LOG_LEVEL=INFO -e IDENTITY_SERVICE=c-identity:8080 \
 -e DB_NAME=crapi -e DB_USER=admin -e DB_PASSWORD=$PW -e DB_HOST=c-pg -e DB_PORT=5432 \
 -e SERVER_PORT=8087 -e MONGO_DB_HOST=c-mongo -e MONGO_DB_PORT=27017 -e MONGO_DB_USER=admin \
 -e MONGO_DB_PASSWORD=$PW -e MONGO_DB_NAME=crapi -e JWT_SECRET=crapi \
 -e TLS_ENABLED=false -e TLS_CERTIFICATE=certs/server.crt -e TLS_KEY=certs/server.key \
 crapi/crapi-community:latest >/dev/null
sleep 15

docker run -d --name c-workshop --network $NET  -e LOG_LEVEL=INFO -e SERVER_PORT=8000 -e SECRET_KEY=crapi -e FILES_LIMIT=1000  -e DB_NAME=crapi -e DB_USER=admin -e DB_PASSWORD=$PW -e DB_HOST=c-pg -e DB_PORT=5432  -e MONGO_DB_HOST=c-mongo -e MONGO_DB_PORT=27017 -e MONGO_DB_USER=admin  -e MONGO_DB_PASSWORD=$PW -e MONGO_DB_NAME=crapi  -e IDENTITY_SERVICE=c-identity:8080 -e API_GATEWAY_URL=http://target  -e TLS_ENABLED=false -e TLS_CERTIFICATE=certs/server.crt -e TLS_KEY=certs/server.key  crapi/crapi-workshop:latest >/dev/null
sleep 20

docker run -d --name c-web --network $NET --network-alias target -p 8888:80 \
 -e COMMUNITY_SERVICE=c-community:8087 -e IDENTITY_SERVICE=c-identity:8080 \
 -e WORKSHOP_SERVICE=c-workshop:8000 -e CHATBOT_SERVICE=c-mailhog:8025 \
 -e MAILHOG_WEB_SERVICE=c-mailhog:8025 -e TLS_ENABLED=false \
 crapi/crapi-web:latest >/dev/null
sleep 8
echo "stack up:"
docker ps --format '{{.Names}} {{.Status}}' | grep '^c-' || true
