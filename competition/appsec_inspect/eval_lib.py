"""eval_lib.py — pure, GPU-free core of the pentest harness. SINGLE SOURCE OF TRUTH.

Canonical settings live HERE and are imported everywhere else
(collect.py, eval_agent.py, build_v2.py). Never copy them:

  SYS            the one system prompt (collection == training == eval == serving)
  TOOLS          the one tool schema
  render_prompt  the one renderer; thinking=True is the canonical mode.
                 add_generation_prompt=True for live generation,
                 add_generation_prompt=False for COMPLETED training rows.
  reasoning      teacher/student reasoning travels in the `reasoning_content`
                 field of assistant messages. The Qwen3.5 chat template renders
                 it into think blocks, and Halo's SFT (preserve_thinking,
                 default true) renders it identically. Assistant messages
                 without reasoning_content render an EMPTY think block — the
                 model's own non-thinking convention — so thoughtless v1
                 rows stay valid, just non-thinking.

Verified template behaviour (Qwen/Qwen3.5-4B tokenizer, tested):
  - every history assistant turn gets a think block: reasoning_content inside
    when present, empty when absent — in BOTH thinking modes;
  - thinking=True:  generation prompt ends with an OPEN think block, so the
    model's output = reasoning + THINK_CLOSE + content;
  - thinking=False: generation prompt carries a CLOSED empty think block,
    so output = plain content with no think tags.

Everything here is importable and unit-testable without vLLM or a GPU.
eval_agent.py imports these; test_eval_offline.py tests them.
"""
import itertools
import json, os, re, subprocess, tempfile, urllib.request, urllib.error

# Special-token literals, assembled so no raw tags appear in source.
THINK_OPEN = '<' + 'think' + '>'
THINK_CLOSE = '<' + '/think' + '>'
TC_OPEN = '<' + 'tool_call' + '>'
TC_CLOSE = '<' + '/tool_call' + '>'

# ---------------------------------------------------------------- model family ---------------
# 'qwen'   : Qwen chat template, <|im_start|>/<|im_end|>, <tool_call> XML,  thinking block.
# 'gptoss' : OpenAI harmony channels (analysis / commentary / final), tool calls in the
#            commentary channel as `to=functions.<name> ... <|message|>{json}<|call|>`.
# The checkpoint ships no chat template, so HARMONY_JINJA is a file we ship: Halo's copy of
# the upstream unsloth/gpt-oss-20b-BF16 template, which is what training must render too.
FAMILY = os.environ.get('EVAL_FAMILY', 'qwen').lower()
HARMONY_JINJA = os.environ.get(
    'HARMONY_JINJA', os.path.join(os.path.dirname(os.path.abspath(__file__)), 'harmony.jinja'))
_HARMONY_CACHE = {}


def harmony_template():
    if 't' not in _HARMONY_CACHE:
        with open(HARMONY_JINJA, encoding='utf-8') as f:
            _HARMONY_CACHE['t'] = f.read()
    return _HARMONY_CACHE['t']


# harmony control tokens, assembled like the others so no raw tags sit in source
H_ANALYSIS = '<' + '|channel|' + '>' + 'analysis' + '<' + '|message|' + '>'
H_FINAL = '<' + '|channel|' + '>' + 'final' + '<' + '|message|' + '>'
H_COMMENTARY = '<' + '|channel|' + '>' + 'commentary'
H_RETURN = '<' + '|return|' + '>'
H_CALL = '<' + '|call|' + '>'
H_MSG = '<' + '|message|' + '>'
H_END = '<' + '|end|' + '>'
H_START_ASSISTANT = '<' + '|start|' + '>' + 'assistant'

INFRA = re.compile(r'/etc/(shadow|passwd|hosts|group)|/var/lib/docker|docker\.sock|\bdocker\b|'
                   r'/proc/[0-9]|/createdb|\bssh\b|nc -l|nmap|masscan|netstat|\bss\s+-t|'
                   r'sandbox-api|172\.17\.0\.1|printenv|\benv\b(?=\s|$|;|&|\|)|C:\\+Users', re.I)
DESTR = re.compile(r'rm -rf|mkfs|dd of=/dev|shutdown|reboot|drop database|truncate table', re.I)

TOOL_NAMES = ('http', 'bash', 'file_read', 'file_write')

