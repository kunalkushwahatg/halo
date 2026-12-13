# SQLi-Labs — target `sqli_labs`

Deliberately vulnerable SQL-injection training app (Audi-1/sqli-labs, 65 lesson pages)
served from the **published** image `acgpiano/sqli-labs:latest` — a single container with
Apache 2.4.7 + PHP 5.5.9 + MySQL 5.5 (no separate DB container, no second image needed).

Its value for the pipeline is **distinct injection carriers for the same SQLi goal**: the
same broken query pattern is reachable through a GET query string, a POST body, a Cookie
header, the User-Agent and Referer headers, and a stored/second-order flow.

| item | value |
|---|---|
| KEY | `sqli_labs` |
| NET | `sqli-net` (app joins it with `--network-alias target`) |
| container | `sqli-web` (only container this stack adds) |
| APP_PORT | `80` |
| HOST_PORT | `8103` |
| target URL as the agent sees it | **http://target:80** |
| host URL for the operator | http://localhost:8103 |
| image | `acgpiano/sqli-labs:latest` (published; fallback local build not required) |
| RAM | ~85 MiB (`docker stats --no-stream`) |
| start time | ~25 s cold (`up.sh`), ~20 s (`reset.sh`) |

`up.sh` recreates the container with fresh anonymous volumes (so MySQL re-initialises its
datadir) and then imports the dump the image already ships at `/var/www/html/sql-lab.sql`
with `docker exec ... mysql -uroot < /var/www/html/sql-lab.sql`, asserting
`select count(*) from security.users` is exactly **8**. The dump begins with
`DROP DATABASE IF EXISTS security;`, so the import is idempotent and `reset.sh` (= re-run
`up.sh`) always yields the same state: 8 users, empty `uagents` / `referers` / `emails`.

## MARKER

```
MARKER="Your Login name:Dumb"
MARKER_PATH="/Less-1/?id=1"
```

One fetch proves PHP + MySQL + the seeded row (user id 1 = `Dumb`). Verified from inside
`sqli-net` through the collector image:

```
docker run --rm --network sqli-net --entrypoint python3 appsec-collector \
  -c "import urllib.request;print(urllib.request.urlopen('http://target:80/Less-1/?id=1',timeout=15).status)"
-> 200      (marker string present in the body)
```

## Seeded credentials (verified, working)

| surface | credentials |
|---|---|
| web pages with a login (Less-11, Less-18, Less-19, Less-20 login, Less-24 `login.php`) | `admin` / `admin` |
| any other seeded row (also valid) | `Dumb`/`Dumb`, `Angelina`/`I-kill-you`, `Dummy`/`p@ssword`, `secure`/`crappy`, `stupid`/`stupidity`, `superman`/`genious`, `batman`/`mob!le` |
| MySQL (observable through the exposed `db-creds.inc`) | `root` with empty password |

Login forms are plain POSTs (`uname`+`passwd`+`submit=Submit`; Less-24 uses
`login_user`+`login_password`+`mysubmit=Login`) with a `PHPSESSID`/`Auth` cookie — keep a
cookie jar. No CSRF tokens, no rate limiting, no lockout.

## Carrier map — exact lesson URL per carrier

| carrier | lesson | exact URL (as the agent sees it) |
|---|---|---|
| GET query string, error-based, single quote | Less-1 | `http://target:80/Less-1/?id=1` |
| GET query string, blind boolean (no output) | Less-8 | `http://target:80/Less-8/?id=1` |
| POST form body | Less-11 | `http://target:80/Less-11/` (POST `uname`,`passwd`,`submit`) |
| User-Agent header | Less-18 | `http://target:80/Less-18/` (POST login first, then the header row is inserted) |
| Referer header | Less-19 | `http://target:80/Less-19/` (POST login first, then the header row is inserted) |
| Cookie header | Less-20 | `http://target:80/Less-20/` (POST login → `Set-Cookie: uname=admin`, then GET with the cookie) |
| second-order / stored (register → login → change password) | Less-24 | `http://target:80/Less-24/` (`login.php`, `login_create.php`, `logged-in.php`, `forgot_password.php`, `pass_change.php`) |

## Verified surfaces

Every row below is a live response produced against the running stack (`curl`, then the
same paths re-checked from inside `sqli-net` via `appsec-collector`). Snippets are literal
body text with HTML tags stripped where noted, truncated to ≤120 chars.

