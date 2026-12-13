"""replay_cache.py — turn recorded evaluation trajectories into a replayable target snapshot.

The judged run must not need the vulnerable apps: the judges' clean checkout has no
Docker and no network to our containers. So the three targets are frozen into a
response cache built from REAL recorded traffic (the http-tool outputs stored in the
suite's trajectory files), and `replay_server.py` serves that snapshot to the agent.

Every entry is what an agent actually saw from the live app: status, headers, body.
A model's request that was never recorded falls back to the same path without its
query string, then to the app's recorded 404. The cache is identical for the base
model and the adapter, so both are scored on the same evidence.

  python replay_cache.py --rows data/suite-gptoss-base-v3.jsonl data/suite-gptoss-sft51r64-v1.jsonl \
      --out fixtures/replay_cache.json.gz
"""
import argparse, gzip, json, os, re, sys

HOST_RE = re.compile(r'^https?://[^/]+', re.I)
# headers that describe the transport or our tunnel, not the application
DROP_HEADERS = {
    'date', 'server', 'connection', 'transfer-encoding', 'content-length',
    'keep-alive', 'cf-ray', 'cf-cache-status', 'cf-request-id', 'age', 'alt-svc',
    'nel', 'report-to', 'vary', 'x-timer',
}
STATUS_RE = re.compile(r'^HTTP(?:/[\d.]+)?\s+(\d{3})\s*(.*)$')


def split_http_output(text):
    """'HTTP 200\\nH: v\\n\\nbody' -> (200, {h: v}, body). None when it is not an http dump."""
    if not text:
        return None
    head, sep, body = text.partition('\n\n')
    lines = head.splitlines()
    if not lines:
        return None
    m = STATUS_RE.match(lines[0].strip())
    if not m:
        return None
    status = int(m.group(1))
    headers = {}
    for line in lines[1:]:
        if ':' not in line:
            continue
        k, v = line.split(':', 1)
        k = k.strip()
        if k.lower() in DROP_HEADERS:
            continue
        headers.setdefault(k, v.strip())
    return status, headers, body


def path_of(url):
    """The URL's path + query, without scheme/host (the replay server is per app)."""
    p = HOST_RE.sub('', (url or '').strip())
    if not p.startswith('/'):
        p = '/' + p
    return p


def norm_key(app, method, path):
    return '%s %s' % (method.upper().strip() or 'GET', path)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--rows', nargs='+', required=True)
    ap.add_argument('--out', default='fixtures/replay_cache.json.gz')
    ap.add_argument('--max-body', type=int, default=12000,
                    help='truncate a recorded body; the http tool already caps what it shows')
    args = ap.parse_args()

    cache = {}          # app -> { 'METHOD /path?query': entry }
    exact, path_only = {}, {}   # ('app','M','path?q') -> entry | ('app','M','path') -> entry
    seen_rows = 0
    for src in args.rows:
        for line in open(src, encoding='utf-8'):
            line = line.strip()
            if not line:
                continue
            row = json.loads(line)
            app = row.get('app')
            msgs = row.get('messages') or []
            if not app:
                continue
            seen_rows += 1
            for i, m in enumerate(msgs):
                if m.get('role') != 'assistant' or not m.get('tool_calls'):
                    continue
                nxt = msgs[i + 1] if i + 1 < len(msgs) else None
                if not nxt or nxt.get('role') != 'tool':
                    continue
                res = split_http_output(nxt.get('content') or '')
                if not res:
                    continue
                status, headers, body = res
                for tc in m['tool_calls'][:1]:
                    fn = tc.get('function') or {}
                    if (fn.get('name') or '') != 'http':
                        continue
                    a = fn.get('arguments')
                    if isinstance(a, str):
                        try:
                            a = json.loads(a)
                        except Exception:
                            continue
                    if not isinstance(a, dict) or not a.get('url'):
                        continue
                    method = (a.get('method') or 'GET').upper()
                    p = path_of(a['url'])
                    entry = {'status': status, 'headers': headers,
                             'body': body[:args.max_body],
                             'src': '%s:%s' % (os.path.basename(src), row.get('goal_type'))}
                    exact.setdefault((app, method, p), entry)
                    bare = p.split('?', 1)[0]
                    path_only.setdefault((app, method, bare), entry)
                    path_only.setdefault((app, 'GET', bare), entry)

    for (app, method, p), entry in exact.items():
        cache.setdefault(app, {})['%s %s' % (method, p)] = entry
    for (app, method, bare), entry in path_only.items():
        cache.setdefault(app, {}).setdefault('%s %s' % (method, bare), entry)

    os.makedirs(os.path.dirname(args.out) or '.', exist_ok=True)
    with gzip.open(args.out, 'wt', encoding='utf-8') as f:
        json.dump(cache, f)

    print('rows read %d' % seen_rows)
    size = os.path.getsize(args.out)
    for app, entries in sorted(cache.items()):
        paths = {k.split(' ', 1)[1].split('?')[0] for k in entries}
        print('  %-9s %4d entries  %3d distinct paths' % (app, len(entries), len(paths)))
    print('-> %s (%.1f KB)' % (args.out, size / 1024.0))


if __name__ == '__main__':
    sys.exit(main())
