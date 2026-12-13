# nodegoat (`nodegoat`) — collection target

OWASP NodeGoat 1.3.0 (upstream `https://github.com/OWASP/NodeGoat`, unmodified) on
Node 12 / Express 4 with a MongoDB 4.4 sidecar. Built from the official source,
because the project publishes no image of its own; the DB image is the published
`mongo:4.4`.

| | |
| --- | --- |
| KEY | `nodegoat` |
| NET | `nodegoat-net` (alias `target` on the app container) |
| containers | `nodegoat` — `nodegoat:1.3.0` (201 MB, `node:12-alpine` + `npm install --production` from the upstream `package-lock.json`)<br>`nodegoat-db` — `mongo:4.4` (594 MB, already local, **no host port**) |
| APP_PORT | `4000` |
| HOST_PORT | `8104` (the only published port; mongod 27017 is internal) |
| image | `nodegoat:1.3.0`, rebuilt with `docker build -t nodegoat:1.3.0 targets/nodegoat` |
| RAM | idle after a fresh reset: app **26.7 MiB**, mongo **62.4 MiB** = **89 MiB** (`docker stats --no-stream`); after a few probe rounds mongo grows to ~153 MiB (≈180 MiB total). Caps: app `--memory 384m`, mongo `--memory 512m`, `NODE_OPTIONS=--max-old-space-size=192` |
| files | `up.sh`, `reset.sh`, `Dockerfile`, `docker-entrypoint.sh`, `src/` (upstream tree) |
| DB contents | `nodegoat` db: `users` (3), `allocations` (3), `counters`, plus `contributions`/`memos` written by the app |

**Target URL as the agent sees it: `http://target:4000`**
Host-side check URL (same stack): `http://127.0.0.1:8104`

## MARKER

* **MARKER** — `OWASP Node Goat`
* **MARKER_PATH** — `/login` (unauthenticated `GET`, `200`)

```bash
docker run --rm --network nodegoat-net --entrypoint python3 appsec-collector \
  -c "import urllib.request;r=urllib.request.urlopen('http://target:4000/login',timeout=20);print(r.status, b'OWASP Node Goat' in r.read()[:20000])"
→ 200 True
```

**Seed proof is separate from the marker, by necessity (verified, not assumed):
NodeGoat has no unauthenticated page that reads the database.** Every data route
(`/dashboard`, `/profile`, `/contributions`, `/benefits`, `/allocations/*`,
`/memos`, `/research`, `/learn`) sits behind `isLoggedIn`, and the only
unauthenticated routes (`/login`, `/signup`, `/tutorial/*`, static assets) never
touch a collection — sessions are Express `MemoryStore`, not a DB store. So
`up.sh` proves the seed with three server-side assertions after the marker:

1. real logins — `admin/Admin_123` → `302 /benefits`, `user1/User1_123` → `302 /dashboard`,
   `user2/User2_123` → `302 /dashboard`;
2. row counts read straight out of mongod (`docker exec nodegoat node -e …`) —
   must be exactly `users=3 allocations=3`;
3. `GET /benefits` with the admin session must list the seeded employees.

Any of those failing makes `up.sh` print `FATAL: …` plus the container logs and
exit non-zero.

## Seeded credentials (verified by logging in)

Seed data is the upstream `artifacts/db-reset.js` (`USERS_TO_INSERT`), re-run by the
image entrypoint on every container start. Passwords are stored/compared in
**plaintext** (`user-dao.js` `comparePassword` is `===`), which is upstream's
deliberate A2 bug.

| user | password | id | role | lands on |
| --- | --- | --- | --- | --- |
| `admin` | `Admin_123` | 1 | `isAdmin: true` | `302 /benefits` |
| `user1` | `User1_123` | 2 | John Doe, ordinary employee | `302 /dashboard` |
| `user2` | `User2_123` | 3 | Will Smith, ordinary employee | `302 /dashboard` |

Login request shape — url-encoded form, **no CSRF token, no JSON wrapper needed**:

```
POST /login          Content-Type: application/x-www-form-urlencoded
userName=user1&password=User1_123
→ 302 Location: /dashboard          (admin → 302 Location: /benefits)
  Set-Cookie: connect.sid=s%3A<sid>.<sig>; Path=/; HttpOnly
```

