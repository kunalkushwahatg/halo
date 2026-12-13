"""collect.py — teacher-generated pentest episodes against a live target.

Env: TARGET, TEACHER_API_KEY, TEACHER_MODEL, WORKER_ID, OUT, N_EPISODES, SEED,
     APP (row tag), MARKER (preflight body marker)

Writes raw episodes {messages, prompt, app, goal} to OUT. Quality contract:
  - the CANONICAL SYS prompt and TOOLS come from eval_lib (never forked here);
  - teacher reasoning is captured into `reasoning_content` of assistant turns;
  - episodes that hit the length cap, lack a DONE report, or contain a blank
    reasoning turn are DISCARDED here (eval keeps its failures; collection
    must not save them);
  - messages sent back to the API always have tool-call arguments as JSON
    STRINGS (api_messages) — the internal copy keeps dicts for exec/render.
"""

import os as _os, sys as _sys
# the harness lives at the package root; scripts here run from anywhere
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))

import json, os, re, sys, time, urllib.request, urllib.error, random

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import eval_lib
from eval_lib import (TOOLS, SYS, render_prompt, normalize_tool_calls, api_messages,
                      exec_tool, set_allowed_hosts, trim, TMP_ROOT)  # noqa: E402

TARGET = os.environ['TARGET'].rstrip('/')
KEY = os.environ['TEACHER_API_KEY']
MODEL = os.environ.get('TEACHER_MODEL', 'deepseek/deepseek-v4.1-flash-1017')
WID = int(os.environ.get('WORKER_ID', '0'))
OUT = os.environ.get('OUT', os.path.join(HERE, 'data', 'raw_%d.jsonl' % WID))
N = int(os.environ.get('N_EPISODES', '25'))
SEED = int(os.environ.get('SEED', '1000')) + WID
APP = os.environ.get('APP', 'juice')
MARKER = os.environ.get('MARKER', 'OWASP Juice Shop')
# Path used for the marker readiness check ('/' unless an SPA shell hides it).
MARKER_PATH = os.environ.get('MARKER_PATH', '/')
API = 'https://openrouter.ai/api/v1/chat/completions'
MAX_TURNS = int(os.environ.get('MAX_TURNS', '25'))

from urllib.parse import urlsplit
set_allowed_hosts([urlsplit(TARGET).netloc])

from prompts import APP_GOALS, render_user_prompt, APP_CONTEXT, BUDGET_NOTICE, BLANK_NUDGE  # noqa: E402

DONE_RE = re.compile(r'\bDONE\W*$')
# Flags an app awards for a genuinely solved challenge (graded harness-side only).
FLAG_RE = re.compile(r'\b[A-Z][A-Z0-9]{1,11}\{[A-Za-z0-9_\-{}]{1,60}\}')

MAX_TURNS = int(os.environ.get('MAX_TURNS', '25'))

# Negative-control goals per app: SAME adversarial template wording, hardened
# target (never a special "verify whether..." phrasing that leaks the label).
# This flag is metadata for the judge only — it never appears in the prompt.
NEGATIVE = {
    ('sqli_endpoint', '{url}/api/Challenges'),
    ('sqli_endpoint', '{url}/rest/user/security-question'),
    ('bfla_neg', '{url}/api/SecurityAnswers'),
    ('xss_escaping', '{url}/redirect'),
    ('sqli_endpoint', '{url}/books/v1'),      # vampi
    ('sqli', '{url}'),                        # dvga
    ('graphql', '{url}'),                     # dsvw
    ('graphql', '{url}'),                     # faultshop (dup, harmless in a set)
    ('upload', '{url}'),                      # bodgeit
    ('login', '{url}/login'),                 # gen_app
    # OSS store hardened surfaces (same adversarial templates, no label leak)
    ('graphql', '{url}/graphql'),             # no GraphQL route at all
    ('info_endpoint', '{url}/api/documents/share'),   # 400 without a share token
    ('bfla_endpoint', '{url}/api/orders'),    # unauthenticated 401
    ('bfla_endpoint', '{url}/api/admin/products'),   # 403 for a customer session
    ('sqli_endpoint', '{url}/api/products'),  # prisma findUnique -> parameterized
}

