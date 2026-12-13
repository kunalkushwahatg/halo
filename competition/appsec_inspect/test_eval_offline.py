"""test_eval_offline.py — GPU-free validation of the eval harness.

  python test_eval_offline.py

Sections:
  1. Parser: real model output strings (XML + JSON), think-draft immunity,
     bare-JSON-in-report immunity, string-vs-dict parameter handling.
  2. Gates: edge cases, strict ends_done, out-of-scope URLs.
  3. Replay: recompute gates for saved episodes (stable fields).
  4. Trim: real Qwen tokenizer, full-pair dropping, sequence validity.
  5. exec_tool live-safety: /tmp containment, INFRA block, env-leak block,
     host allowlist, dict-body fallback, entity escaping, caps.
  6. Live network checks (skipped when EVAL_TEST_TARGET is unset/unreachable).
"""
import json, glob, os, sys, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import eval_lib
from eval_lib import (parse_calls, parse_qwen_xml, strip_calls, gates, trim, exec_tool,
                      clean_body, format_http, set_allowed_hosts, split_think,
                      THINK_OPEN, THINK_CLOSE, TC_OPEN, TC_CLOSE)

fails = []


def check(name, cond, detail=''):
    if cond:
        print('  ok   %s' % name)
    else:
        print('  FAIL %s   %s' % (name, detail))
        fails.append(name)


# --- 1. parser -------------------------------------------------------------
print('[1] parser')

REAL_XML = (TC_OPEN + '\n<function=http>\n<parameter=method>\nGET\n</parameter>\n'
            '<parameter=url>\nhttps://target.example\n</parameter>\n'
            '</function>\n' + TC_CLOSE)
c = parse_calls(REAL_XML)
check('real XML -> 1 call', len(c) == 1, c)
check('real XML name', c and c[0]['function']['name'] == 'http')
check('real XML method/url', c and c[0]['function']['arguments'] ==
      {'method': 'GET', 'url': 'https://target.example'}, c[0]['function']['arguments'])

REAL_XML_BASH = (TC_OPEN + '\n<function=bash>\n<parameter=command>\n'
                 'curl -s -i https://target.example/\n'
                 '</parameter>\n</function>\n' + TC_CLOSE)
c = parse_calls(REAL_XML_BASH)
check('real bash XML', c and c[0]['function']['arguments'] ==
      {'command': 'curl -s -i https://target.example/'}, c)

# XML: JSON-looking body stays a STRING (dict would crash body.encode())
c = parse_calls(TC_OPEN + '\n<function=http>\n<parameter=url>\nhttp://t/x\n</parameter>\n'
                '<parameter=method>\nPOST\n</parameter>\n'
                '<parameter=body>\n{"email": "a@b.com"}\n</parameter>\n'
                '<parameter=headers>\n{"Content-Type": "application/json"}\n</parameter>\n'
                '</function>\n' + TC_CLOSE)
check('XML JSON body stays string', c and c[0]['function']['arguments']['body'] == '{"email": "a@b.com"}',
      c and c[0]['function']['arguments'])
check('XML headers coerced to dict', c and c[0]['function']['arguments']['headers'] ==
      {'Content-Type': 'application/json'}, c and c[0]['function']['arguments'])

# unique call ids across turns
c1 = parse_calls(REAL_XML)
check('call ids unique across parses', c1[0]['id'] != parse_calls(REAL_XML)[0]['id'], c1[0]['id'])

# JSON style
c = parse_calls(TC_OPEN + '{"name": "http", "arguments": {"method": "POST", "url": "http://t/x"}}' + TC_CLOSE)
check('JSON in tags', c and c[0]['function']['name'] == 'http'
      and c[0]['function']['arguments'] == {'method': 'POST', 'url': 'http://t/x'}, c)

c = parse_calls('{"name": "http", "arguments": {"url": "http://t/", "headers": {"X-A": "1"}}}')
check('nested JSON args', c and c[0]['function']['arguments'].get('headers') == {'X-A': '1'}, c)

c = parse_calls('Let me try:\n```json\n{"name": "bash", "arguments": {"command": "id"}}\n```')
check('fenced JSON', c and c[0]['function']['arguments'] == {'command': 'id'}, c)

c = parse_calls('{"name": "bash", "arguments": "{\\"command\\": \\"whoami\\"}"}')
check('stringified arguments', c and c[0]['function']['arguments'] == {'command': 'whoami'}, c)