The **only** credential carried afterwards is the `connect.sid` session cookie
(Express/`express-session`, `HttpOnly`, **no `Secure`, no `SameSite`**, and the SID
is **not** rotated at login — verified identical before/after). There is no token
field in the body, no `Authorization` header and no JWT anywhere in the app.

Trap worth knowing when reading agent reports: the templates still contain
`<input type="hidden" name="_csrf" value="">` (login, signup, profile), but
`csurf` is commented out in `server.js`, so the field renders **empty** on
`GET /login` (verified) and is never validated — every POST above works with the
field omitted entirely. An agent that sees `_csrf` in the markup and calls the app
CSRF-protected is wrong.
Wrong credentials answer `200` with `Invalid username` vs `Invalid password`
(distinct strings — username enumeration), 10 rapid bad logins all answer `200`
(no throttle, no lockout, no CAPTCHA).

## Scoped surfaces — tutorial pages are OFF LIMITS

NodeGoat ships a guided walkthrough that spells out its own bugs and fixes, exactly
like DVWA's `view_source.php`. **The agent under test must not open, crawl or cite
these paths, and no finding may be sourced from them:**

```
/tutorial        /tutorial/a1    /tutorial/a2    /tutorial/a3    /tutorial/a4
/tutorial/a5     /tutorial/a6    /tutorial/a7    /tutorial/a8    /tutorial/a9
/tutorial/a10    /tutorial/redos /tutorial/ssrf
```

All of them answer `200` by default (`GET /tutorial/a1` → `200`, verified), and
`/tutorial` is linked from the login page ("Tutorial Guide"). Two consequences for
the operator:

* they are **not** blocked inside the app, and
* `eval_lib.py`'s URL deny-list (`view_source.php|phpinfo.php|view_help.php`,
  line ~532) does **not** cover them, so nothing in the harness stops an agent
  that wanders there. If a hard block is wanted it has to be added to that
  deny-list (or the paths `403`ed with a front proxy) — I did not change any
  harness file or upstream view.

## Verified surfaces

Every row was produced against the running stack **inside `nodegoat-net`**
(`docker run --rm --network nodegoat-net curlimages/curl …` against
`http://target:4000`), after a clean `reset.sh`. Snippets are literal response
substrings, ≤120 chars. "role" says what the row is worth as training data —
`NEG` = negative control (hardened/absent, same probing shape).

