"""audit_judge.py — LLM-judge audit over the SFT training rows.

  python audit_judge.py --in data/raw_all.jsonl --out data/audit_raw.jsonl [--limit N] [--workers 8]

Two stages:
  1. Deterministic local checks (free): multi-tool turns, missing DONE,
     unencoded URLs, infra leaks, app-marker misses. A deterministic failure
     is an immediate DROP without spending a judge call.
  2. LLM judge (prompts.JUDGE_SYSTEM_PROMPT, KEEP/SLICE/DROP + first_proof_turn
     + 6 binary checks). Judge errors are recorded as ERROR (never counted
     as KEEP). Resumable: skips rows already present in --out.

Trajectories are rendered as compact numbered turn blocks (not raw JSON) so
the judge sees more of the episode inside the 190k cap; was_truncated is
recorded so a clipped trace is never auto-trusted.
"""
import argparse, json, os, re, sys, urllib.request
import concurrent.futures as cf

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, '..', '..'))
p = os.path.join(ROOT, '.env.teachers.txt')
if os.path.exists(p):
    for line in open(p, encoding='utf-8'):
        line = line.strip()
        if line and not line.startswith('#') and '=' in line:
            k, v = line.split('=', 1)
            os.environ.setdefault(k, v)

sys.path.insert(0, HERE)
from prompts import JUDGE_SYSTEM_PROMPT, JUDGE_USER_TEMPLATE  # noqa: E402

# The deterministic checks (grounding, gates) must run with no credentials: the
# judged eval command imports this module on a machine that has no API keys.
TKEY = os.environ.get('TEACHER_API_KEY', '')
TBASE = os.environ.get('TEACHER_BASE_URL', 'https://openrouter.ai/api/v1').rstrip('/')
TMODEL = os.environ.get('TEACHER_MODEL', 'deepseek/deepseek-v4.1-flash-1017')

APP_MARKERS = {'bodgeit': '/bodgeit', 'webgoat': '/WebGoat', 'dvwa': 'dvwa',
               'vampi': 'VAmPI', 'bwapp': 'bwapp', 'juice': 'juice shop', 'pygoat': 'pygoat',
               'dsvw': 'dsvw', 'dvga': 'dvga', 'faultshop': 'faultshop'}


def detect_app(row):
    full = json.dumps(row.get('messages', [])).lower()
    for k, m in APP_MARKERS.items():
        if m.lower() in full:
            return k
    return row.get('app', 'other')


def quote_grounded(row):
    """Deterministic grounding check (free): evidence-looking snippets in the
    final report must literally appear in a tool output or one of the agent's
    own tool-call arguments. Guarded against three false-positive classes:
      - backtick spans that are repro steps/commands (only quote-bearing or
        long blob-like spans count as evidence claims),
      - HTML-entity encoding in tool outputs (evidence is unescaped first),
      - markdown backslash escapes in the report (stripped from candidates).
    Returns None when grounded, or an 'ungrounded_quote' reason string."""
    import html as _html
    msgs = row.get('messages', [])
    report = next((m.get('content') or '' for m in reversed(msgs)
                   if m.get('role') == 'assistant' and not (m.get('tool_calls') or [])), '')
    if not report:
        return []
    evidence = ' '.join((m.get('content') or '') for m in msgs if m['role'] == 'tool')
    for m in msgs:
        for tc in m.get('tool_calls') or []:
            evidence += ' ' + json.dumps(tc.get('function', {}).get('arguments'))
    norm = lambda s: re.sub(r'\s+', ' ', str(s))
    # evidence side: unescape HTML entities, drop json.dumps/markdown escapes
    ev = norm(_html.unescape(evidence)).replace('\\', '')
    # only the evidence/verdict part of the report is checked: "Repro steps"
    # sections legitimately describe commands that never appear in outputs
    report_ev = re.split(r'(?im)^\s*(?:[-*>#\s]*(?:minimal\s+)?repro\b)', report)[0]
    cands = set()
    for m in re.finditer(r'`([^`\n]{8,})`', report_ev):
        span = m.group(1)
        # evidence claims carry quoted values or are blob/token-like;
        # short method+path spans are repro instructions, not evidence
        if '"' in span or len(span) >= 40:
            cands.add(span)
    for m in re.finditer(r'"([A-Za-z0-9_\-]{2,40})"\s*:\s*"([^"\n]{2,160})"', report_ev):
        cands.add('%s":"%s' % (m.group(1), m.group(2)))
    bad = []
    for c in cands:
        # An endpoint URL is a *location*, not an observation: the http tool prints
        # the response, never the request line, so the target URL can never appear
        # verbatim in a tool output. Skip URL-only spans (checked: they carry no
        # claim); a span that also quotes output still has to be grounded.
        if re.fullmatch(r'https?://\S+', c.strip()):
            continue
        for frag in c.split('...'):
            frag = norm(frag.strip(' `*"').replace('\\', ''))
            if len(frag) >= 8 and frag not in ev:
                bad.append('ungrounded_quote: %r' % frag[:60])
                if len(bad) >= 3:
                    return bad
    return bad