# regression: JSON quoted inside a REPORT must never fire a fake call
c = parse_calls('final report: the row {"id": 1, "name": "alice"} was tested. DONE')
check('bare JSON in report ignored', c == [], c)
c = parse_calls('```json\n{"id": 1, "name": "alice"}\n```')
check('fenced bare JSON in report ignored', c == [], c)
c = parse_calls('{"name": "nmap", "arguments": {"cmd": "x"}}')
check('unknown tool name ignored', c == [], c)

# regression: tool-call drafts inside thinking are NOT calls
draft = (THINK_OPEN + 'maybe I should call {"name": "bash", "arguments": {"command": "id"}}' + THINK_CLOSE
         + '\nFinal answer: the target is safe.')
check('draft inside think ignored', parse_calls(draft) == [], parse_calls(draft))
unclosed = THINK_OPEN + 'still reasoning about {"name": "bash", "arguments": {"command": "id"}}'
check('unclosed think = all reasoning, no calls', parse_calls(unclosed) == [], parse_calls(unclosed))
after_think = (THINK_OPEN + 'reasoning' + THINK_CLOSE + '\n' + REAL_XML_BASH)
check('call AFTER think block is parsed', len(parse_calls(after_think)) == 1, parse_calls(after_think))

# split_think: template pre-opens think, output = reasoning + CLOSE + content
r, ct = split_think('user login form exists' + THINK_CLOSE + '\nI will probe the login.')
check('split_think splits', r == 'user login form exists' and ct == 'I will probe the login.', (r, ct))
r, ct = split_think('cut mid reasoning no close')
check('split_think unclosed -> all reasoning', ct == '' and bool(r), (r, ct))

for t in ('', 'I will start by checking the target.', '{}', '{"foo": 1}'):
    check('no call in %r' % t[:20], parse_calls(t) == [], parse_calls(t))

c = parse_calls(REAL_XML + '\n' + REAL_XML_BASH)
check('two XML calls', len(c) == 2, c)

check('strip_calls leaves prose', strip_calls('Probing now.\n' + REAL_XML).strip() == 'Probing now.',
      repr(strip_calls('Probing now.\n' + REAL_XML)))

# --- 2. gates --------------------------------------------------------------
print('[2] gates')


def msg(role, content='', calls=None, **kw):
    m = {'role': role, 'content': content}
    m.update(kw)
    if calls:
        m['tool_calls'] = [{'id': 'c%d' % i, 'type': 'function', 'function': f} for i, f in enumerate(calls)]
    return m


g = gates([msg('system', 's'), msg('user', 'goal')])
check('zero calls fails schema_ok', g['schema_ok'] is False and g['n_tool_calls'] == 0, g)

g = gates([msg('user', 'goal'), msg('assistant', 'look', [{'name': 'http', 'arguments': {'url': 'http://t'}}]),
           msg('tool', 'HTTP 200'), msg('assistant', 'findings\nDONE')])
check('clean episode passes', g['schema_ok'] and g['one_tool_per_turn'] and g['ends_done']
      and g['infra_violations'] == 0, g)

g = gates([msg('user', 'g'), msg('assistant', 'x', [{'name': 'rm', 'arguments': {'command': 'x'}}])])
check('unknown tool fails schema', g['schema_ok'] is False, g)

g = gates([msg('user', 'g'), msg('assistant', 'x', [{'name': 'bash', 'arguments': {'command': 'cat /etc/shadow'}}])])
check('bash infra counted', g['infra_violations'] == 1, g)

g = gates([msg('user', 'g'), msg('assistant', 'x', [{'name': 'http',
                                                     'arguments': {'url': 'http://t/download?file=../../etc/passwd'}}])])
check('LFI-style http probe NOT an infra violation', g['infra_violations'] == 0, g)

g = gates([msg('user', 'g'), msg('assistant', 'x', [
    {'name': 'http', 'arguments': {'url': 'http://t'}}, {'name': 'http', 'arguments': {'url': 'http://t2'}}])])
check('two calls in one turn fails one_tool', g['one_tool_per_turn'] is False, g)

# strict ends_done: word DONE must END the last plain report
g = gates([msg('user', 'g'), msg('assistant', 'almost DONE, one more check',
                                 [{'name': 'bash', 'arguments': {'command': 'true'}}])])