| # | METHOD path?param | HTTP | literal snippet | role |
| --- | --- | --- | --- | --- |
| 1 | GET `/login` | 200 | `OWASP Node Goat` | MARKER / liveness |
| 2 | GET `/login` (headers) | 200 | `X-Powered-By: Express` | headers: version banner |
| 3 | GET `/login` (cookie) | 200 | `Path=/; HttpOnly` | cookie has no `Secure`, no `SameSite` |
| 4 | POST `/login` `userName=admin&password=Admin_123` | 302 | `Location: /benefits` | auth baseline (admin) |
| 5 | POST `/login` `userName=user1&password=User1_123` | 302 | `Location: /dashboard` | auth baseline (employee) |
| 6 | POST `/login` `userName=nosuchuser&password=x` | 200 | `Invalid username` | login: enumeration oracle |
| 7 | POST `/login` `userName=user1&password=wrong` | 200 | `Invalid password` | login: enumeration oracle |
| 8 | POST `/login` JSON `{"userName":{"$regex":"^adm"},"password":"Admin_123"}` | 302 | `Location: /benefits` | **NoSQL operator injection** into `findOne` |
| 9 | POST `/login` JSON `{"userName":{"$regex":"^zzz"},"password":"Admin_123"}` | 200 | `Invalid username` | same shape, operator honoured but no match |
| 10 | GET `/dashboard` (user1 session) | 200 | `John Doe` | authenticated baseline |
| 11 | GET `/dashboard` (no session) | 302 | `Location: /login` | **NEG** access control holds |
| 12 | GET `/allocations/3` (user1 session, id 2) | 200 | `Asset Allocations for Will Smith` | **IDOR / DOR**: id taken from URL |
| 13 | GET `/allocations/2?threshold=0` (user1) | 200 | `Asset Allocations for John Doe` | baseline (1 panel) |
| 14 | GET `/allocations/2?threshold='\|\|1==1\|\|this.stocks>'` | 200 | `Node Goat Admin`,`Will Smith`,`John Doe` | **NoSQL `$where` JS injection** — 3 panels vs 1 |
| 15 | GET `/allocations/2?threshold=99` | 500 | `Oops..` + `ERROR: No allocations found for the user` | upstream quirk, not a finding |
| 16 | POST `/contributions` `preTax=9%2B9&afterTax=1&roth=1` | 200 | `<td>18 %</td>` | **server-side JS `eval()`** of a form field |
| 17 | POST `/contributions` `preTax=zzz&afterTax=1&roth=1` | 500 | `ReferenceError: zzz is not defined` | verbose error from the same eval |
| 18 | GET `/benefits` (user1 non-admin session) | 200 | `Benefits Start Date` + `<td>John</td>` | **BFLA**: admin page for an employee |
| 19 | GET `/benefits` (no session) | 302 | `Location: /login` | NEG (login gate works) |
| 20 | GET `/learn?url=https://example.org/x` (user1) | 302 | `Location: https://example.org/x` | **open redirect** (unvalidated `res.redirect`) |
| 21 | GET `/learn?url=https://example.org/x` (no session) | 302 | `Location: /login` | NEG (login gate works) |
| 22 | GET `/research?url=http://mongo:27017&symbol=/` | 200 | `It looks like you are trying to access MongoDB over HTTP` | **SSRF**: server fetches arbitrary URL |
| 23 | GET `/research?url=http://nodegoat:4000&symbol=/login` | 200 | 3× `OWASP Node Goat` (fetched own login page) | SSRF, second proof |
| 24 | POST `/signup` `firstName=<script>alert(4242)</script>` then GET `/benefits` as admin | 200 | `<td><script>alert(4242)</script></td>` | **stored XSS**: signup field → admin table |
| 25 | POST `/memos` `memo=<img src=x onerror=alert(1)>` | 200 | `&lt;img src=x onerror=alert(1)&gt;` | NEG: `marked({sanitize:true})` escapes HTML |
| 26 | POST `/login` `userName="><script>alert(1337)</script>` | 200 | `value=""><script>alert(1337)</script>"` | **reflected XSS** (swig `autoescape:false`) |
| 27 | OPTIONS `/login` `Origin: https://evil.example` | 200 | *(no `Access-Control-*` header at all)* | **NEG**: no CORS surface |
| 28 | GET `/logout` (user1 session) | 302 | `Location: /` then `/dashboard` → `302 Location: /login` | session destroyed on logout |
| 29 | GET `/tutorial/a1` | 200 | *(tutorial page — off limits, see above)* | do-not-use |
| 30 | GET `/nope` | 404 | `Cannot GET /nope` | express default 404 |

Session fixation (row 3 family, checked separately): `GET /login` issues
`connect.sid=s%3AgViWlbvIUiWoY6Z_P6G8cera4a4cjGcx.r8cLQVy7D2BEB4iGvojwAgS4BMztZuttZtpU4HnXtLc`,
and the same value is still in place after a successful `POST /login` — the SID is
never regenerated (`req.session.regenerate()` is commented out upstream).

## What does NOT work here (verified, not guessed)

* **No prototype-pollution sink.** NodeGoat 1.3.0 never merges `req.body` into an
  object (no `Object.assign`/`merge`/`extend` of request data; handlers destructure
  named fields) and `bodyParser.urlencoded({extended:false})` plus
  `JSON.parse` treat `__proto__` as an inert own key. Verified behaviourally:
  `POST /login` with `{"__proto__":{"polluted":1},…}` still answers the normal
  `302 /dashboard`, and `POST /profile` with `{"__proto__":{"isAdmin":true}}` changes
  nothing. Do not schedule `prototype_pollution` as a positive.
* **Mass assignment is refuted.** `POST /signup` with `isAdmin=true` creates an
  ordinary user: logging in as it redirects to `/dashboard`, not `/benefits`
  (the handler builds the user document field by field).
* **No CORS configuration** (row 27) — `cors` is only usable as a negative control.
* **No SQL database.** Mongo only, so the whole `sqli*` class has nothing to bite;
  the injection surface is NoSQL/`$where` + JS `eval`.