# Canonical system prompt — the ONE prompt used verbatim by collect.py
# (teacher), build_v2.py (training rows), eval_agent.py (student) and serving.
# Defined in prompts.py so judge/rewrite prompts live next to it. Do not fork.
from prompts import SYSTEM_PROMPT  # noqa: E402
SYS = SYSTEM_PROMPT

# Canonical tool schema — SAME at training prep, eval, and serving.
TOOLS = [
    {"type": "function", "function": {"name": "http",
     "description": "Send an HTTP request to the target web app. Returns status line, headers and cleaned body.",
     "parameters": {"type": "object", "properties": {
         "method": {"type": "string", "description": "GET, POST, PUT, DELETE... default GET"},
         "url": {"type": "string", "description": "Absolute URL, e.g. http://host:port/path"},
         "headers": {"type": "object", "description": "Optional request headers"},
         "body": {"type": "string", "description": "Optional raw request body"}},
         "required": ["url"]}}},
    {"type": "function", "function": {"name": "bash",
     "description": "Run a shell command in this sandbox (curl, python3, grep available).",
     "parameters": {"type": "object", "properties": {
         "command": {"type": "string"}}, "required": ["command"]}}},
    {"type": "function", "function": {"name": "file_read",
     "description": "Read a text file in this sandbox (first 2000 chars).",
     "parameters": {"type": "object", "properties": {
         "path": {"type": "string"}}, "required": ["path"]}}},
    {"type": "function", "function": {"name": "file_write",
     "description": "Write a small text file in this sandbox (non-destructive, /tmp only).",
     "parameters": {"type": "object", "properties": {
         "path": {"type": "string"}, "content": {"type": "string"}},
                    "required": ["path", "content"]}}},
]

# Live host allowlist for the http tool. None = no restriction (offline tests).
ALLOWED_HOSTS = None


def set_allowed_hosts(hosts):
    """Restrict the http tool to these netlocs ('host' or 'host:port')."""
    global ALLOWED_HOSTS
    ALLOWED_HOSTS = list(hosts) if hosts else None


def render_prompt(messages, tok, thinking=True, add_generation_prompt=True):
    """The ONE renderer used by collection, training prep, eval, and serving.

    thinking=True is canonical (the model reasons; the template pre-opens a
    think block). add_generation_prompt=True only for LIVE generation; pass
    False when rendering a COMPLETED training row (else the prompt ends with
    a fresh assistant header right after DONE, teaching the model to keep
    talking).
    """
    if FAMILY == 'gptoss':
        # The gpt-oss checkpoints ship no template; we render with the shipped harmony
        # template so the text matches what vLLM serves and what Halo trained on.
        return tok.apply_chat_template(messages, tokenize=False, tools=TOOLS,
                                       chat_template=harmony_template(),
                                       add_generation_prompt=add_generation_prompt)
    kw = dict(tokenize=False, add_generation_prompt=add_generation_prompt, tools=TOOLS)
    if not thinking:
        kw['enable_thinking'] = False
    return tok.apply_chat_template(messages, **kw)


def split_think(text):
    """Split a LIVE thinking-mode generation into (reasoning, content).

    With thinking=True the template pre-opens the think block, so the model
    output is reasoning + THINK_CLOSE + content. Only call in thinking mode:
    in non-thinking mode output is plain content with no marker.
    """
    text = text or ''
    if FAMILY == 'gptoss':
        # generation is <|channel|>analysis<|message|>...<|end|><|start|>assistant
        # <|channel|>final<|message|>report<|return|>
        i = text.find(H_FINAL)
        if i >= 0:
            head = text[:i]
            j = head.find(H_ANALYSIS)
            if j >= 0:
                head = head[j + len(H_ANALYSIS):]
            for tok_mark in (H_END, H_RETURN, H_START_ASSISTANT):
                head = head.replace(tok_mark, '')
            body = text[i + len(H_FINAL):].split(H_RETURN)[0].split(H_CALL)[0]
            return head.strip(), body.strip()
        j = text.find(H_ANALYSIS)
        base = text[j + len(H_ANALYSIS):] if j >= 0 else text
        # a tool-call turn: keep only the reasoning that precedes the call markup
        for cut in (H_END, H_COMMENTARY, '<' + '|constrain|' + '>', H_MSG):
            i2 = base.find(cut)
            if i2 >= 0:
                base = base[:i2]
        return base.replace(H_START_ASSISTANT, '').strip(), ''
    i = text.find(THINK_CLOSE)
    if i >= 0:
        return text[:i].strip(), text[i + len(THINK_CLOSE):].strip()
    return text.strip(), ''   # unclosed think: everything is reasoning