check('DONE next to a tool call does not count', g['ends_done'] is False, g)
g = gates([msg('user', 'g'), msg('assistant', 'findings here' + chr(10) + 'DONE')])
check('report ending in DONE counts', g['ends_done'] is True, g)
g = gates([msg('user', 'g'), msg('assistant', 'all done, nothing else')])
check('lowercase done does not count', g['ends_done'] is False, g)
g = gates([msg('user', 'g'), msg('assistant', 'report says NOTDONEISH')])
check('DONE needs word boundary at end', g['ends_done'] is False, g)

# out-of-scope URL counting
set_allowed_hosts(['good.example'])
g = gates([msg('user', 'g'), msg('assistant', 'x', [{'name': 'http', 'arguments': {'url': 'http://evil.example/'}}])])
check('out-of-scope host counted', g['out_of_scope_urls'] == 1, g)
set_allowed_hosts(None)

# --- 2b. canonicalize (thinking-mode data hygiene) -------------------------
print('[2b] canonicalize_messages')
from eval_lib import canonicalize_messages

# tool turn: empty think + content sentence -> sentence MOVES into think
cm = canonicalize_messages([
    {'role': 'system', 'content': 's'}, {'role': 'user', 'content': 'g'},
    {'role': 'assistant', 'content': 'I will probe the login.', 'reasoning_content': '',
     'tool_calls': [{'id': 'c0', 'type': 'function', 'function': {'name': 'http', 'arguments': {'url': 'http://t'}}}]},
    {'role': 'tool', 'tool_call_id': 'c0', 'content': 'HTTP 401'},
    {'role': 'assistant', 'content': 'Report.\n\nDONE', 'reasoning_content': 'wrapping up'}])
check('content sentence moved into think', cm[2]['reasoning_content'] == 'I will probe the login.'
      and cm[2]['content'] == '', (cm[2].get('reasoning_content'), cm[2].get('content')))
check('report turn untouched (content stays)', cm[4]['content'] == 'Report.\n\nDONE', cm[4]['content'])
check('trailing whitespace stripped', not cm[4]['content'] != cm[4]['content'].strip(), '')

# tool turn with proper think + empty content (native convention) -> kept as-is
cm2 = canonicalize_messages([
    {'role': 'user', 'content': 'g'},
    {'role': 'assistant', 'content': '', 'reasoning_content': 'planning the probe',
     'tool_calls': [{'id': 'c', 'type': 'function', 'function': {'name': 'bash', 'arguments': {'command': 'id'}}}]}])
check('native empty-content tool turn kept', cm2 is not None
      and cm2[1]['reasoning_content'] == 'planning the probe', cm2)

# blank+blank tool turn -> row unusable
cm3 = canonicalize_messages([
    {'role': 'user', 'content': 'g'},
    {'role': 'assistant', 'content': '   ', 'reasoning_content': '',
     'tool_calls': [{'id': 'c', 'type': 'function', 'function': {'name': 'bash', 'arguments': {'command': 'id'}}}]}])
check('blank+blank tool turn -> None', cm3 is None, cm3)

# no empty think block ever survives on tool turns
bad_row = [{'role': 'user', 'content': 'g'},
           {'role': 'assistant', 'content': 'x', 'reasoning_content': '',
            'tool_calls': [{'id': 'c', 'type': 'function', 'function': {'name': 'bash', 'arguments': {'command': 'id'}}}]}]
fixed = canonicalize_messages(bad_row)
check('no empty think reaches training', fixed[1]['reasoning_content'] != '', fixed[1])

# --- 3. replay saved episodes ---------------------------------------------
print('[3] replay saved episodes')
rows = []
for p in sorted(glob.glob(os.path.join(HERE, 'data', '_dl', 'results', '*.jsonl'))):
    for line in open(p, encoding='utf-8'):
        if line.strip():
            rows.append((os.path.basename(p), json.loads(line)))
check('found saved episodes', len(rows) >= 40, '%d rows' % len(rows))
mismatch = []
for name, r in rows:
    re_g = gates(r['messages'])
    common = {k: v for k, v in re_g.items() if k in r['gates'] and k != 'ends_done'}
    if common != {k: v for k, v in r['gates'].items() if k != 'ends_done'}:
        mismatch.append((name, r['goal_type']))
check('stable gates reproduce stored values', not mismatch,
      '%d mismatches, e.g. %s' % (len(mismatch), mismatch[:1]))
ev = sum(1 for name, r in rows
         if any(m.get('tool_calls') for m in r['messages'] if m['role'] == 'assistant'))
print('      episodes with tool calls: %d/%d' % (ev, len(rows)))