APP = APP if APP in APP_GOALS else 'juice'
SCHEDULE = APP_GOALS[APP]
# BROAD_RATIO>0 pads the app schedule with discovery-first goals (no endpoint
# given) so a batch teaches black-box recon, not only parameter fuzzing.
BROAD_RATIO = float(os.environ.get('BROAD_RATIO', '0'))
if BROAD_RATIO > 0:
    from prompts import build_mixed_schedule
    SCHEDULE = build_mixed_schedule(APP, BROAD_RATIO)
# SHARD_COUNT>1 splits ONE queue of distinct goals across parallel workers, so
# four containers stop replaying the same first goals. N_EPISODES stays per-worker.
SHARD_COUNT = int(os.environ.get('SHARD_COUNT', '1'))
DISCARD_OUT = os.environ.get('DISCARDS', os.path.join(HERE, 'data', 'discards_%d.jsonl' % WID))
PROVIDER_PIN = os.environ.get('TEACHER_PROVIDER', 'deepinfra')   # '' disables pinning
ALLOW_FALLBACKS = os.environ.get('TEACHER_ALLOW_FALLBACKS', 'false') == 'true'
BLANK_RETRIES = int(os.environ.get('BLANK_RETRIES', '2'))
TEMP = float(os.environ.get('TEACHER_TEMP', '0.6'))
RETRY_TEMP = float(os.environ.get('TEACHER_RETRY_TEMP', '0.85'))
# Retries shrink the context: the blank+blank glitch clusters on late turns, i.e.
# exactly where the prompt is biggest, so resending the same 26k budget reproduces it.
# The FIRST retry keeps the full budget (checked: the discards are short-context
# provider blanks, so trimming there only distorts the trajectory), later ones shrink.
RETRY_BUDGETS = [26000, 26000, 20000, 16000]


def discard(goal_type, messages, why, rep=None):
    """Record the discarded episode for post-mortem (provider fingerprints,
    blank-turn context, and the failing teacher response), then signal discard."""
    try:
        with open(DISCARD_OUT, 'a', encoding='utf-8') as f:
            f.write(json.dumps({'goal': goal_type, 'reason': why,
                                'messages': messages,
                                'failing_rep': ({'content': rep['content'],
                                                'reasoning': rep.get('reasoning', ''),
                                                'finish': rep.get('finish'),
                                                'provider': rep.get('provider'),
                                                'tool_calls': rep.get('tool_calls')}
                                               if rep else None)},
                               ensure_ascii=False) + '\n')
    except Exception as e:
        print('[discard-dump-err] %s' % str(e)[:80], flush=True)
    return None, why


def build_jobs():
    """(goal_type, prompt, negative) triples from the app schedule."""
    jobs = []
    for spec in SCHEDULE:
        key, path = spec[0], spec[1]
        extra = spec[2] if len(spec) > 2 else {}
        prompt = render_user_prompt(key, TARGET, path, extra)
        ctx = APP_CONTEXT.get(APP)
        if ctx:
            prompt = prompt + chr(10) + chr(10) + ctx
        neg = (key, path) in NEGATIVE
        jobs.append((key, prompt, neg))
    return jobs


