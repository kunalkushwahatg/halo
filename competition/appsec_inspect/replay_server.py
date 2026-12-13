"""replay_server.py — serve the frozen target snapshot so an eval runs with no Docker.

The judges run `run_eval.sh` on a clean checkout: they have the container image, a GPU
and public model downloads, but not our three vulnerable apps. This server stands in
for them, from the responses `record_fixtures.py` captured off the real apps.

Lookup order for a request (per app):
  1. the exact `METHOD /path?query` (so a probe with its payload gets the real answer);
  2. `METHOD /path` (the same page without the parameter);
  3. `GET /path`;
  4. the recorded 404, else a plain 404.
A miss is logged, so a run can report how much of its traffic the snapshot covered.

  python replay_server.py --cache fixtures/replay_cache.json.gz --ports 18107,18108,18109
"""
import argparse, gzip, json, os, sys, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

CACHE = {}
MISSES = []
MISS_LOG = None


def lookup(app, method, path):
    entries = CACHE.get(app) or {}
    bare = path.split('?', 1)[0]
    variants = [path, bare]
    for base in (path, bare):
        variants.append(base.rstrip('/') or '/')
        variants.append(base if base.endswith('/') else base + '/')
    for key in (['%s %s' % (method, v) for v in variants]
                + ['GET %s' % v for v in variants]
                + ['POST %s' % v for v in variants]):
        e = entries.get(key)
        if e:
            return e
    return None


DEFAULT_404 = {'status': 404,
               'headers': {'Content-Type': 'text/html;charset=utf-8'},
               'body': '<html><body><h1>404 Not Found</h1></body></html>'}


class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'
    app = None

    def log_message(self, fmt, *a):     # keep the job log readable
        pass

    def _serve(self, method):
        path = self.path
        if not path.startswith('/'):
            path = '/' + path
        # consume a body when the client sent one, so keep-alive stays in sync
        length = int(self.headers.get('Content-Length') or 0)
        if length:
            self.rfile.read(min(length, 1 << 20))
        entry = lookup(self.app, method, path)
        if entry is None:
            MISSES.append('%s %s %s' % (self.app, method, path))
            if MISS_LOG:
                MISS_LOG.write('%s %s %s\n' % (self.app, method, path))
                MISS_LOG.flush()
            entry = (CACHE.get(self.app) or {}).get('GET /404') or DEFAULT_404
        body = (entry.get('body') or '').encode('utf-8', 'replace')
        self.send_response(entry.get('status') or 200)
        for k, v in (entry.get('headers') or {}).items():
            if k.lower() in ('content-length', 'transfer-encoding', 'connection'):
                continue
            self.send_header(k, v)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        if method != 'HEAD':
            self.wfile.write(body)

    def do_GET(self):
        self._serve('GET')

    def do_POST(self):
        self._serve('POST')

    def do_PUT(self):
        self._serve('PUT')

    def do_DELETE(self):
        self._serve('DELETE')

    def do_HEAD(self):
        self._serve('HEAD')

    def do_OPTIONS(self):
        self._serve('OPTIONS')


def main():
    global CACHE, MISS_LOG
    ap = argparse.ArgumentParser()
    ap.add_argument('--cache', default='fixtures/replay_cache.json.gz')
    ap.add_argument('--ports', default='18107,18108,18109')
    ap.add_argument('--apps', default='bodgeit,webgoat,gen_app')
    ap.add_argument('--miss-log', default=None)
    args = ap.parse_args()

    with gzip.open(args.cache, 'rt', encoding='utf-8') as f:
        CACHE = json.load(f)
    if args.miss_log:
        os.makedirs(os.path.dirname(args.miss_log) or '.', exist_ok=True)
        MISS_LOG = open(args.miss_log, 'a', encoding='utf-8')

    apps = args.apps.split(',')
    ports = [int(p) for p in args.ports.split(',')]
    if len(ports) < len(apps):
        print('need one port per app', flush=True)
        return 2

    servers = []
    for app, port in zip(apps, ports):
        if app not in CACHE:
            print('[replay] no cache for %s, serving 404 only' % app, flush=True)
        handler = type('H_%s' % app, (Handler,), {'app': app})
        srv = ThreadingHTTPServer(('127.0.0.1', port), handler)
        srv.daemon_threads = True
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        servers.append(srv)
        n = len(CACHE.get(app) or {})
        print('[replay] %-9s 127.0.0.1:%d  %d recorded responses' % (app, port, n), flush=True)
    print('[replay] ready', flush=True)
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == '__main__':
    sys.exit(main())