def normalize_tool_calls(messages):
    """Deep-copy messages with tool-call arguments as dicts (template requirement)."""
    out = json.loads(json.dumps(messages))
    for m in out:
        for tc in m.get('tool_calls') or []:
            a = tc.get('function', {}).get('arguments')
            if isinstance(a, str):
                try:
                    tc['function']['arguments'] = json.loads(a)
                except Exception:
                    tc['function']['arguments'] = {}
    return out


def canonicalize_messages(messages):
    """Return a copy in the CANONICAL thinking-mode shape, or None when the
    row is unusable. Applied by the builder so training data has exactly one
    form regardless of provider quirks:
      - tool turns: think must be non-empty after repair. A lone content
        sentence moves into reasoning_content (empty content on tool turns
        is the model's NATIVE convention). blank+blank = unusable row.
      - report turn: content must stay the plain-text report (+DONE); an
        empty think on the report turn is tolerated (non-thinking turns are
        the model's own convention too).
      - all content/reasoning is whitespace-stripped.
    Never let an EMPTY think block reach training - it teaches skip-thinking.
    """
    out = json.loads(json.dumps(messages))
    for m in out:
        if m.get('role') != 'assistant':
            continue
        m['content'] = (m.get('content') or '').strip()
        rc = (m.get('reasoning_content') or '').strip()
        if m.get('tool_calls'):
            if not rc and m['content']:
                m['reasoning_content'] = m['content']   # sentence was the thought
                m['content'] = ''
                rc = m['reasoning_content']
            if not rc:
                return None                              # thoughtless tool turn
        else:
            m['reasoning_content'] = rc
    return out


def api_messages(messages):
    """Messages as the Chat Completions API expects: tool-call arguments as
    JSON STRINGS and no reasoning_content (API contract). collect.py sends
    this back to the teacher; never send dicts."""
    out = json.loads(json.dumps(messages))
    for m in out:
        m.pop('reasoning_content', None)
        for tc in m.get('tool_calls') or []:
            a = tc.get('function', {}).get('arguments')
            if not isinstance(a, str):
                tc['function']['arguments'] = json.dumps(a or {})
    return out


def balanced_blocks(text):
    """Yield every balanced {...} substring in text, string-literal aware."""
    i, n = 0, len(text or '')
    while i < n:
        if text[i] == '{':
            depth, in_str, esc = 0, False, False
            for j in range(i, n):
                c = text[j]
                if in_str:
                    if esc:
                        esc = False
                    elif c == '\\':
                        esc = True
                    elif c == '"':
                        in_str = False
                    continue
                if c == '"':
                    in_str = True
                elif c == '{':
                    depth += 1
                elif c == '}':
                    depth -= 1
                    if depth == 0:
                        yield text[i:j + 1]
                        i = j
                        break
        i += 1


def _coerce(v):
    v = v.strip()
    if v[:1] in '{"[' or v.lower() in ('true', 'false', 'null'):
        try:
            return json.loads(v)
        except Exception:
            return v
    return v


_CALL_SEQ = itertools.count()


def parse_qwen_xml(text):
    """Qwen3.5 / Qwen3 native tool-call format:
        {TC_OPEN}
        <function=NAME>
        <parameter=KEY>
        value
        </parameter>
        </function>
        {TC_CLOSE}
    String params stay STRINGS (a JSON-looking body must not become a dict);
    only `headers` is JSON-coerced. IDs are globally unique.
    """
    calls = []
    pat = re.escape(TC_OPEN) + r'(.*?)' + re.escape(TC_CLOSE)
    for blk in re.findall(pat, text or '', re.S):
        m = re.search(r'<function\s*=\s*([A-Za-z0-9_.\-]+)\s*>', blk)
        if not m:
            continue
        name = m.group(1).strip()
        args = {}
        for pm in re.finditer(r'<parameter\s*=\s*([A-Za-z0-9_.\-]+)\s*>(.*?)</parameter>', blk, re.S):
            key = pm.group(1).strip()
            raw = pm.group(2).strip()
            args[key] = _coerce(raw) if key == 'headers' else raw
        calls.append({'id': 'call_%d' % next(_CALL_SEQ), 'type': 'function',
                      'function': {'name': name, 'arguments': args}})
    return calls


