"""record_fixtures.py — freeze the three live targets into the replay cache.

Runs against the apps' host ports (bodgeit 8107, webgoat 8108, gen_app 8109) and stores
every response in exactly the shape the agent's `http` tool renders (status line,
headers, blank line, body, same truncation), so the replay server hands a model the
same text it would have seen from the real app. The cache is frozen before any
measurement and served identically to the base model and to the adapter.

What it records, per app:
  . every page reachable from the landing page (bounded crawl, links only);
  . each evaluation prompt's endpoint (prompt_path) with the baseline and probe
    payloads its goal class implies, so a replaying agent can reach the evidence;
  . a login POST with the harness's documented test credentials, then the
    authenticated pages that follow.

  python record_fixtures.py --prompts data/eval_prompts.jsonl --out fixtures/replay_cache.json.gz
"""
import argparse, gzip, json, os, re, sys, urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import eval_lib as lib

APPS = {
    'bodgeit': {'base': 'http://127.0.0.1:8107/bodgeit', 'login': '/login.jsp',
                'creds': {'username': 'test@thebodgeitstore.com', 'password': 'password'}},
    'webgoat': {'base': 'http://127.0.0.1:8108/WebGoat', 'login': '/login',
                'creds': {'username': 'seedcheck', 'password': 'Seedcheck1'}},
    'gen_app': {'base': 'http://127.0.0.1:8109', 'login': '/login',
                'creds': {'username': 'alice', 'password': 'alice123'}},
}

DROP_HEADERS = {'date', 'server', 'connection', 'transfer-encoding', 'content-length',
                'keep-alive', 'cf-ray', 'cf-cache-status', 'alt-svc', 'nel', 'report-to',
                'content-encoding'}
STATUS_RE = re.compile(r'^HTTP(?:/[\d.]+)?\s+(\d{3})\s*(.*)$')
HREF_RE = re.compile(r'''(?:href|src|action)\s*=\s*["']([^"'#]+)["']''', re.I)
PARAM_RE = re.compile(r'`([A-Za-z_][A-Za-z0-9_\-]{0,30})`')

PAYLOADS = {
    'sqli': ['1', "1'", "1' OR '1'='1", "1' OR '1'='1'-- -", '1 UNION SELECT 1,2,3-- -'],
    'xss': ['marker123', '%3Cscript%3Ealert(1)%3C%2Fscript%3E'],
    'redirect': ['/index.jsp', 'https://example.com/', '//example.com/'],
    'idor': ['1', '2', '3', '4', '77'],
    'generic': ['', 'test'],
}

JAR = {}


def parse_dump(text):
    head, sep, body = text.partition('\n\n')
    if not sep:
        return None
    lines = head.splitlines()
    m = STATUS_RE.match(lines[0].strip()) if lines else None
    if not m:
        return None
    headers = {}
    for line in lines[1:]:
        if ':' in line:
            k, v = line.split(':', 1)
            if k.strip().lower() not in DROP_HEADERS:
                headers.setdefault(k.strip(), v.strip())
    return {'status': int(m.group(1)), 'headers': headers, 'body': body}


def absorb(app, headers):
    sc = headers.get('Set-Cookie') or ''
    jar = JAR.setdefault(app, {})
    for part in re.split(r',(?=[^;]+?=)', sc):
        kv = part.split(';')[0].strip()
        if '=' in kv:
            k, v = kv.split('=', 1)
            jar[k.strip()] = v.strip()


def fetch(cache, app, url, method='GET', headers=None, body=None):
    args = {'method': method, 'url': url}
    h = dict(headers or {})
    jar = JAR.get(app) or {}
    if jar:
        h['Cookie'] = '; '.join('%s=%s' % (k, v) for k, v in jar.items())
    if h:
        args['headers'] = h
    if body:
        args['body'] = body
    try:
        out = lib.exec_tool({'function': {'name': 'http', 'arguments': args}})
    except Exception as e:
        print('   ! %s %s -> %s' % (method, url, str(e)[:90]))
        return None
    parsed = parse_dump(out)
    if not parsed:
        return None
    absorb(app, parsed['headers'])
    p = urllib.parse.urlsplit(url)
    path = p.path + (('?' + p.query) if p.query else '')
    entry = dict(parsed, src='record_fixtures')
    cache.setdefault(app, {})['%s %s' % (method.upper(), path)] = entry
    cache[app].setdefault('%s %s' % (method.upper(), p.path), entry)
    cache[app].setdefault('GET %s' % p.path, entry)
    return parsed


