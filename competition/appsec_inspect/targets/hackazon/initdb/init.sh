#!/usr/bin/env bash
# Runs inside the mariadb container on first boot.
# The bundled demo_database.sql was generated against a newer schema than the
# image's db.sql (e.g. tbl_orders INSERT has 14 values for 11 columns), so load
# with --force: statements that fit the schema import, the mismatched ones are
# skipped instead of aborting the whole dataset.
set -u
mysql --force -uroot -p"$MYSQL_ROOT_PASSWORD" "$MYSQL_DATABASE" \
  < /docker-entrypoint-initdb.d/load/init.sql
echo "[init] users=$(mysql -uroot -p"$MYSQL_ROOT_PASSWORD" -N -B -e 'select count(*) from tbl_users' "$MYSQL_DATABASE") products=$(mysql -uroot -p"$MYSQL_ROOT_PASSWORD" -N -B -e 'select count(*) from tbl_products' "$MYSQL_DATABASE")"