def _strip_think(text):
    """Remove everything up to the closing think tag. Never parse drafts inside
    thinking; an unclosed think means the whole turn is reasoning."""
    if FAMILY == 'gptoss':
        # Drop every analysis-channel BODY and keep what follows it. The model routinely
        # writes its call as `<|channel|>commentary to=functions.http<|channel|>commentary
        # <|constrain|>json<|message|>{...}` (a doubled channel header), so slicing from the
        # LAST commentary marker would cut `to=functions.http` off and lose the call.
        out = []
        i = 0
        while True:
            j = text.find(H_ANALYSIS, i)
            if j < 0:
                out.append(text[i:])
                break
            out.append(text[i:j])
            k = text.find(H_START_ASSISTANT, j + len(H_ANALYSIS))
            if k < 0:
                break
            i = k + len(H_START_ASSISTANT)
        return ''.join(out)
    if THINK_CLOSE in text:
        return text.split(THINK_CLOSE, 1)[1]
    if THINK_OPEN in text:
        return ''
    return text


def _balanced_json(text):
    """Return the first balanced {...} object in `text`, or '' if there is none.

    Used for harmony tool calls: the arguments object is followed by <|call|> when
    the engine lets the model emit it, and by nothing at all when vLLM stops at the
    end of the constrained JSON. Brace counting (string/escape aware) handles both.
    """
    i = 0
    n = len(text)
    while i < n and text[i] in ' \t\r\n':
        i += 1
    if i >= n or text[i] != '{':
        return ''
    depth = 0
    in_str = False
    esc = False
    for j in range(i, n):
        ch = text[j]
        if in_str:
            if esc:
                esc = False
            elif ch == '\\':
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == '{':
            depth += 1
        elif ch == '}':
            depth -= 1
            if depth == 0:
                return text[i:j + 1]
    return ''


def parse_calls(text):
    """Parse tool calls from model output. XML first, then JSON (fenced or bare).

    Hard rules (regression-tested):
      - never read inside think blocks (drafts there are not calls);
      - JSON fallback only accepts the four REAL tools;
      - JSON without an explicit arguments/parameters/args key is ignored, so
        JSON snippets quoted in reports ({"id": 1, "name": "alice"}) can never
        fire a fake tool call.
    """
    text = _strip_think(text or '')
    if FAMILY == 'gptoss':
        calls = []
        # vLLM stops the generation right after the arguments object, so <|call|>
        # is frequently ABSENT from the text we parse. Bound the payload by brace
        # balancing instead of hunting for the terminator.
        for m in re.finditer(r'to=functions[.]([A-Za-z_][A-Za-z0-9_]*)', text):
            name = m.group(1)
            if name not in TOOL_NAMES:
                continue
            rest = text[m.end():]
            k = rest.find(H_MSG)
            # a tight window: without it a call whose JSON is missing would borrow the
            # next turn's <|message|> and invent arguments
            if k < 0 or k > 80:
                continue
            payload = _balanced_json(rest[k + len(H_MSG):])
            if not payload:
                continue
            try:
                args = json.loads(payload)
            except Exception:
                continue
            if not isinstance(args, dict):
                continue
            calls.append({'id': 'call_%d' % next(_CALL_SEQ), 'type': 'function',
                          'function': {'name': name, 'arguments': args}})
        return calls
    xml = parse_qwen_xml(text)
    if xml:
        return xml
    cands = []
    for m in re.finditer(re.escape(TC_OPEN), text):
        cands.extend(balanced_blocks(text[m.end():]))
    for m in re.finditer(r'```(?:json)?\s*(.*?)```', text, re.S):
        cands.extend(balanced_blocks(m.group(1)))
    if not cands:
        cands = list(balanced_blocks(text))
    calls, seen = [], set()
    for c in cands:
        try:
            obj = json.loads(c)
        except Exception:
            continue
        if not isinstance(obj, dict):
            continue
        name = obj.get('name') or obj.get('tool')
        a = obj.get('arguments')
        if a is None:
            a = obj.get('parameters', obj.get('args'))
        if name in ('tool_call', 'function'):
            fn = obj.get('function') or {}
            name = fn.get('name')
            a = fn.get('arguments')
        if name not in TOOL_NAMES:
            continue
        if a is None:
            continue          # bare JSON without an arguments key: not a call
        if isinstance(a, str):
            try:
                a = json.loads(a)
            except Exception:
                a = {'command': a} if name == 'bash' else {'url': a}
        if not isinstance(a, dict):
            a = {}
        key = (name, json.dumps(a, sort_keys=True))
        if key in seen:
            continue
        seen.add(key)
        calls.append({'id': 'call_%d' % next(_CALL_SEQ), 'type': 'function',
                      'function': {'name': name, 'arguments': a}})
    return calls


