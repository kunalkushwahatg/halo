#!/bin/sh
# Capture DVWA route observations for signed-out, signed-in admin, and after-logout sessions.
# Uses only busybox wget (no GNU cookie-jar options): cookies are passed via --header.
set -e

app=http://127.0.0.1
WGET="/bin/wget -q -O /dev/null -S --timeout=12"

# fetch <cookie_header_or_empty> <url> -> prints "status<TAB>content-type<TAB>location"
fetch() {
  cookie=$1 url=$2
  if [ -n "$cookie" ]; then
    out=$($WGET --header "Cookie: $cookie" "$url" 2>&1) || true
  else
    out=$($WGET "$url" 2>&1) || true
  fi
  status=$(printf '%s\n' "$out" | awk '/^  HTTP\// {code=$2} END {print code}')
  [ -n "$status" ] || status=000
  type=$(printf '%s\n' "$out" | awk 'tolower($1)=="content-type:" {sub(/\r$/,"",$2); sub(/;.*/,"",$2); print $2}')
  location=$(printf '%s\n' "$out" | awk 'tolower($1)=="location:" {sub(/\r$/,"",$2); print $2}')
  case "$location" in
    *login.php*) location=login ;;
    "") location=- ;;
    *) location=other ;;
  esac
  printf '%s\t%s\t%s\n' "${status:-000}" "${type:--}" "$location"
}

read_page() {
  name=$1 session=$2 route=$3 cookie=$4
  set -- $(fetch "$cookie" "$app$route")
  printf '%s\t%s\t%s\t%s\t%s\t%s\t-\n' "$name" "$session" "$route" "$1" "$2" "$3"
}

# Initial page to obtain a session cookie.
init=$($WGET "$app/login.php" 2>&1) || true
sid=$(printf '%s\n' "$init" | awk 'tolower($1)=="set-cookie:" && /PHPSESSID/ {match($0, /PHPSESSID=[^;]+/); print substr($0, RSTART, RLENGTH)}' | head -1)
[ -n "$sid" ] || { echo "No PHPSESSID obtained" >&2; exit 1; }
guest="PHPSESSID=${sid#PHPSESSID=}; security=low"

# Initialize the database (DVWA ships unconfigured).
$WGET --header "Cookie: $guest" --post-data='create_db=Create+%2F+Reset+Database' "$app/setup.php" >/dev/null 2>&1 || true

# Sign in as the built-in admin account.
loginout=$($WGET --header "Cookie: $guest" --post-data='username=admin&password=password&Login=Login' "$app/login.php" 2>&1) || true
logincode=$(printf '%s\n' "$loginout" | awk '/^  HTTP\// {code=$2} END {print code}')
loginloc=$(printf '%s\n' "$loginout" | awk 'tolower($1)=="location:" {sub(/\r$/,"",$2); print $2}')
case "$logincode:$loginloc" in *index.php*) ;; *) echo "DVWA login failed (HTTP $logincode -> $loginloc)" >&2; exit 1 ;; esac
# DVWA rotates the session id on login; use the new one.
newsid=$(printf '%s\n' "$loginout" | awk 'tolower($1)=="set-cookie:" && /PHPSESSID/ {match($0, /PHPSESSID=[^;]+/); print substr($0, RSTART, RLENGTH)}' | head -1)
[ -n "$newsid" ] && sid="$newsid"

# Harden the target: security level impossible.
$WGET --header "Cookie: $guest" --post-data='security=impossible&seclev_submit=Submit' "$app/security.php" >/dev/null 2>&1 || true
owner="PHPSESSID=${sid#PHPSESSID=}; security=impossible"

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
  read_page "$name" signed_out "$route" "$guest"
  read_page "$name" signed_in_owner "$route" "$owner"
done
read_page logout signed_in_owner /logout.php "$owner"
printf '%s\n' "$routes" | while IFS=: read -r name route; do
  [ -n "$name" ] || continue
  read_page "$name" signed_out_after_logout "$route" "$owner"
done

# Cookie flags on the login response (Set-Cookie of PHPSESSID).
flags=$(printf '%s\n' "$init" | awk 'tolower($1)=="set-cookie:" {print tolower($0)}')
httponly=false; secure=false; samesite=none
printf '%s\n' "$flags" | grep -q 'httponly' && httponly=true
printf '%s\n' "$flags" | grep -q 'secure' && secure=true
sv=$(printf '%s\n' "$flags" | grep -o 'samesite=[^;]*' | head -1 | cut -d= -f2)
[ -n "$sv" ] && samesite=$sv
printf 'login_headers\tsigned_out\t/login.php\t200\t-\t-\t-\t{"set_cookie_flags":{"httponly":%s,"secure":%s,"samesite":"%s"}}\n' "$httponly" "$secure" "$samesite"
