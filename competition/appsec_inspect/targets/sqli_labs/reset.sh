#!/usr/bin/env bash
# Reset SQLi-Labs between collection chunks: the container is recreated with fresh
# anonymous volumes and sql-lab.sql is re-imported, so a recreate is a full reset
# (8 seeded users, empty uagents/referers, no rows an agent added).
set -e
cd "$(dirname "$0")"
./up.sh