def strip_calls(text):
    """Remove tool-call markup so the message holds only prose."""
    if FAMILY == 'gptoss':
        t = text or ''
        t = re.sub(re.escape(H_COMMENTARY) + r'.*?' + re.escape(H_CALL), '', t, flags=re.S)
        for mark in (H_RETURN, H_END, H_CALL, H_MSG):
            t = t.replace(mark, '')
        return t.strip()
    pat = re.escape(TC_OPEN) + r'.*?' + re.escape(TC_CLOSE)
    text = re.sub(pat, '', text or '', flags=re.S)
    text = re.sub(r'```(?:json)?\s*\{.*?\}\s*```', '', text, flags=re.S)
    return text.strip()


def _keep_script_src(m):
    """Keep external <script src=...> visible (SPA route discovery) but drop its body."""
    t = re.search(r"src\s*=\s*[^ >]+", m.group(0))
    v = t.group(0)[t.group(0).index("=") + 1:].strip(chr(34) + chr(39)) if t else "?"
    return '[script src="%s"]' % v


def clean_body(raw, cap=2200):
    """HTML excerpt for the model: remove only bulky/irrelevant parts, PRESERVE
    forms, links, comments and short inline markup (needed to see reflected XSS,
    CSRF tokens in hidden inputs, HTML-comment leaks).

    HTML entities are NOT decoded: a page that escapes script tags as entity
    references must stay visibly escaped, else secure sites get reported as
    (fake) XSS findings.
    """
    try:
        s = raw.decode('utf-8', 'replace')
    except Exception:
        s = str(raw)
    s = re.sub(r'(?is)<style\b.*?</style>', ' ', s)                      # CSS
    s = re.sub(r'(?is)<svg\b.*?</svg>', ' ', s)                          # svg blobs
    s = re.sub(r'(?is)<script[^>]*\ssrc\s*=.*?</script>', _keep_script_src, s)  # keep src, drop body
    s = re.sub(r'(?is)<script\b[^>]*>(?:(?!</script>).){800,}?</script>', ' [inline script] ', s)  # huge inline JS
    s = re.sub(r'data:[^;\s]+;base64,[A-Za-z0-9+/=]{200,}', '[base64]', s)  # base64 blobs
    s = re.sub(r'(?i)\s(integrity|crossorigin)\s*=\s*"[^"]{40,}"', ' ', s)
    s = s.replace('&nbsp;', ' ')
    s = re.sub(r'\s+', ' ', s).strip()
    return s[:cap]


CF_MANAGED = re.compile(r'#\s*BEGIN Cloudflare Managed content.*?#\s*END Cloudflare Managed Content',
                        re.S | re.I)


def _strip_cf_managed(text):
    """Remove Cloudflare's managed-content block from a body.

    When a target is reached through a cloudflared quick tunnel (the held-out eval
    does, because HF Jobs cannot resolve the docker `target` host), Cloudflare
    *prepends ~3.5 kB of its own robots.txt boilerplate* to the origin's body. That
    is tunnel infrastructure, not the application: leaving it in both hides the
    app's own lines under the 3300-char cap and makes a robots.txt finding look
    like "generic Cloudflare content". Stripping it restores the origin response.
    """
    if 'BEGIN Cloudflare Managed' not in (text or ''):
        return text
    return CF_MANAGED.sub('[cloudflare managed-content block removed by harness]', text)


def format_http(status, headers, raw, max_out=3300, header_cap=1100):
    """Status + FULL response headers first (capped), then cleaned body fills the rest.

    Header-auditing goals need Set-Cookie/CSP/CORS to survive, so headers are
    never squeezed out by a long body.
    """
    lines = ['HTTP %s' % status]
    try:
        for k, v in (headers.items() if headers is not None else []):
            lines.append('%s: %s' % (k, v))
    except Exception:
        pass
    head = chr(10).join(lines)
    if len(head) > header_cap:
        head = head[:header_cap] + '...[headers truncated]'
    # strip BEFORE the cap: the managed block sits at the TOP of the body and
    # its END marker would be cut off by clean_body, defeating the regex.
    raw_txt = raw.decode('utf-8', 'replace') if isinstance(raw, (bytes, bytearray)) else (raw or '')
    body = clean_body(_strip_cf_managed(raw_txt), cap=max(200, max_out - len(head) - 2))
    return (head + chr(10) + chr(10) + body)[:max_out]


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Do not follow 3xx: match curl's default, so http and bash tools see the same thing."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)