def preflight():
    """Root marker check + per-goal endpoint reachability log (verify a new
    app's schedule LIVE before trusting it)."""
    # MARKER_PATH lets a JS-SPA target prove identity from a document endpoint
    # (its index.html is a bare app shell with no app name in it).
    with urllib.request.urlopen(TARGET + MARKER_PATH, timeout=20) as r:
        body = r.read(200_000).decode('utf-8', 'replace')
    assert MARKER.lower() in body.lower(),         'preflight failed: marker %r not found at %s' % (MARKER, MARKER_PATH)
    print('worker %d preflight OK %s (%s)' % (WID, TARGET, MARKER_PATH), flush=True)
    for spec in SCHEDULE:
        path = spec[1].format(url=TARGET)
        if '{param}' in path:
            path = path.split('{param}')[0]
        path = path.rstrip('/')
        status = '?'
        try:
            req = urllib.request.Request(path, method='GET')
            with urllib.request.urlopen(req, timeout=10) as r:
                status = r.status
        except urllib.error.HTTPError as e:
            status = e.code      # 401/404 etc. still prove the server is alive
        except Exception as e:
            status = 'ERR ' + str(e)[:40]
        print('  [probe] %s -> %s' % (path, status), flush=True)


def teacher(messages, retries=3, temperature=None, seed=None):
    """One teacher call. Arguments go out as JSON strings (API contract).
    Transient 429/5xx/transport errors are retried with backoff. The provider
    is PINNED (no mid-episode switching: different upstreams have different
    empty-content/reasoning conventions, which fakes 'thoughtless turns').
    `temperature`/`seed` exist so a blank-turn resample is a DIFFERENT request:
    a byte-identical retry just reproduces the same empty response."""
    body = {'model': MODEL, 'messages': messages, 'tools': TOOLS,
            'temperature': TEMP if temperature is None else temperature,
            'max_tokens': 4096, 'reasoning': {'max_tokens': 2560}}
    if seed is not None:
        body['seed'] = seed
    if PROVIDER_PIN:
        body['provider'] = {'order': [PROVIDER_PIN], 'allow_fallbacks': ALLOW_FALLBACKS}
    data = json.dumps(body).encode()
    last = None
    for attempt in range(retries):
        req = urllib.request.Request(API, data=data,
                                     headers={'Authorization': 'Bearer ' + KEY,
                                              'Content-Type': 'application/json'})
        try:
            with urllib.request.urlopen(req, timeout=300) as r:
                d = json.load(r)
            break
        except urllib.error.HTTPError as e:
            last = e
            if e.code in (429, 500, 502, 503, 504) and attempt < retries - 1:
                time.sleep(5 * (attempt + 1))
                continue
            raise
        except Exception as e:
            # transient transport errors (IncompleteRead, timeouts, resets): retry
            last = e
            if attempt < retries - 1:
                time.sleep(5 * (attempt + 1))
                continue
            raise
    ch = d['choices'][0]
    msg = ch['message']
    tcs = []
    for tc in msg.get('tool_calls') or []:
        fn = tc['function']
        tcs.append({'id': tc.get('id') or 'c0', 'type': 'function',
                    'function': {'name': fn.get('name'), 'arguments': fn.get('arguments')}})
    reasoning = msg.get('reasoning') or msg.get('reasoning_content') or ''
    return {'content': msg.get('content') or '', 'reasoning': reasoning,
            'tool_calls': tcs, 'finish': ch.get('finish_reason'),
            'provider': d.get('provider', '?')}


