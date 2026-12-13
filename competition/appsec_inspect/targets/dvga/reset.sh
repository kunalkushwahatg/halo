#!/usr/bin/env bash
# Reset DVGA between collection chunks: the app keeps pastes/uploads/audit entries
# in its own sqlite file inside the container, so recreating the container wipes them.
set -e
cd "$(dirname "$0")"
./up.sh