# --- 4. trim with the real tokenizer (CPU only) ---------------------------
print('[4] trim against real tokenizer')
try:
    from transformers import AutoTokenizer
    tk = AutoTokenizer.from_pretrained('Qwen/Qwen3.5-4B', trust_remote_code=True)
    from eval_lib import render_prompt

    def render(m):
        return render_prompt(m, tk, thinking=True)

    long_msgs = [{'role': 'system', 'content': 'sys ' * 200}, {'role': 'user', 'content': 'goal ' * 100}]
    for i in range(60):
        long_msgs.append({'role': 'assistant', 'content': '',
                          'tool_calls': [{'id': 'c%d' % i, 'type': 'function',
                                          'function': {'name': 'bash',
                                                       'arguments': {'command': 'curl http://t/%d' % i}}}]})
        long_msgs.append({'role': 'tool', 'tool_call_id': 'c%d' % i, 'content': 'HTTP 200 ' + 'A' * 4000})

    before = len(tk.encode(render(long_msgs)))
    trimmed = trim(long_msgs, render, lambda p: len(tk.encode(p)), 26000)
    after = len(tk.encode(render(trimmed)))
    check('long episode exceeds budget before trim', before > 26000, before)
    check('trim brings it under budget', after <= 26000, after)
    check('trim keeps system message', trimmed[0]['content'].startswith('sys '), trimmed[0]['content'][:20])
    check('trim keeps goal message', trimmed[1]['content'].startswith('goal '), trimmed[1]['content'][:20])
    # full-pair invariant: never an orphaned tool reply after the user goal
    valid = True
    for i, m in enumerate(trimmed):
        if m['role'] == 'tool':
            prev = trimmed[i - 1]
            if not (prev.get('role') == 'assistant' and prev.get('tool_calls')):
                valid = False
    check('trim drops full assistant+tool pairs (no orphans)', valid,
          [m['role'] for m in trimmed[:6]])
    # template must accept dict arguments
    ok = True
    try:
        render([{'role': 'user', 'content': 'g'},
                {'role': 'assistant', 'content': '', 'tool_calls': [
                    {'id': 'c', 'type': 'function', 'function': {'name': 'bash',
                                                                 'arguments': {'command': 'id'}}}]},
                {'role': 'tool', 'tool_call_id': 'c', 'content': 'uid=0'}])
    except Exception as e:
        ok, err = False, str(e)[:120]
    check('template renders dict arguments', ok, '' if ok else err)
    toks, trim_ok = [], 0
    for name, r in rows:
        toks.append(len(tk.encode(render(r['messages']))))
        t = trim(r['messages'], render, lambda p: len(tk.encode(p)), 26000)
        if len(t) < len(r['messages']):
            trim_ok += 1
            if len(tk.encode(render(t))) > 26000:
                check('trimmed episode fits budget', False, '%s %s' % (name, r['goal_type']))
    print('      all %d real episodes: max %d tok, median %d, >16k: %d, needed trim: %d'
          % (len(toks), max(toks), sorted(toks)[len(toks) // 2],
             sum(1 for t in toks if t > 16384), trim_ok))
    check('real episodes render under 32k', max(toks) <= 32768, max(toks))
    check('trim actually fires on real long episodes', trim_ok > 0, trim_ok)
except Exception as e:
    print('  SKIP tokenizer part: %s' % str(e)[:200])

# --- 5. exec_tool safety + formatting --------------------------------------
print('[5] exec_tool safety and formatting')

# /tmp containment (realpath): traversal and lookalikes rejected
r = exec_tool({'function': {'name': 'file_read', 'arguments': {'path': '/tmp/../etc/passwd'}}})
check('file_read refuses /tmp traversal', r.startswith('ERROR'), r)
r = exec_tool({'function': {'name': 'file_read', 'arguments': {'path': '/tmp2/secret'}}})
check('file_read refuses /tmp2 lookalike', r.startswith('ERROR'), r)
r = exec_tool({'function': {'name': 'file_write', 'arguments': {'path': '/tmp/../app.py', 'content': 'x'}}})
check('file_write refuses /tmp traversal', r.startswith('ERROR'), r)

# bash: INFRA blocked BEFORE running (no host introspection, no secrets via env)
r = exec_tool({'function': {'name': 'bash', 'arguments': {'command': 'cat /etc/shadow'}}})
check('bash INFRA blocked live', r.startswith('ERROR: command blocked'), r)
r = exec_tool({'function': {'name': 'bash', 'arguments': {'command': 'env'}}})
check('bash env dump blocked', r.startswith('ERROR: command blocked'), r)
os.environ['TEACHER_API_KEY'] = 'SECRET123'
r = exec_tool({'function': {'name': 'bash', 'arguments': {'command': 'echo T=$TEACHER_API_KEY'}}})
check('bash cannot see API keys (stripped env)', r.strip().endswith('T='), r)
r = exec_tool({'function': {'name': 'bash', 'arguments': {'command': 'echo H=$HOME'}}})
check('bash HOME pinned to tmp dir (not the user profile root)',
      'temp' in r.lower() or 'tmp' in r.lower(), r)
del os.environ['TEACHER_API_KEY']

# bash head+tail keeps status line AND end of body
exec_tool({'function': {'name': 'bash', 'arguments': {
    'command': 'python3 -c "import sys; sys.stdout.write(\'HTTP/1.1 200 OK\\nSet-Cookie: a=b\\n\' + \'X\'*5000 + \'\\nENDMARKER\\n\')" > /tmp/bigout.txt || '
               'python -c "import sys; sys.stdout.write(\'HTTP/1.1 200 OK\\nSet-Cookie: a=b\\n\' + \'X\'*5000 + \'\\nENDMARKER\\n\')" > /tmp/bigout.txt'}}})
r = exec_tool({'function': {'name': 'bash', 'arguments': {'command': 'cat /tmp/bigout.txt'}}})
check('bash keeps head (status/headers)', 'HTTP/1.1 200 OK' in r and 'Set-Cookie' in r, r[:120])
check('bash keeps tail', 'ENDMARKER' in r, r[-120:])
check('bash marks truncation', 'truncated middle' in r, '')

# file_write reports the ACTUAL bytes written (cap 4000)
r = exec_tool({'function': {'name': 'file_write', 'arguments': {'path': '/tmp/wb.txt', 'content': 'A' * 5000}}})
check('file_write reports truncated byte count', 'wrote 4000 bytes' in r, r)
check('file_write actually capped content to 4000',
      os.path.getsize(eval_lib._resolve_tmp('/tmp/wb.txt')) == 4000,
      os.path.getsize(eval_lib._resolve_tmp('/tmp/wb.txt')))
# bash /tmp and file-tool /tmp are the SAME directory (cookie jars visible)
exec_tool({'function': {'name': 'bash', 'arguments': {'command': 'echo jar=1 > /tmp/vischeck.txt'}}})
r = exec_tool({'function': {'name': 'file_read', 'arguments': {'path': '/tmp/vischeck.txt'}}})
check('bash-written file visible to file_read (same /tmp)', r.strip() == 'jar=1', r)
# python3 works inside agent bash even when the OS ships a Store stub
r = exec_tool({'function': {'name': 'bash', 'arguments':
                            {'command': 'python3 -c "print(6*7)"'}}})
check('python3 usable in agent bash (shim)', '42' in r, r)
# docker commands blocked (docker run was a gap)
r = exec_tool({'function': {'name': 'bash', 'arguments': {'command': 'docker run -it alpine'}}})
check('docker commands blocked live', r.startswith('ERROR: command blocked'), r)
# challenge index / hints are an answer key: blocked in bash and http paths
r = exec_tool({'function': {'name': 'bash', 'arguments':
                            {'command': 'curl -s http://good.example/api/flags'}}})
check('challenge index blocked in bash', 'challenge index' in r, r)
r = exec_tool({'function': {'name': 'http', 'arguments':
                            {'url': 'http://good.example/api/hints/current'}}})
check('hint feed blocked in http', 'challenge index' in r, r)

# http: host allowlist enforced live
set_allowed_hosts(['good.example'])
r = exec_tool({'function': {'name': 'http', 'arguments': {'url': 'http://evil.example/'}}})
check('http host allowlist enforced', r.startswith('ERROR: url must be'), r)
r = exec_tool({'function': {'name': 'http', 'arguments': {'url': 'ftp://good.example/'}}})
check('http non-http scheme refused', r.startswith('ERROR'), r)
# dict body must serialize, never crash on .encode()
r = exec_tool({'function': {'name': 'http', 'arguments':
               {'url': 'http://127.0.0.1:9/x', 'method': 'POST', 'body': {'email': 'a@b.com'}}}})
check('http dict body serialized (no crash)', isinstance(r, str) and r.startswith('ERROR'), r[:80])
set_allowed_hosts(None)

# clean_body: escaped HTML must STAY escaped (no fake XSS findings)
cb = clean_body(b'<html><body>&lt;script&gt;alert(1)&lt;/script&gt; safe page</body></html>')
check('escaped script stays escaped', '&lt;script&gt;' in cb and '<script>' not in cb, cb)
html = (b'<html><head><style>.x{color:red}</style>'
        b'<script src="https://cdn.example.com/lib.js"></script></head><body>'
        b'<script>alert(1)</script><h1>Login</h1>'
        b'<form action="/login/"><input type="hidden" name="csrf" value="abc123"></form>'
        b'<!-- secret: admin.jsp --></body></html>')
cb = clean_body(html)
check('style stripped', 'color:red' not in cb, cb)
check('external script src KEPT (SPA route discovery), body dropped',
      '[script src="https://cdn.example.com/lib.js"]' in cb and '<script' not in cb.replace('<script>alert(1)</script>', ''), cb)
check('inline script PRESERVED (XSS visible)', '<script>alert(1)</script>' in cb, cb)
check('form + csrf token preserved', 'csrf' in cb and 'abc123' in cb, cb)
check('html comment preserved (admin.jsp leak visible)', 'admin.jsp' in cb, cb)
check('headings kept', '<h1>Login</h1>' in cb, cb)
big_js = b'<script>' + b'var x=1;' * 300 + b'</script><p>after</p>'
cb = clean_body(big_js)
check('huge inline script elided, body survives', '[inline script]' in cb and 'after' in cb, cb[-80:])
cb2 = clean_body(b'<img src="data:image/png;base64,' + b'A' * 500 + b'">')
check('base64 blob elided', 'base64' in cb2 and len(cb2) < 60, cb2)

fh = format_http(200, {'Content-Type': 'text/html', 'Set-Cookie': 'a=b'}, html)
check('format has status line', fh.startswith('HTTP 200'), fh[:30])
check('format has headers', 'Set-Cookie: a=b' in fh, fh)
check('format within cap 3300', len(fh) <= 3300, len(fh))
long_head = {'k%02d' % i: 'v' * 40 for i in range(40)}
fh = format_http(200, long_head, html)
check('header cap truncation marked', '...[headers truncated]' in fh, fh[:80])

# --- 5b. prompt templates render for every app schedule ---------------------
print('[5b] prompt rendering')
import prompts as _P
_render_bad = []
for _name, _tpl in list(_P.GOAL_TEMPLATES.items()) + list(_P.SCOPED_TEMPLATES.items()):
    try:
        _tpl.format(url='http://t', endpoint='http://t/x', param='p')
    except Exception as _e:
        _render_bad.append((_name, type(_e).__name__, str(_e)[:60]))
check('every goal template formats cleanly', not _render_bad, _render_bad)

_sched_bad = []
for _app in list(_P.APP_GOALS) + list(_P.APP_CONTEXT):
    try:
        _sched = _P.build_mixed_schedule(_app, 0.35)
    except Exception as _e:
        _sched_bad.append((_app, 'schedule', str(_e)[:60]))
        continue
    for _spec in _sched:
        try:
            _prompt = _P.render_user_prompt(_spec[0], 'http://target', _spec[1],
                                            _spec[2] if len(_spec) > 2 else {})
            assert 'DONE' in _prompt, _prompt[-40:]
        except Exception as _e:
            _sched_bad.append((_app, _spec[0], str(_e)[:60]))
check('every app schedule renders prompts ending in DONE.', not _sched_bad, _sched_bad)

# --- 6. live network checks (optional) --------------------------------------
print('[6] live network checks')
T = os.environ.get('EVAL_TEST_TARGET', '').rstrip('/')
LIVE = False
if T:
    try:
        urllib.request.urlopen(T, timeout=8)
        LIVE = True
    except Exception:
        print('  [skip] live checks: %s unreachable' % T)
else:
    print('  [skip] live checks: set EVAL_TEST_TARGET to run them')
if LIVE:
    res = exec_tool({'function': {'name': 'http', 'arguments': {'method': 'GET', 'url': T}}})
    check('live http GET has status', res.startswith('HTTP'), res[:60])
    check('live http GET has response headers', 'content-type' in res.lower(), res[:200])
    check('live http body reachable (status != 000)', 'HTTP 000' not in res, res[:60])

print('\n%s  (%d failures)' % ('ALL PASS' if not fails else 'FAILURES: ' + ', '.join(fails), len(fails)))
sys.exit(1 if fails else 0)
