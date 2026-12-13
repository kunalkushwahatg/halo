#!/usr/bin/env bash
# Reset DVWS-Node between collection chunks: the seed script drops dvws_sqldb and
# clears the Mongo users/vouchers on every container start, so a recreate is a full reset.
set -e
cd "$(dirname "$0")"
./up.sh