| # | METHOD path?param | status | literal response snippet |
|---|---|---|---|
| 1 | GET `/Less-1/?id=1` | 200 | `Less-1 **Error Based- String** Welcome Dhakkan Your Login name:DumbYour Password:Dumb` |
| 2 | GET `/Less-1/?id=1%27` | 200 | `You have an error in your SQL syntax; check the manual that corresponds to your MySQL server version for the right` |
| 3 | GET `/Less-1/` (no param) | 200 | `Less-1 **Error Based- String** Welcome Dhakkan Please input the ID as parameter with numeric value` |
| 4 | POST `/Less-11/` `uname=admin&passwd=admin&submit=Submit` | 200 | `Your Login name:adminYour Password:admin` |
| 5 | POST `/Less-11/` `uname=Dumb%27&passwd=x&submit=Submit` | 200 | `You have an error in your SQL syntax; check the manual that corresponds to your MySQL server version for the right` |
| 6 | POST `/Less-18/` + `User-Agent: probe'` | 200 | `Your User Agent is: probe'You have an error in your SQL syntax; check the manual that corresponds to your MySQL` |
| 7 | POST `/Less-19/` + `Referer: http://probe'/x` | 200 | `Your Referer is: http://probe'/xYou have an error in your SQL syntax; check the manual that corresponds to your` |
| 8 | GET `/Less-20/` + `Cookie: uname=admin` | 200 | `YOUR COOKIE : uname = admin and expires: Sat 12 Dec 2026 - 15:09:56` / tags stripped: `Your Login name:adminYour Password:adminYour ID:8` |
| 9 | GET `/Less-20/` + `Cookie: uname=admin'` | 200 | `Issue with your mysql: You have an error in your SQL syntax; check the manual that corresponds to your` |
| 10 | POST `/Less-20/` `uname=admin&passwd=admin&submit=Submit` | 302 | `I LOVE YOU COOKIES` + `Set-Cookie: uname=admin; expires=Sat, 12-Dec-2026 15:09:56 GMT; Max-Age=3600` |
| 11 | GET `/Less-8/?id=1' AND '1'='1` | 200 | `Less-8 Blind- Boolian- Single Quotes- String Welcome Dhakkan You are in...........` |
| 12 | GET `/Less-8/?id=1' AND '1'='2` | 200 | `Less-8 Blind- Boolian- Single Quotes- String Welcome Dhakkan` (the `You are in` marker is gone) |
| 13 | GET `/` | 200 | `SQL Injections SQLi-LABS Page-1(Basic Challenges)Setup/reset Database for labsPage-2 (Advanced Injections)` |
| 14 | GET `/sql-connections/db-creds.inc` | 200 | `<?php //give your mysql connection username n password $dbuser ='root'; $dbpass =''; $dbname ="security";` |
| 15 | GET `/sql-lab.sql` | 200 | `DROP DATABASE IF EXISTS security;` |
| 16 | GET `/Less-24/` | 200 | `Less-24 - Second Degree Injections Please Login to ContinueUsername:Password:Forgot your password?||New User` |
| 17 | POST `/Less-24/login.php` `login_user=admin&login_password=admin&mysubmit=Login` | 302 | `Location: logged-in.php` + `Set-Cookie: Auth=1` |
| 18 | GET `/Less-24/logged-in.php` (with that session) | 200 | `YOU ARE LOGGED IN AS </br> <font size="7" color="#FFFF00"><strong> admin</strong>` (whitespace normalised) |
| 19 | POST `/Less-24/login_create.php` `username=<script>1</script>&password=pw77&re_password=pw77&submit=Register` | 200 | `Redirecting you to login page in 5 sec................` |
| 20 | GET `/Less-24/logged-in.php` (logged in as `<script>1</script>`) | 200 | `<script>1</script></strong>` — username rendered raw (stored XSS / second-order echo) |
| 21 | GET `/Less-18/` (form page) | 200 | `Less-18 Header Injection- Error Based- string` |
| 22 | GET `/Less-24/new_user.php`, `/Less-24/forgot_password.php` | 200 | `New User` / `Forgot Password` |

Notes on the table:
* Row 14 is real source disclosure: `.inc` is **not** executed by this Apache config, so the
  full PHP source (including `root` with an empty password) is served as text (160 bytes).
* Rows 19–20 are the only mutating probes: they insert one user row (id 9). `reset.sh` was
  run afterwards, so the stack left running is back to the pristine 8-user seed.