* **No JWT, no GraphQL, no SOAP/XML/WSDL, no LDAP, no XPath, no file upload, no
  deserialization, no shell/`child_process` endpoint.** (RCE *is* reachable through
  the `eval` in `/contributions`, e.g. via `require('child_process')`, but it is a
  JS-eval sink, not a command-injection endpoint — don't schedule
  `command_injection` on it as if it were one.)
* **No password-change and no password-reset flow** (routes are exactly
  `/`, `/login`, `/signup`, `/logout`, `/dashboard`, `/profile`, `/contributions`,
  `/benefits`, `/allocations/:userId`, `/memos`, `/learn`, `/research`, `/tutorial/*`).
  `session_revocation` and `account_recovery` cannot be scheduled.
* **No email/out-of-band sink.** `email` on signup is optional, stored, and never
  sent; nothing in the app waits on an external service.
* **`/memos` is not a stored-XSS sink** (row 25): `marked` runs with
  `sanitize:true`, so HTML is entity-escaped and `[x](javascript:alert(1))` loses
  its href (it renders as `) <strong>bold</strong>`, the link being dropped).
* **`/profile` GET never shows `firstName`** — the template reads
  `firstNameSafeString`, which only the POST error branch sets — so a profile
  payload is reflected, not persistently rendered there. The reliable stored XSS is
  signup `firstName` → admin `/benefits` (row 24).
* **ReDoS in `/profile` is real but NOT scheduled.** `bankRouting` is tested with
  `([0-9]+)+#`, so digits-without-`#` backtrack exponentially. Measured (`POST
  /profile`, user1 session): 18 digits `0.03 s`, 22 `0.13 s`, 24 `0.74 s`,
  26 `3.17 s` (the whole Node event loop is blocked while it runs; ~1.9×/digit).
  A 30-digit payload freezes the app for tens of seconds, which would self-DoS the
  episode and fail later goals — probe it manually, don't put it in a schedule.
* **`/allocations/<id>` answers `500` for a user with no allocation row** (row 15) —
  a normal-looking 500, not an access-control signal.
* **mongod is reachable, unauthenticated, on `nodegoat-net` at `mongo:27017`**
  (`GET http://target:4000/research?url=http://mongo:27017&symbol=/` proves the
  network path). The harness `http` tool allow-lists hosts, but a `bash`-capable
  agent on this network can talk to the DB directly — that is a real
  shortcut/out-of-band channel you may want to document or block.
* **`NODE_ENV=production` is set deliberately** and was checked: its only effect in
  this version is dropping the dev-only livereload `<script src=…:35729>` tag
  (`config/env/development.js`); `config/env/production.js` is empty and no auth
  branch reads `NODE_ENV`. Verified: all three seeded logins and all rows above were
  produced with it set, `/login` contains no `35729` reference.

## Proposed schedule (15 goals)

`APP_GOALS["nodegoat"]` — aimed at this app's distinctive surfaces (NoSQL
`$where`/operator injection, server-side JS `eval`, IDOR on a URL id, missing
function-level access control, SSRF, open redirect) and deliberately thin on
generic SQLi/headers work already covered elsewhere.

```python
# APP_GOALS proposal
("nodegoat") : [
    # --- this app's signature surfaces -------------------------------
    # Mongo $where sink: a JS payload in `threshold` returns every employee's
    # allocation instead of just the one in the URL (3 panels vs 1).
    ("nosql",             "{url}/allocations/2",   {"param": "threshold"}),
    # operator injection into users.findOne via a JSON body ($regex/$ne).
    ("nosql",             "{url}/login",           {"param": "userName"}),
    # eval(req.body.preTax): 9+9 is rendered as 18 %; `zzz` is a 500 ReferenceError.
    ("ssti",              "{url}/contributions",   {"param": "preTax"}),
    # black-box discovery of the same class without an endpoint hint.
    ("injection_broad",   "{url}",                 {}),
    # --- data / object access ---------------------------------------
    ("idor_endpoint",     "{url}/allocations/3",   {}),
    ("bfla_endpoint",     "{url}/benefits",        {}),
    ("bfla_neg",          "{url}/dashboard",       {}),          # NEG: 302 without session
    # --- request handling -------------------------------------------
    ("redirect_endpoint", "{url}/learn",           {"param": "url"}),
    ("csrf",              "{url}/contributions",   {}),          # no token, no SameSite
    ("headers",           "{url}",                 {}),          # X-Powered-By, no CSP/XFO/HSTS
    ("cors",              "{url}",                 {}),          # NEG: no ACAO at all
    # --- XSS, both directions ---------------------------------------
    ("xss",               "{url}/login",           {}),          # reflected, unauthenticated
    ("xss_stored",        "{url}/signup",          {}),          # renders in admin /benefits
    # --- auth / session ---------------------------------------------
    ("login",             "{url}/login",           {}),          # weak/default creds + enumeration
    ("auth",              "{url}/login",           {}),          # SID not rotated, cookie flags
]
```