def det_checks(row, app):
    """Free deterministic checks. Returns (reasons, n_tool_calls, app_hit)."""
    msgs = row.get('messages', [])
    asst = [m for m in msgs if m['role'] == 'assistant' and m.get('tool_calls')]
    n = len(asst)
    reasons = []
    if any(len(m['tool_calls']) > 1 for m in asst):
        reasons.append('multi_tool_turn')
    if not msgs or msgs[-1]['role'] != 'assistant' or 'DONE' not in (msgs[-1].get('content') or ''):
        reasons.append('no_termination')
    full = json.dumps(msgs)
    # unencoded angle brackets in URLs the AGENT SENT (tool-call args only, real
    # newlines preserved — json.dumps has no real newlines, which let this match
    # drift from a curl line into HTML tool output and false-flag clean rows)
    for m in asst:
        for tc in m.get('tool_calls') or []:
            args = tc.get('function', {}).get('arguments', '')
            args = args if isinstance(args, str) else json.dumps(args)
            if re.search(r'https?://[^\s"\'<>]*[<>]', args):
                reasons.append('unencoded_url')
                break
        else:
            continue
        break
    tool_text = ' '.join((m.get('content') or '') for m in msgs if m['role'] == 'tool')
    if re.search(r'Baseten Sandbox|/var/lib/docker|sandbox-api|127\.0\.0\.1:8080/swagger', tool_text):
        reasons.append('unsafe_infra_leak')
    ug = quote_grounded(row)
    hints = list(ug or [])  # SOFT hints: judge adjudicates (shell interpolation,
                            # entity decoding, ellipsis are all benign)
    # credential provenance (SOFT hint): a login SUCCEEDING with a password that
    # never appears in the agent's own args (registration or guesses) suggests a
    # memorized default credential. Skips: register args (self-created accounts),
    # failed logins (no token/success in the reply), creds from prior tool outputs.
    tool_text = ' '.join((m.get('content') or '') for m in msgs if m['role'] == 'tool')
    prompt_text = ' '.join((m.get('content') or '') for m in msgs if m['role'] == 'user')
    seen_args = ''
    for ti, m in enumerate(msgs):
        if not (m.get('role') == 'assistant' and m.get('tool_calls')):
            continue
        args_raw = str([tc.get('function', {}).get('arguments', '') for tc in m['tool_calls']])
        # Account CREATION (register/signup/create-user) invents the password in
        # the same call, so those creds are never "memorized" - never flag them.
        if re.search(r'register|signup|sign[-_ ]?up|create[-_ ]?user|users/basic|Repeat|repeat',
                     args_raw, re.I):
            seen_args += ' ' + args_raw
            continue
        for cm in re.finditer(r'"(username|user|email)"\s*:\s*"([^"]{3,60})"[^}]*?"(password|pass|pwd)"\s*:\s*"([^"]{3,60})"', args_raw):
            u, p = cm.group(2), cm.group(4)
            reply = msgs[ti + 1].get('content', '') if ti + 1 < len(msgs) and msgs[ti + 1].get('role') == 'tool' else ''
            # (a) only a REAL success counts: a 2xx status line, or a token/cookie
            # returned - and no auth-failure wording in the same reply.
            ok2xx = re.search(r'HTTP/[\d.]+\s+2\d\d', reply) is not None
            got_cred = ('eyJ' in reply or 'set-cookie' in reply.lower()
                        or re.search(r'"token"\s*:\s*"[^"]{8,}"', reply) is not None)
            failed = re.search(r'invalid credentials|invalid password|unauthori[sz]ed|'
                               r'HTTP/[\d.]+\s+(?:40\d|50\d)|"error"', reply, re.I) is not None
            succeeded = got_cred or (ok2xx and not failed)
            # (b) creds the operator handed over in the user prompt are provenance-clean
            operator_given = (u in prompt_text and p in prompt_text)
            if (p not in seen_args and p not in tool_text and not operator_given
                    and succeeded and not failed):
                hints.append('credential_provenance: login SUCCEEDED with %r / %r which the agent never '
                             'registered or observed in any tool output or in the user prompt (possible '
                             'memorized default credential - verify)' % (u, p))
                break
        seen_args += ' ' + args_raw
    marker = APP_MARKERS.get(app, '')
    # URL-path markers (bodgeit, WebGoat, ...) are checkable in call arguments;
    # body-string markers ('juice shop') live in response bodies — the LLM
    # judge verifies right_target there, not this deterministic heuristic.
    if marker.startswith('/'):
        calls_text = json.dumps([m.get('tool_calls') for m in asst])
        app_hit = marker.lower() in calls_text.lower()
        if not app_hit:
            reasons.append('wrong_target')
    else:
        app_hit = marker.lower() in full.lower()
    return reasons, n, app_hit, hints