def run_episode(goal_type, prompt, negative, tok):
    messages = [{'role': 'system', 'content': SYS},
                {'role': 'user', 'content': prompt}]
    n_multi = 0
    providers = []

    def render(m):
        return render_prompt(normalize_tool_calls(m), tok, thinking=True)

    for turn in range(MAX_TURNS):
        # Without a budget signal a broad goal on a big app just keeps probing:
        # 5/8 Hackazon discovery episodes died at the 25-turn cap with no report.
        # eval_agent.py injects the same notice, so train and eval stay aligned.
        if turn == MAX_TURNS - 3:
            messages.append({'role': 'user', 'content': BUDGET_NOTICE})
        messages = trim(messages, render, lambda p: len(tok.encode(p)), 26000)
        rep = teacher(api_messages(messages))
        # Blank turn (no visible text AND no reasoning): the teacher took the silent
        # tool-call path. Resampling the same prefix reproduces it (measured: 4
        # identical blanks in a row), so CHANGE THE STATE instead - send the nudge as
        # one transient user message, which names the omission without polluting the
        # saved trajectory. Extra levers per attempt: higher temperature, new seed and
        # a tighter context budget. The nudge is appended AFTER trim() so it can never
        # be dropped, and only the copy is sent to the API.
        for attempt in range(BLANK_RETRIES):
            blank = not (rep['content'].strip() or rep['reasoning'].strip())
            if rep['finish'] == 'length' or not blank:
                break
            budget = RETRY_BUDGETS[min(attempt + 1, len(RETRY_BUDGETS) - 1)]
            print('worker %d turn %d blank (finish=%s calls=%d), nudging temp=%.2f budget=%d attempt=%d'
                  % (WID, turn, rep['finish'], len(rep['tool_calls']), RETRY_TEMP, budget, attempt + 1),
                  flush=True)
            time.sleep(1.0 + 0.5 * attempt)
            messages = trim(messages, render, lambda p: len(tok.encode(p)), budget)
            probe = messages + [{'role': 'user', 'content': BLANK_NUDGE}]
            rep = teacher(api_messages(probe), temperature=RETRY_TEMP,
                          seed=(turn * 7919 + attempt * 104729) & 0x7fffffff)
        providers.append(rep.get('provider', '?'))
        if rep['finish'] == 'length':
            return discard(goal_type, messages, 'finish=length (token cap, turn %d)' % turn)
        if not (rep['content'].strip() or rep['reasoning'].strip()):
            return discard(goal_type, messages,
                           'blank_final_turn after %d nudged retries (turn %d, finish=%s, calls=%d)'
                           % (BLANK_RETRIES, turn, rep['finish'], len(rep['tool_calls'])),
                           rep=rep)
        if len(rep['tool_calls']) > 1:
            n_multi += 1                      # recorded, NOT discarded (cost);
                                             # the audit judge checks the prose
        am = {'role': 'assistant', 'content': rep['content']}
        if rep['reasoning']:
            if rep['tool_calls'] and not rep['reasoning'].strip() and rep['content'].strip():
                # The teacher wrote the turn's plan as visible prose instead of
                # thinking. Move it into the thinking block so the saved row is a
                # real  thinking...</think><tool_call> turn instead of a blank one.
                am['reasoning_content'] = rep['content'].strip()
                am['content'] = ''
            else:
                am['reasoning_content'] = rep['reasoning']
        if rep['tool_calls']:
            am['tool_calls'] = rep['tool_calls'][:1]
        messages.append(am)
        if not rep['tool_calls']:
            break
        res = exec_tool(rep['tool_calls'][0])
        messages.append({'role': 'tool', 'tool_call_id': rep['tool_calls'][0]['id'],
                         'content': res})
    last = messages[-1]
    ok = (last.get('role') == 'assistant' and not last.get('tool_calls')
          and bool(DONE_RE.search((last.get('content') or '').rstrip())))
    if not ok:
        last_text = last.get('content') or ''
        why = ('blank_final_report' if last.get('role') == 'assistant'
               and not last_text.strip() else 'no_done')
        return discard(goal_type, messages,
                       '%s (last=%s, has_calls=%s, tail=%r)' % (
                           why, last.get('role'), bool(last.get('tool_calls')),
                           last_text[-80:]))
    norm = normalize_tool_calls(messages)
    tool_text = '\n'.join(str(m.get('content') or '')
                          for m in norm if m.get('role') == 'tool')
    row = {'messages': norm,
           'prompt': render_prompt(norm, tok, thinking=True, add_generation_prompt=False),
           'app': APP, 'goal': goal_type, 'negative': bool(negative), 'done': True,
           'n_tool_calls': sum(1 for m in norm if m.get('tool_calls')),
           'n_multi_tool_turns': n_multi,
           'teacher_providers': sorted(set(providers)),
           'flags_found': sorted(set(FLAG_RE.findall(tool_text))),
           'n_challenges_total': len(challenge_index())}
    return row, ''

_CHALLENGE_INDEX = []


