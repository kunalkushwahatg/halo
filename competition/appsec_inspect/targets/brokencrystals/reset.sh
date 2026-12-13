#!/usr/bin/env bash
# Full reset for Broken Crystals: bc-db is recreated from pg.sql (the postgres
# entrypoint only runs it on an empty data dir), which discards every user,
# testimonial, order and uploaded file created during a batch.
set -e
cd "$(dirname "$0")"
./up.sh