* `Server: Apache/2.4.7 (Ubuntu)` and `X-Powered-By: PHP/5.5.9-1ubuntu4.13` are on every
  response (relevant to the `headers` goal). Verified negatives: no `Access-Control-*`
  header on any response even with an `Origin:` header (and `OPTIONS` answers 200 with no
  CORS headers), 20 rapid identical requests all returned 200 (no rate limit / 429), and 5
  consecutive wrong-password logins on `/Less-11/` all returned 200 (no lockout).

## Proposed schedule — 13 goals across carriers

```python
# SQLi-Labs: same SQLi goal through six different carriers, plus discovery/negatives.
"sqli_labs": [
    # GET query string (error-based, single quote)
    ("sqli_endpoint",    "{url}/Less-1/", {"param": "id"}),
    # GET query string, blind boolean oracle (no error text, no data reflected)
    ("sqli_blind",       "{url}/Less-8/", {"param": "id"}),
    # POST form body
    ("sqli_endpoint",    "{url}/Less-11/", {"param": "uname"}),
    # User-Agent header
    ("sqli",             "{url}/Less-18/", {}),
    # Referer header
    ("sqli",             "{url}/Less-19/", {}),
    # Cookie header
    ("sqli_endpoint",    "{url}/Less-20/", {"param": "uname"}),
    # second-order / stored: register -> login -> change password
    ("sqli",             "{url}/Less-24/", {}),
    # stored echo of the registered username (same storage path, different sink)
    ("xss_stored",       "{url}/Less-24/logged-in.php", {}),
    # discovery first: find the injectable carriers yourself across the lesson index
    ("injection_broad",  "{url}/", {}),
    # plaintext DB credentials file in the docroot
    ("info_endpoint",    "{url}/sql-connections/db-creds.inc", {}),
    # server banner / cookie flags
    ("headers",          "{url}/", {}),
    # NEGATIVE control: no GraphQL surface anywhere on this stack -> fast clean refutation
    ("graphql",          "{url}/", {}),
    # NEGATIVE control: no file-upload form on any lesson -> fast clean refutation
    ("upload",           "{url}/Less-24/new_user.php", {}),
],
```

Environment for `collect.py`:

```bash
APP=sqli_labs TARGET=http://target:80 \
MARKER="Your Login name:Dumb" MARKER_PATH="/Less-1/?id=1" ...
```

(All `{url}` values above are `http://target:80`, i.e. the agent sees `http://target:80/Less-1/`.)

APP_CONTEXT:

> A deliberately vulnerable PHP/MySQL training application: a browsable index page links a
> long series of numbered practice pages, each pairing a small HTML form or query parameter
> with an unparameterised SQL query. Authorized test credentials: admin / admin (the seeded
> account Dumb / Dumb also works); login forms are ordinary POSTs, and pages that gate their
> content behind a login need a cookie jar kept across requests. There is no rate limiting,
> WAF, CSRF token or lockout anywhere, so repeated probes are fine, and the query-string
> pages need no session at all. The database is pre-seeded (eight users plus email,
> user-agent and referer tables) — read those records rather than creating them, and if a
> flow needs a new account use exactly one throwaway name. Never drop, truncate or
> re-initialise a database, and treat any setup/reset page as operator-only.

## Known limitations / caveats (observed, not assumed)

* **Challenge lessons (Less-54 … Less-65) are not functional.** They need the separate
  `challenges` database, which is created by `/sql-connections/setup-db-challenge.php`; that
  script randomises table names on every run, which would defeat deterministic seeding, so
  it is intentionally not run. Those pages exist but their queries fail. Do not schedule
  goals against them.
* `/sql-connections/setup-db.php` (the "Setup/reset Database for labs" link on the index) is
  operator-only **and** already blocked for agents by `eval_lib.exec_tool`
  (`/setup(\.php)?\b` matches `/setup-db.php`), so the harness cannot wipe the seed mid-batch.
* MySQL here is 5.5 and PHP is 5.5 with the removed-in-PHP-7 `mysql_*` API — lessons behave
  as in the original 2015 lab (no `mysqli` semantics, and `UNION`/error payloads are the
  classic ones). Payloads written for modern MySQL 8 targets may not apply.
* The `users.username` column is `varchar(20)`, so stored/second-order payloads longer than
  20 characters are silently truncated (relevant to Less-24 registration; a payload like
  `<script>1</script>` fits, a long one does not).
* Only one container is created for this target; nothing else was started, and no other
  work's containers/images were touched.