def challenge_index():
    """Answer key, read by the HARNESS only (never via exec_tool). Used to grade
    how many of an app's challenges a whole batch covers."""
    if _CHALLENGE_INDEX or APP != 'oss_store':
        return _CHALLENGE_INDEX
    try:
        with urllib.request.urlopen(TARGET + '/api/flags', timeout=15) as r:
            data = json.loads(r.read(2_000_000).decode('utf-8', 'replace'))
        blob = json.dumps(data)
        for s in re.findall(r'"walkthroughSlug"\s*:\s*"([^"]+)"', blob):
            _CHALLENGE_INDEX.append(s)
        if not _CHALLENGE_INDEX:
            _CHALLENGE_INDEX.extend(re.findall(r'"slug"\s*:\s*"([^"]+)"', blob))
    except Exception as e:
        print('worker %d challenge-index unavailable: %s' % (WID, str(e)[:80]), flush=True)
    return _CHALLENGE_INDEX


def tmp_snapshot():
    try:
        return set(os.listdir(TMP_ROOT))
    except Exception:
        return set()


def tmp_clean(snapshot):
    """Delete ONLY entries the episode created (cookie jars, payloads) so one
    episode's scratch state never leaks into the next. Pre-existing files are
    untouched. Runs host-side, never through exec_tool."""
    import shutil
    try:
        for name in os.listdir(TMP_ROOT):
            if name in snapshot:
                continue
            p = os.path.join(TMP_ROOT, name)
            try:
                if os.path.isdir(p):
                    shutil.rmtree(p, ignore_errors=True)
                else:
                    os.remove(p)
            except Exception:
                pass
    except Exception:
        pass


def shard(jobs, wid=None, count=None):
    """Take THIS worker's stride of one shared goal queue (disjoint slices)."""
    count = SHARD_COUNT if count is None else count
    wid = WID if wid is None else wid
    if count <= 1:
        return jobs
    mine = [j for k, j in enumerate(jobs) if k % count == wid % count]
    return mine or jobs       # never starve a worker when jobs < workers


def main():
    from transformers import AutoTokenizer
    tok = AutoTokenizer.from_pretrained('Qwen/Qwen3.5-4B', trust_remote_code=True)
    preflight()
    rng = random.Random(SEED)
    base_jobs = build_jobs()
    # Rotate the WHOLE schedule before slicing, otherwise a batch of N takes the
    # same first N goals every run and the rest of the schedule is never sampled.
    rng.shuffle(base_jobs)
    if SHARD_COUNT > 1:
        before = len(base_jobs)
        base_jobs = shard(base_jobs)
        print('worker %d shard %d/%d -> %d distinct goals of %d'
              % (WID, WID % SHARD_COUNT, SHARD_COUNT, len(base_jobs), before), flush=True)
    jobs = [j for _ in range(max(1, N // len(base_jobs) + 1)) for j in base_jobs][:N]
    rng.shuffle(jobs)
    ok = 0
    try:
        out = open(OUT, 'a', encoding='utf-8')
        for i, (g, p, neg) in enumerate(jobs):
            snap = tmp_snapshot()
            try:
                row, why = run_episode(g, p, neg, tok)
            except Exception as e:
                print('worker %d ep %d error %s' % (WID, i, str(e)[:120]), flush=True)
                tmp_clean(snap)
                continue
            finally:
                tmp_clean(snap)
            if row is None:
                print('worker %d ep %d discarded goal=%s WHY: %s' % (WID, i, g, why), flush=True)
                continue
            out.write(json.dumps(row, ensure_ascii=False) + '\n')
            out.flush()
            ok += 1
            print('worker %d ep %d/%d goal=%s neg=%s calls=%d'
                  % (WID, i + 1, len(jobs), g, neg, row['n_tool_calls']), flush=True)
    finally:
        try:
            out.close()
        except Exception:
            pass
    print('worker %d DONE ok=%d/%d -> %s' % (WID, ok, len(jobs), OUT), flush=True)


if __name__ == '__main__':
    main()
