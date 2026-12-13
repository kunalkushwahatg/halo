#!/usr/bin/env bash
# Reset VulnerableApp between collection chunks. The H2 database is
# `jdbc:h2:mem:testdb`, seeded at startup by the app's DatabaseSeeder bean, and
# the Mailpit sink keeps mail in memory - so a container recreate is a full
# reset (fresh seeded rows, empty inbox, empty shared-cache state).
set -e
cd "$(dirname "$0")"
./up.sh