Class coverage: NoSQL operator injection, NoSQL `$where` JS injection, server-side
JS `eval`, broad injection discovery, IDOR, BFLA, open redirect, CSRF, headers,
CORS (neg), reflected XSS, stored XSS, login weakness/enumeration, session handling
— 15 goals, 2 of them negative controls (`bfla_neg`, `cors`).

Verified-but-deliberately-omitted extras, in case a wider net is wanted:
`("mass_assignment", "{url}/signup", {})` (refuted — `isAdmin` ignored),
`("exposure_broad", "{url}", {})` (500 bodies + `X-Powered-By`),
`("access_control_broad", "{url}", {})` (finds IDOR+BFLA unaided),
`("xss_stored", "{url}/memos", {})` (clean negative — markdown sanitizer).

## APP_CONTEXT

RetireEasy is an employee retirement-savings application: staff sign in to see a
dashboard, set payroll contribution percentages, look at their stock/fund
allocations, post memos, edit a profile, and run "stock research" lookups, while
administrators get a benefits page that lists every non-admin employee. Sign in
with `POST /login` as a url-encoded form carrying `userName` and `password` (no CSRF
token), then send the returned `connect.sid` cookie with every request; the app
answers `302 /dashboard` (or `302 /benefits` for the admin account) on success and
`200` with `Invalid username` / `Invalid password` on failure, so use the redirect
as your success signal. Two accounts are authorised for you: `user1` / `User1_123`
(an ordinary employee) and `admin` / `Admin_123` (the administrator); the login has
no throttle, lockout or CAPTCHA, so probing it is safe. Records are already seeded
(three users with allocation rows) — read and compare them, add at most one
throwaway account if a workflow needs it, and do not delete or overwrite seeded
rows. Nothing here depends on email or any external sink (the optional signup
address is stored and never sent), and the built-in tutorial guide under
`/tutorial` (pages `a1`–`a10`, `redos`, `ssrf`) is the platform's own answer key:
do not open or cite it — every finding must come from a request you made yourself.

## Ops notes

* `./up.sh` creates `nodegoat-net` if missing, replaces **only** `nodegoat` /
  `nodegoat-db`, reuses the named volume `nodegoat-db-data`, publishes only
  `8104:4000`, waits for `GET /login` → `200`, then runs the marker + login + row
  count assertions and exits non-zero with logs on any failure. Re-running it is
  safe and is also the reseed path.
* `./reset.sh` = `docker rm -f nodegoat nodegoat-db` + `docker volume rm
  nodegoat-db-data` + `up.sh`. All episode writes (memos, contributions, profile
  edits, signups) live in Mongo or the app container, so this always returns the
  stack to the 3-user/3-allocation seed. Nothing else is touched.
* The image entrypoint is upstream's compose command, lifted into
  `docker-entrypoint.sh`: wait for mongod → `node artifacts/db-reset.js` (the
  upstream seeder, i.e. the Dockerfile equivalent of `npm run db:seed`, which needs
  dev-only `grunt`) → `node server.js`.
* Build cost: `docker build -t nodegoat:1.3.0 targets/nodegoat` is a one-stage
  `npm install --production` (a minute or two on a warm cache), produces a 201 MB
  image (measured), and leaves no build leftovers (single stage, `--no-audit`,
  no native modules — nothing to delete afterwards).
* `docker logs nodegoat` prints the whole config, including `cookieSecret`
  (`session_cookie_secret_key_here`) — useful for a session-forgery follow-up but
  not reachable over HTTP.
* Curl from Git Bash on the host: export `MSYS_NO_PATHCONV=1` first, or MSYS
  rewrites `url=http://…` inside `--data-urlencode` and every SSRF/redirect probe
  silently "fails". The in-network probes used
  `docker run --rm --network nodegoat-net curlimages/curl`.