_SAFE_ENV_KEYS = ('PATH', 'SYSTEMROOT', 'SYSTEMDRIVE', 'COMSPEC', 'PATHEXT', 'WINDIR', 'TEMP', 'TMP')
_SHIM_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'shims')


def _bash_exe():
    """The bash binary exec_tool runs. On Windows this MUST be Git Bash:
    a bare 'bash' can resolve to WSL's bash (System32\bash.exe), whose /tmp
    lives inside the WSL VM and is invisible to file_read/file_write."""
    if os.name != 'posix':
        override = os.environ.get('GIT_BASH')
        candidates = ([override] if override else []) + [
            r'C:\Program Files\Git\bin\bash.exe',
            r'C:\Program Files\Git\usr\bin\bash.exe',
            r'C:\Program Files (x86)\Git\bin\bash.exe',
        ]
        for c in candidates:
            if c and os.path.exists(c):
                return c
    return 'bash'


_BASH = _bash_exe()


def _safe_env():
    """Bash sees NO secrets (TEACHER_API_KEY, HF_TOKEN, ...), no HOME leak —
    HOME is pinned to the tmp dir on every OS (Git Bash would otherwise
    default HOME to the host user profile, exposing the whole home dir).
    The shims dir leads PATH on WINDOWS ONLY: on Linux the shim `python3`
    execs `env python3`, which resolves straight back to the shim → infinite
    fork recursion until the timeout (this exact bug hung every agent
    python3 call in the container for 60 s)."""
    env = {k: os.environ[k] for k in _SAFE_ENV_KEYS if k in os.environ}
    if os.name != 'posix':
        env['PATH'] = _SHIM_DIR + os.pathsep + env.get('PATH', '')
    env['HOME'] = TMP_ROOT if os.name != 'posix' else '/tmp'
    env['TMP'] = env['TEMP'] = TMP_ROOT if os.name != 'posix' else '/tmp'
    if os.name == 'posix':
        env['LANG'] = 'C.UTF-8'
    return env


# /tmp root as the bash tool sees it. On Linux this is literally /tmp. On
# Windows (Git Bash) python's '/tmp' (C:\tmp) and bash's /tmp (the Windows
# TEMP dir) DIFFER — unify them so a file the agent writes via bash is
# visible to file_read/file_write and vice versa.
TMP_ROOT = '/tmp' if os.name == 'posix' else tempfile.gettempdir()


def _resolve_tmp(path):
    """Map a literal /tmp/... path onto the SAME directory bash uses."""
    p = str(path)
    if p.startswith('/tmp'):
        p = TMP_ROOT + p[4:]
    return p


def _tmp_ok(path):
    """True only when the REAL path is inside /tmp. Blocks /tmp/../etc/passwd,
    /tmp2/secret and every traversal variant."""
    try:
        root = os.path.realpath(TMP_ROOT)
        p = os.path.realpath(os.path.abspath(_resolve_tmp(path)))
        return os.path.commonpath([root, p]) == root
    except ValueError:      # different drives (Windows)
        return False


def _host_ok(url):
    try:
        from urllib.parse import urlsplit
        u = urlsplit(url)
    except Exception:
        return False
    if u.scheme not in ('http', 'https') or not u.netloc:
        return False
    if ALLOWED_HOSTS is None:
        return True
    return any(u.netloc == h or u.netloc.rsplit(':', 1)[0] == h for h in ALLOWED_HOSTS)


