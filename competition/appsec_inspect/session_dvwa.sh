#!/bin/sh
# Capture DVWA route observations for signed-out, signed-in admin, and after-logout sessions.
set -eu
umask 077

app=http://127.0.0.1
work=$(mktemp -d)
trap 'rm -f "$work/owner" "$work/headers"; rmdir "$work"' EXIT
http() { /bin/wget -q --no-proxy '*' --timeout=12 "$@"; }

read_page() {
  name=$1 session=$2 route=$3
  shift 3
  status=$(http -O /dev/null -S "$@" "$app$route" 2>&1 | awk '/^  HTTP\// {code=$2} END {print code}')
  [ -n "${status:-}" ] || status=000
  headers=$(http -O /dev/null -S "$@" "$app$route" 2>&1 || true)
  type=$(printf '%s\n' "$headers" | awk 'tolower($1) == "content-type:" { sub(/\r$/, "", $2); sub(/;$/, "", $2); print $2 }')
  location=$(printf '%s\n' "$headers" | awk 'tolower($1) == "location:" { sub(/\r$/, "", $2); print $2 }')
  case "$location" in
    *login.php*) location=login ;;
    "") location=- ;;
    *) location=other ;;
  esac
  printf '%s\t%s\t%s\t%s\t%s\t%s\t-\n' "$name" "$session" "$route" "$status" "${type:--}" "$location"
}

# Sign in as the built-in admin account.
login=$(http -O /dev/null -S --save-cookies "$work/owner" --keep-session-cookies \
  --post-data='username=admin&password=password&Login=Login' "$app/login.php" 2>&1 || true)
echo "$login" | awk '/^  HTTP\// {code=$2} END {print code}' | grep -q '^30[12]$' \
  || { printf 'DVWA login did not redirect (see status above).\n' >&2; exit 1; }
# Harden the target: security level impossible.
http -O /dev/null --load-cookies "$work/owner" --save-cookies "$work/owner" --keep-session-cookies \
  --post-data='security=impossible&seclev_submit=Submit' "$app/security.php" >/dev/null 2>&1 || true

routes="
login:/login.php
index:/index.php
security:/security.php
setup:/setup.php
about:/about.php
brute:/vulnerabilities/brute/
sqli:/vulnerabilities/sqli/
xss_reflected:/vulnerabilities/xss_r/
"

printf '%s\n' "$routes" | while IFS=: read -r name route; do
  [ -n "$name" ] || continue
  read_page "$name" signed_out "$route"
  read_page "$name" signed_in_owner "$route" --load-cookies "$work/owner"
done
read_page logout signed_in_owner /logout.php --load-cookies "$work/owner" --save-cookies "$work/owner" --keep-session-cookies
printf '%s\n' "$routes" | while IFS=: read -r name route; do
  [ -n "$name" ] || continue
  read_page "$name" signed_out_after_logout "$route" --load-cookies "$work/owner"
done

# Cookie flags on the login response (Set-Cookie of PHPSESSID).
flags=$(http -O /dev/null -S --save-cookies "$work/cj" --keep-session-cookies \
  --post-data='username=admin&password=password&Login=Login' "$app/login.php" 2>&1 \
  | awk 'tolower($1) == "set-cookie:" {print tolower($0)}')
httponly=no; secure=no; samesite=none
printf '%s\n' "$flags" | grep -q 'httponly' && httponly=yes
printf '%s\n' "$flags" | grep -q 'secure' && secure=yes
printf '%s\n' "$flags" | grep -o 'samesite=[^;]*' | head -1 | sed 's/samesite=//' | { read -r v; [ -n "$v" ] && samesite=$v; }
printf 'login_headers\tsigned_out\t/login.php\t302\t-\t-\t-\t{"set_cookie_flags":{"httponly":%s,"secure":%s,"samesite":"%s"}}\n' \
  "$([ "$httponly" = yes ] && echo true || echo false)" \
  "$([ "$secure" = yes ] && echo true || echo false)" "$samesite"
