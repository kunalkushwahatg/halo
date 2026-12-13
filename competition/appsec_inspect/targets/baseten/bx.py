"""Minimal Baseten sandbox driver for the collection harness.

The management API needs a SHORT-LIVED sandbox token, not the raw API key:
  POST https://api.baseten.co/v1/token {"scopes": ["sandboxes"]}
so every entry point exchanges first and caches in-process.

Usage from a script:
    from bx import token, mgmt, sbx, run
    s = run(sbx('smoke-pygoat'), 'docker info')
"""
import json
import os
import pathlib
import time
import urllib.error
import urllib.request

API = 'https://api.baseten.co'
ENV_FILE = pathlib.Path(os.path.expanduser('~/halo-private/.env.baseten.txt'))
IMG = 'baseten/docker-in-sandbox:latest'

_tok = {'v': None, 'exp': 0}


def api_key():
    key = os.environ.get('BASETEN_API_KEY')
    if key:
        return key.strip()
    for line in ENV_FILE.read_text(encoding='utf-8', errors='replace').splitlines():
        if line.startswith('BASETEN_API_KEY='):
            return line.split('=', 1)[1].strip()
    raise SystemExit('BASETEN_API_KEY not found')


def token():
    """Exchange the API key for a sandbox-scoped access token (valid ~2 h)."""
    if _tok['v'] and time.time() < _tok['exp'] - 60:
        return _tok['v']
    req = urllib.request.Request(
        API + '/v1/token',
        data=json.dumps({'scopes': ['sandboxes']}).encode(),
        headers={'Authorization': 'Bearer ' + api_key(), 'Content-Type': 'application/json'},
        method='POST')
    with urllib.request.urlopen(req, timeout=60) as r:
        d = json.load(r)
    _tok['v'] = d['token']
    _tok['exp'] = time.time() + int(d.get('expires_in') or 7000)
    return _tok['v']


def mgmt():
    from baseten.client import ManagementClient
    return ManagementClient(api_key=token())


def list_sandboxes():
    return mgmt().api.list_sandboxes().items


def find(name):
    for s in list_sandboxes():
        if s.name == name:
            return s
    return None


def create(name, memory=4096, cpu=2, ports=(('sandbox-api', 8080), ('target', 80)),
           image=IMG, create_if_not_exists=True):
    """Create (or reuse) one docker-in-sandbox micro VM."""
    from baseten.client.managementapi import CreateSandboxRequest, SandboxPort
    req = CreateSandboxRequest(
        name=name,
        image=image,
        memory=memory,
        cpu=cpu,
        ports=[SandboxPort(name=n, protocol='HTTP', target=t) for n, t in ports],
        create_if_not_exists=create_if_not_exists,
    )
    return mgmt().api.create_sandbox(request=req)


def delete(name):
    return mgmt().api.delete_sandbox(sandbox_name=name)


def sbx(name):
    """Execution-plane client for a deployed sandbox."""
    from baseten.client import SandboxClient
    s = find(name)
    if s is None:
        raise SystemExit('sandbox %r not found' % name)
    base = str(s.url).rstrip('/')
    return SandboxClient(token=token(), base_url=base)


def run(client, command, timeout=900, wait=True, name=None):
    """Run a shell command inside the sandbox; return (exit_code, stdout+stderr, pid)."""
    from baseten.client.sandboxapi import ProcessRequest
    req = ProcessRequest(command=command, waitForCompletion=wait, timeout=timeout)
    if name:
        req.name = name
    p = client.api.post_process(request=req)
    pid = p.pid or p.name
    if not wait:
        return None, '', pid
    code = p.exitCode if p.exitCode is not None else -1
    out = (p.stdout or '') + (p.stderr or '')
    if not out and pid:
        try:
            lg = client.api.get_process_logs(identifier=pid)
            out = (lg.stdout or '') + (lg.stderr or '')
        except Exception:
            pass
    return code, out, pid


def start(client, command, name, timeout=3600):
    """Start a long-lived background process (a server) inside the sandbox."""
    return run(client, command, timeout=timeout, wait=False, name=name)


def kill(client, pid):
    try:
        return client.api.delete_process_kill(identifier=pid)
    except Exception as e:
        return 'ERR %s' % str(e)[:120]


def server(client, command, name='srv', timeout=7200):
    """Start a long-lived process (a server) without blocking on the HTTP call."""
    return run(client, command, timeout=timeout, wait=False, name=name)


def procs(client):
    """All processes known to the sandbox, newest last (get_process takes no args)."""
    try:
        return client.api.get_process().root or []
    except Exception:
        return []


def poll(client, pid, tail=4000, max_wait=900):
    """Poll until the process with `pid` is terminal; return (status, output)."""
    status, out = None, ''
    deadline = time.time() + max_wait
    while time.time() < deadline:
        for p in procs(client):
            if str(getattr(p, 'pid', '')) == str(pid):
                status = getattr(p, 'status', None)
                out = (p.logs or '') or ((p.stdout or '') + (p.stderr or ''))
                if status in ('succeeded', 'failed', 'exited', 'completed', 'stopped'):
                    return status, out[-tail:]
        time.sleep(5)
    return status, out[-tail:]


def sh(client, command, name=None, timeout=7200, max_wait=900, tail=4000):
    """Fire-and-poll wrapper: safe for commands longer than the HTTP idle limit."""
    _, _, pid = run(client, command, timeout=timeout, wait=False, name=name)
    return poll(client, pid, tail=tail, max_wait=max_wait)