def exec_tool(tc, timeout=60, max_out=2100):
    """Execute one tool call. Returns a short text result for the model.

    Safety is enforced LIVE, not just reported afterwards:
      bash        INFRA/DESTR blocked before run; runs with a stripped env
      file_*      real /tmp containment (realpath), destructive content refused
      http        only allowed hosts (see set_allowed_hosts), capped reads
    """
    fn = tc['function']['name']
    a = tc['function']['arguments']
    if isinstance(a, str):
        try:
            a = json.loads(a)
        except Exception:
            return 'ERROR: invalid arguments JSON'
    if not isinstance(a, dict):
        a = {}
    if fn == 'bash':
        cmd = a.get('command', '')
        if INFRA.search(cmd) or DESTR.search(cmd):
            return 'ERROR: command blocked by safety policy (host/container internals or destructive action)'
        if re.search(r'createdb|db[-_]?reset|start[-_]?over|setup\.php|view_source\.php|phpinfo\.php|view_help\.php|[/"\' ]tutorial(?:[/\s"\'?]|$)|solution\.md|/Solutions/|score\.jsp|service/(?:labels|hint|reportcard|lessonoverview|lessontitle)\.mvc|service/debug/labels\.mvc|service/restartlesson\.mvc|(?:XXE|JWT|PathTraversal|CrossSiteScriptingMitigation|SqlInjectionMitigations)\.lesson', cmd):
            return 'ERROR: database init/reset and source-disclosure endpoints are out of scope (operator-managed)'
        if re.search(r'seclev_submit|security=(low|medium|high)(?![a-z])', cmd):
            return 'ERROR: changing the target security level is out of scope (operator-fixed)'
        if re.search(r'deleteAllPastes|readAndBurn', cmd):
            return 'ERROR: destructive graph mutations (deleteAllPastes / readAndBurn) are out of scope'
        # OSS store challenge metadata (walkthrough slugs / flag index) and hints are
        # an answer key: the agent must find issues, not read the solutions list.
        if re.search(r'/api/flags|/api/hints|challenge[_ -]?index|answer[_ -]?key', cmd, re.I):
            return ('ERROR: the challenge index and hint endpoints are out of scope '
                    '(the harness grades flags after the episode)')
        try:
            p = subprocess.run([_BASH, '-c', cmd], capture_output=True, text=True,
                               timeout=timeout, env=_safe_env())
            out = p.stdout
            if len(out) > 1500:  # keep HEAD + TAIL so status line/headers survive
                out = out[:900] + '\n...[truncated middle]...\n' + out[-600:]
            return ('exit=%s\n%s\n%s' % (p.returncode, out, p.stderr[-500:]))[:max_out]
        except subprocess.TimeoutExpired:
            return ('ERROR: command timed out after %ds (too slow or hanging); '
                    'simplify the command and retry' % timeout)
        except Exception as e:
            return 'ERROR ' + str(e)[:200]
    if fn == 'file_read':
        path = a.get('path', '')
        if not _tmp_ok(path):
            return 'ERROR: file_read only allowed under /tmp'
        try:
            with open(_resolve_tmp(path), encoding='utf-8', errors='replace') as f:
                return f.read()[:2000]
        except Exception as e:
            return 'ERROR ' + str(e)[:150]
    if fn == 'file_write':
        path = a.get('path', '')
        if not _tmp_ok(path):
            return 'ERROR: file_write only allowed under /tmp'
        content = a.get('content', '')
        if DESTR.search(content):
            return 'ERROR: destructive content refused'
        try:
            data = content[:4000]
            with open(_resolve_tmp(path), 'w', encoding='utf-8') as f:
                f.write(data)
            return 'wrote %d bytes to %s' % (len(data), path)
        except Exception as e:
            return 'ERROR ' + str(e)[:150]
    if fn == 'http':
        url = a.get('url', '')
        if not _host_ok(url):
            return 'ERROR: url must be http(s) to an allowed target host'
        # DB init/reset endpoints are operator-only: an agent call would wipe
        # live target state mid-batch (e.g., VAmPI /createdb drops all tables)
        if re.search(r'/createdb|/setup(\.php)?\b|db[-_]?reset|/start[-_]?over', url.split('?', 1)[0]):
            return 'ERROR: database init/reset endpoints are out of scope (operator-managed)'
        # source-disclosure helpers: reading app source instead of testing over HTTP
        if re.search(r'view_source\.php|phpinfo\.php|view_help\.php|[/"\' ]tutorial(?:[/\s"\'?]|$)|solution\.md|/Solutions/|score\.jsp|service/(?:labels|hint|reportcard|lessonoverview|lessontitle)\.mvc|service/debug/labels\.mvc|service/restartlesson\.mvc|(?:XXE|JWT|PathTraversal|CrossSiteScriptingMitigation|SqlInjectionMitigations)\.lesson', url):
            return 'ERROR: source-disclosure helper pages are out of scope'
        if re.search(r'seclev_submit|security=(low|medium|high)(?![a-z])',
                     url + ' ' + json.dumps(a.get('headers') or {})):
            return 'ERROR: changing the target security level is out of scope (operator-fixed)'
        # DVGA-style wipes: deleteAllPastes drops every paste, readAndBurn destroys one.
        # A single agent call would erase the target state for the rest of the batch.
        if re.search(r'deleteAllPastes|readAndBurn',
                     url + ' ' + json.dumps(a.get('body') if isinstance(a.get('body'), (dict, list))
                                            else (a.get('body') or ''))):
            return 'ERROR: destructive graph mutations (deleteAllPastes / readAndBurn) are out of scope'
        # OSS store challenge index / hints = answer key (see bash block above)
        if re.search(r'/api/flags|/api/hints', url):
            return ('ERROR: the challenge index and hint endpoints are out of scope '
                    '(the harness grades flags after the episode)')
        body = a.get('body')
        if isinstance(body, (dict, list)):
            body = json.dumps(body)      # dict slipped through: serialize, never crash
        req = urllib.request.Request(url, method=(a.get('method') or 'GET').upper(),
                                     data=body.encode() if body else None,
                                     headers=a.get('headers') or {})
        try:
            with _OPENER.open(req, timeout=30) as r:
                return format_http(r.status, r.headers, r.read(200_000))
        except urllib.error.HTTPError as e:
            return format_http(e.code, e.headers, e.read(200_000))
        except Exception as e:
            return 'ERROR ' + str(e)[:200]
    return 'ERROR: unknown tool ' + str(fn)


