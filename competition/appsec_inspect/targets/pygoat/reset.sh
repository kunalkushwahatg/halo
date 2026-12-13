#!/usr/bin/env bash
# Full state reset for the PyGoat target.
#
# PyGoat keeps everything an episode can write in SQLite tables inside the
# container filesystem (auth_user, introduction_login/_comments/_otp/
# _sql_lab_table/_authlogin/_tickits, plus session rows). There is no volume and
# no seeder service, so re-creating the container restores the image's own
# db.sqlite3 and up.sh then re-applies the seed + the spoiler block. Nothing an
# episode wrote survives.
set -e
cd "$(dirname "$0")"
./up.sh