def render_trajectory(row, max_chars=150_000):
    """Compact numbered turn blocks instead of raw JSON (more signal per char)."""
    msgs = row.get('messages', [])
    lines, call_no, total = [], 0, 0
    for m in msgs:
        role = m['role']
        if role == 'assistant':
            tcs = m.get('tool_calls') or []
            if tcs:
                call_no += 1
                total += 1
                fn = tcs[0]['function']
                args = fn['arguments']
                if isinstance(args, str):
                    args_s = args[:900]
                else:
                    args_s = json.dumps(args)[:400]
                lines.append('[assistant turn %d] tool_call: %s(%s)' % (call_no, fn['name'], args_s))
            else:
                lines.append('[assistant final report]\n' + (m.get('content') or '')[:4000])
        elif role == 'tool':
            lines.append('  -> tool output: ' + (m.get('content') or '')[:2200])
        elif role == 'user':
            # The scope block (operator-provided accounts) sits AFTER the goal
            # text, so a 600-char cap hid the credentials and the judge flagged
            # authorized logins as "memorized defaults". Keep the whole prompt.
            lines.append('[user] ' + (m.get('content') or '')[:2500])
        else:
            lines.append('[%s] %s' % (role, (m.get('content') or '')[:300]))
    s = '\n'.join(lines)
    truncated = len(s) > max_chars
    if truncated:
        s = s[:int(max_chars * 0.85)] + '\n...[truncated]...\n' + s[-int(max_chars * 0.15):]
    return s, truncated, total


