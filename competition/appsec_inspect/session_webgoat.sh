#!/bin/bash
set -euo pipefail
umask 077

app=http://127.0.0.1:8080/WebGoat
work=$(mktemp -d)
trap 'rm -f "$work/owner" "$work/headers"; rmdir "$work"' EXIT
username="halo$(tr -d '-' </proc/sys/kernel/random/uuid)"
password="$(cut -c1-8 /proc/sys/kernel/random/uuid)"
http=(curl --silent --show-error --noproxy '*' --max-time 12 --output /dev/null)

"${http[@]}" --cookie-jar "$work/owner" "$app/registration"
registration=$("${http[@]}" --write-out '%{http_code} %{redirect_url}' \
  --cookie "$work/owner" --cookie-jar "$work/owner" \
  --data-urlencode "username=$username" --data-urlencode "password=$password" \
  --data-urlencode "matchingPassword=$password" --data-urlencode 'agree=true' "$app/register.mvc")
if [[ "$registration" != "302 $app/attack"* ]]; then
  printf 'Fixture registration did not redirect to the course (HTTP %s).\n' "${registration%% *}" >&2
  exit 1
fi
# WebGoat v2023.8 loops /attack -> start.mvc for a fresh session; use an authenticated
# service page that returns 200 as the signed-in baseline instead.
owner_status=$("${http[@]}" --write-out '%{http_code}' --cookie "$work/owner" "$app/service/lessonmenu.mvc")
[[ "$owner_status" == 200 ]] || { printf 'Signed-in baseline failed (HTTP %s).\n' "$owner_status" >&2; exit 1; }

read_page() {
  local name=$1 session=$2 route=$3
  shift 3
  local status location type
  status=$("${http[@]}" --dump-header "$work/headers" --write-out '%{http_code}' "$@" "$app$route")
  type=$(awk 'tolower($1) == "content-type:" { sub(/\r$/, "", $2); sub(/;$/, "", $2); print $2 }' "$work/headers")
  location=$(awk 'tolower($1) == "location:" { sub(/\r$/, "", $2); print $2 }' "$work/headers")
  if [[ "$location" == "$app/login"* || "$location" == '/WebGoat/login'* ]]; then
    location=login
  elif [[ -n "$location" ]]; then
    location=other
  else
    location=-
  fi
  printf '%s\t%s\t/WebGoat%s\t%s\t%s\t%s\t-\n' "$name" "$session" "$route" "$status" "${type:--}" "$location"
}

routes=(
  "login:/login"
  "registration:/registration"
  "welcome:/welcome.mvc"
  "course:/attack"
  "report_card:/service/reportcard.mvc"
  "lesson_overview:/service/lessonoverview.mvc"
  "lesson_menu:/service/lessonmenu.mvc"
)
for entry in "${routes[@]}"; do
  read_page "${entry%%:*}" signed_out "${entry#*:}"
  read_page "${entry%%:*}" signed_in_owner "${entry#*:}" --cookie "$work/owner"
done
read_page logout signed_in_owner /logout --request POST --cookie "$work/owner" --cookie-jar "$work/owner"
for entry in "${routes[@]}"; do
  read_page "${entry%%:*}" signed_out_after_logout "${entry#*:}" --cookie "$work/owner"
done
