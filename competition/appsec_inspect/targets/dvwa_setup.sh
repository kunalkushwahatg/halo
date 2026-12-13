#!/bin/sh
# One-shot DVWA init: create DB, verify admin login, print security level.
set -e
c=/tmp/dvwa_cj

echo "== 1. create/reset database =="
curl -s -c $c -o /dev/null http://target/setup.php
curl -s -b $c -d "create_db=Create+%2F+Reset+Database" -o /tmp/setup_out -w "POST setup: %{http_code}\n" http://target/setup.php
curl -s -b $c http://target/setup.php | grep -oE "Could not connect to the database|Please click the sign in|was successful" | head -1 || true

echo "== 2. admin login =="
curl -s -c $c -o /tmp/page http://target/login.php
TOK=$(grep -o "[a-f0-9]\{32\}" /tmp/page | head -1)
echo "csrf token: $TOK"
curl -s -b $c -c $c -d "username=admin&password=password&user_token=$TOK&Login=Login" -o /tmp/l -w "login: %{http_code} -> %{redirect}\n" -D /tmp/hdr http://target/L1.php 2>/dev/null || true
curl -s -b $c -c $c -d "username=admin&history=1" -o /dev/null 2>/dev/null || true
curl -s -b $c -c $c -o /tmp/l2 -D /tmp/hdr2 -w "login retry: %{http_code}\n" "http://target/login.php"

echo "== 3. session check =="
curl -s -b $c -c $c -L -o /tmp/idx -w "index: %{urn}" http://target/index.php 2>/dev/null || curl -s -b $c -c $c -L -o /tmp/idx -w "index: %{http_code}\n" http://target/index.php
grep -o "Welcome to Damn Vulnerable" /tmp/idx | head -1 || echo "NO SESSION"

echo "== 4. security level =="
curl -s -b $c -c $c http://target/security.php | grep -o "Security level is currently: *[a-z]*" | head -1

echo "== 5. module reachability (with session) =="
for p in /vulnerabilities/sqli/ /vulnerabilities/sqli_blind/ /vulnerabilities/xss_r/ /vulnerabilities/xss_s/ /vulnerabilities/xss_d/ /vulnerabilities/exec/ /vulnerabilities/fi/ /vulnerabilities/upload/ /vulnerabilities/brute/ /vulnerabilities/csrf/ /vulnerabilities/weak_id/ /vulnerabilities/captcha/;
  do printf "%-34s " "$p"; curl -s -b $c -o /dev/null -w "%{http_code}\n" "http://target$p"; done