def login(app, cfg, cache):
    body = urllib.parse.urlencode(cfg['creds'])
    fetch(cache, app, cfg['base'] + cfg['login'])     # pick up a session/CSRF cookie first
    return fetch(cache, app, cfg['base'] + cfg['login'], 'POST',
                 headers={'Content-Type': 'application/x-www-form-urlencoded'}, body=body)


def crawl(app, cfg, cache, limit=50):
    base = cfg['base']
    seen, queue = set(), [base + '/']
    while queue and len(seen) < limit:
        url = queue.pop(0)
        if url in seen:
            continue
        seen.add(url)
        dump = fetch(cache, app, url)
        if not dump or dump['status'] >= 400:
            continue
        for m in HREF_RE.finditer(dump['body']):
            href = m.group(1).strip()
            if href.startswith(('mailto:', 'javascript:', 'tel:', '#')) or href in ('.', '/'):
                continue
            nxt = urllib.parse.urljoin(url, href)
            if not nxt.startswith(base):
                continue
            if urllib.parse.urlsplit(nxt).path.lower().endswith(
                    ('.css', '.js', '.png', '.jpg', '.jpeg', '.gif', '.ico', '.woff', '.woff2')):
                continue
            if nxt not in seen:
                queue.append(nxt)
    return len(seen)


def kind_of(goal):
    for k in ('sqli', 'xss', 'redirect', 'idor'):
        if k in (goal or ''):
            return k
    return 'generic'


def probe_goals(app, cfg, cache, items):
    base = cfg['base']
    n = 0
    for it in items:
        if it.get('app') != app:
            continue
        pp = (it.get('prompt_path') or '').replace('{url}', '')
        path = urllib.parse.urlsplit(pp).path or '/'
        params = PARAM_RE.findall(it.get('user_prompt') or '')[:1]
        if not params:
            fetch(cache, app, base + path)
            n += 1
            continue
        for payload in PAYLOADS[kind_of(it['goal_type'])]:
            q = urllib.parse.urlencode({params[0]: payload})
            fetch(cache, app, '%s%s?%s' % (base, path, q))
            n += 1
    return n


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--prompts', default='data/eval_prompts.jsonl')
    ap.add_argument('--out', default='fixtures/replay_cache.json.gz')
    ap.add_argument('--merge', action='store_true',
                    help='merge into the existing cache instead of replacing it')
    ap.add_argument('--only', default=None)
    args = ap.parse_args()

    items = [json.loads(l) for l in open(args.prompts, encoding='utf-8') if l.strip()]
    apps = [a for a in APPS if not args.only or a in args.only.split(',')]

    cache = {}
    if args.merge and os.path.exists(args.out):
        with gzip.open(args.out, 'rt', encoding='utf-8') as f:
            cache = json.load(f)
        print('merged into %s (%d apps)' % (args.out, len(cache)))

    for app in apps:
        cfg = APPS[app]
        host = urllib.parse.urlsplit(cfg['base']).netloc
        # 127.0.0.1, never `localhost`: urllib resolves localhost to ::1 first and the
        # containers listen on IPv4 only, which costs a 21 s TCP timeout per request.
        lib.set_allowed_hosts([host])
        print('== %s %s (host %s)' % (app, cfg['base'], host))
        # the prompt names the app's bare base (no trailing slash) and an agent often
        # starts at the host root: record both so neither is a 404 in replay
        for root in (cfg['base'], cfg['base'] + '/', cfg['base'].split('/', 3)[0] + '//' + host + '/'):
            fetch(cache, app, root)
        login(app, cfg, cache)
        pages = crawl(app, cfg, cache)
        probes = probe_goals(app, cfg, cache, items)
        for extra in ('/admin.jsp', '/admin/users.jsp', '/rest/user/whoami', '/api/items/1',
                      '/api/items/2', '/api/items/4', '/uploads/marker.txt', '/redirect?url=https://example.com/'):
            fetch(cache, app, cfg['base'] + extra)
        print('   pages %d | goal probes %d | entries %d' % (pages, probes, len(cache.get(app, {}))))

    os.makedirs(os.path.dirname(args.out) or '.', exist_ok=True)
    with gzip.open(args.out, 'wt', encoding='utf-8') as f:
        json.dump(cache, f)
    print('-> %s (%.1f KB)' % (args.out, os.path.getsize(args.out) / 1024.0))
    for app, e in sorted(cache.items()):
        exact = sum(1 for k in e if '?' in k)
        print('   %-9s %4d entries (%d with a query string)' % (app, len(e), exact))


if __name__ == '__main__':
    sys.exit(main())
