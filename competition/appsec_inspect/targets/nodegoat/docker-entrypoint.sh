#!/bin/sh
# Wait for the MongoDB sidecar, (re)seed the tutorial data, then serve.
# Same three steps as the upstream docker-compose command:
#   until nc -z mongo 27017 && node artifacts/db-reset.js && npm start
set -e

URI="${MONGODB_URI:-mongodb://mongo:27017/nodegoat}"
DBHOST="$(printf '%s' "$URI" | sed -e 's|^mongodb://||' -e 's|/.*$||' -e 's|^.*@||' -e 's|:.*$||')"
DBPORT="$(printf '%s' "$URI" | sed -n 's|.*:\([0-9][0-9]*\)/.*|\1|p')"
[ -n "$DBHOST" ] || DBHOST=mongo
[ -n "$DBPORT" ] || DBPORT=27017

echo "entrypoint: waiting for mongodb at $DBHOST:$DBPORT"
node -e '
const net = require("net");
const [host, port] = [process.argv[1], parseInt(process.argv[2], 10)];
let tries = 0;
const tick = () => {
  const s = net.connect(port, host);
  s.setTimeout(2000);
  s.on("connect", () => { s.destroy(); console.log("entrypoint: mongodb reachable"); process.exit(0); });
  s.on("timeout", () => s.destroy());
  s.on("error", () => s.destroy());
  s.on("close", () => {
    if (++tries >= 90) { console.error("entrypoint: mongodb never became reachable"); process.exit(1); }
    setTimeout(tick, 2000);
  });
};
tick();
' "$DBHOST" "$DBPORT"

echo "entrypoint: seeding the nodegoat database"
node /app/artifacts/db-reset.js

echo "entrypoint: starting the app"
exec node /app/server.js