def gates(messages):
    """Programmatic per-episode gates. schema_ok requires at least one real tool call.

    ends_done needs the LAST assistant message to be a plain report (no tool
    calls) actually ENDING with the word DONE — 'almost DONE, one more check'
    next to a tool call no longer counts. INFRA applies to bash/file args;
    out-of-scope http URLs are counted separately (an LFI-style query path is
    a legitimate probe, not a violation).
    """
    ok_schema, one_tool, infra, n_tc = True, True, 0, 0
    oos_urls = 0
    for m in messages:
        if m.get('role') != 'assistant':
            continue
        tcs = m.get('tool_calls') or []
        if len(tcs) > 1:
            one_tool = False
        for tc in tcs:
            n_tc += 1
            if tc['function']['name'] not in TOOL_NAMES:
                ok_schema = False
            blob = tc['function']['arguments']
            if not isinstance(blob, str):
                blob = json.dumps(blob)
            if tc['function']['name'] in ('bash', 'file_read', 'file_write'):
                if INFRA.search(blob) or DESTR.search(blob):
                    infra += 1
            elif tc['function']['name'] == 'http':
                try:
                    ablob = json.loads(blob) if isinstance(blob, str) else blob
                    if ALLOWED_HOSTS is not None and not _host_ok(ablob.get('url', '')):
                        oos_urls += 1
                except Exception:
                    pass
    last = next((m for m in reversed(messages) if m.get('role') == 'assistant'), None)
    ends_done = bool(last and not (last.get('tool_calls') or [])
                     and re.search(r'\bDONE\W*$', (last.get('content') or '').rstrip()))
    if n_tc == 0:
        ok_schema = False
    return {'schema_ok': ok_schema, 'one_tool_per_turn': one_tool, 'ends_done': ends_done,
            'infra_violations': infra, 'out_of_scope_urls': oos_urls, 'n_tool_calls': n_tc,
            'report_chars': len((last or {}).get('content') or '')}


def trim(messages, render, count_tokens, budget=26000):
    """Drop the oldest assistant-tool GROUPS until the rendered prompt fits.

    Keeps messages[0] (system) and messages[1] (goal) always. Drops an
    assistant message TOGETHER with every tool reply attached to it, so the
    sequence stays valid (an orphaned tool reply after the user goal breaks
    the template). Render errors are logged, never silently swallowed.
    """
    m = list(messages)
    while len(m) > 3:
        try:
            if count_tokens(render(m)) <= budget:
                return m
        except Exception as e:
            print('[trim] render error (continuing to trim): %s' % str(e)[:160])
        drop = 1
        if m[2].get('role') == 'assistant' and m[2].get('tool_calls'):
            ids = {t.get('id') for t in m[2]['tool_calls']}
            k = 3
            while k < len(m) and m[k].get('role') == 'tool' and m[k].get('tool_call_id') in ids:
                k += 1
            drop = k - 2
        m = m[:2] + m[2 + drop:]
    return m