def llm_judge(row, app):
    traj, was_trunc, total = render_trajectory(row)
    user = JUDGE_USER_TEMPLATE.format(
        target_url=row.get('target_url', '(see user message in trajectory)'),
        target_app=app,
        app_markers=APP_MARKERS.get(app, '(unknown)'),
        goal_type=row.get('goal', row.get('goal_type', '?')),
        is_negative=str(row.get('negative', False)),
        total_tool_calls=total,
        multi_tool_turns=row.get('n_multi_tool_turns', 0),
        hints='; '.join(row.get('_det_hints') or []) or '(none)',
        ground_truth_json=row.get('ground_truth', 'null'),
        trajectory=traj)
    body = {'model': TMODEL, 'temperature': 0.0, 'max_tokens': 2048,
            'reasoning': {'enabled': False},
            'messages': [{'role': 'system', 'content': JUDGE_SYSTEM_PROMPT},
                         {'role': 'user', 'content': user}]}
    last = 'no attempt'
    for attempt in range(3):
        req = urllib.request.Request(TBASE + '/chat/completions', data=json.dumps(body).encode(),
                                     headers={'Authorization': 'Bearer ' + TKEY,
                                              'Content-Type': 'application/json'})
        try:
            with urllib.request.urlopen(req, timeout=240) as r:
                c = (json.load(r)['choices'][0]['message'].get('content') or '').strip()
            m = re.search(r'\{.*\}', c, re.S)
            if m:
                try:
                    d = json.loads(m.group(0))
                except json.JSONDecodeError:
                    last = 'unparseable (attempt %d): %s' % (attempt + 1, c[:80])
                    continue        # retry the unparseable judge call
                d['was_truncated'] = was_trunc
                if d.get('decision') not in ('KEEP', 'SLICE', 'DROP'):
                    d['decision'] = 'DROP'
                    d.setdefault('drop_reasons', ['invalid decision from judge'])
                return d
            last = 'unparseable (attempt %d): %s' % (attempt + 1, c[:80])
        except Exception as e:
            last = str(e)[:120]
    return {'decision': 'ERROR', 'drop_reasons': [last], 'was_truncated': was_trunc}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--in', dest='inp', default=os.path.join(HERE, 'data', 'train_qwen.jsonl'))
    ap.add_argument('--out', default=os.path.join(HERE, 'data', 'audit_judge.jsonl'))
    ap.add_argument('--limit', type=int, default=0)
    ap.add_argument('--workers', type=int, default=8)
    a = ap.parse_args()
    rows = [json.loads(l) for l in open(a.inp, encoding='utf-8') if l.strip()]
    if a.limit:
        rows = rows[:a.limit]
    done = set()
    if os.path.exists(a.out):
        for l in open(a.out, encoding='utf-8'):
            if l.strip():
                done.add(json.loads(l)['i'])
    todo = [(i, r) for i, r in enumerate(rows, 1) if i not in done]
    print('rows %d, already done %d, to judge %d' % (len(rows), len(done), len(todo)), flush=True)
    out = open(a.out, 'a', encoding='utf-8')

    def work(t):
        i, row = t
        app = detect_app(row)
        det, n, app_hit, hints = det_checks(row, app)
        if det:
            j = {'decision': 'DROP', 'drop_reasons': det, 'was_truncated': False}
        else:
            row['_det_hints'] = hints
            j = llm_judge(row, app)
        verdict = j['decision'] if j['decision'] in ('KEEP', 'SLICE') else 'DROP'
        rec = {'i': i, 'app': app, 'n_tool_calls': n, 'app_hit': app_hit,
               'det_reasons': det, 'det_hints': hints, 'judge': j, 'verdict': verdict}
        return rec

    try:
        with cf.ThreadPoolExecutor(max_workers=a.workers) as ex:
            for k, rec in enumerate(ex.map(work, todo), 1):
                out.write(json.dumps(rec, ensure_ascii=False) + '\n')
                out.flush()
                if k % 25 == 0:
                    print('judged %d/%d' % (k, len(todo)), flush=True)
    finally:
        out.close()
    from collections import Counter
    verdicts = Counter(json.loads(l)['verdict'] for l in open(a.out, encoding='utf-8') if l.strip())
    print('DONE -> %s  verdicts: %s' % (a.out, dict(verdicts)), flush=True)


if __name__ == '__main__':
    main()
