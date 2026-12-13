#!/usr/bin/env bash
# Reset bWAPP between collection chunks: up.sh removes the container and the
# bWAPP MySQL data volume and re-runs install.php, so a reset is a full reseed
# (default users, movie stock, blog/visitor rows) - nothing an episode did
# survives.
set -e
cd "$(dirname "$0")"
./up.sh
