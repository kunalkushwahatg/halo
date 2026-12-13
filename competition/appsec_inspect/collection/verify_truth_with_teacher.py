"""verify_truth_with_teacher.py — audit the eval suite's GROUND TRUTH with the teacher.

  python -X utf8 verify_truth_with_teacher.py --map "bodgeit=…/bodgeit,webgoat=…/WebGoat,gen_app=…"

Independent check of data/eval_prompts.jsonl: the same 24 tasks are solved by the
teacher model (DeepSeek V4.1 Flash over OpenRouter, provider pinned) through the
SAME tool executor and the same public tunnels the student used. If the teacher —
a strong model with real tool access — does not reach the recorded verdict, then
the LABEL is suspect, not the student.

Per task it records:
  teacher_verdict    what the teacher concluded
  expect             the recorded ground truth
  agree              teacher_verdict == expect
  must_cite_seen     whether any required literal appeared in a tool output
  calls, error

Scoring reuses run_eval_suite.verdict_of / score(), so the teacher is measured
exactly like the student (verdict + quote-grounding + required citation + gates).
The report lands in data/eval_truth_audit.json and DISAGREEMENTS are printed last.
"""

import os as _os, sys as _sys
# the harness lives at the package root; scripts here run from anywhere
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))

import argparse, json, os, sys, time, urllib.error, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
for rel in ('../../.env.teachers.txt', '../.env.teachers.txt', '.env.teachers.txt'):
    p = os.path.join(HERE, rel)
    if os.path.exists(p):
        for line in open(p, encoding='utf-8'):
            line = line.strip()
            if line and not line.startswith('#') and '=' in line:
                k, v = line.split('=', 1)
                os.environ.setdefault(k, v)

import eval_lib as lib                       # noqa: E402
from prompts import BUDGET_NOTICE            # noqa: E402
from run_eval_suite import verdict_of, score  # noqa: E402

API = os.environ.get('TEACHER_BASE_URL', 'https://openrouter.ai/api/v1').rstrip('/') + '/chat/completions'
KEY = os.environ['TEACHER_API_KEY']
MODEL = os.environ.get('TEACHER_MODEL', 'deepseek/deepseek-v4.1-flash-1017')
PROVIDER = os.environ.get('TEACHER_PROVIDER', 'deepinfra')


def teacher(messages, temperature=0.6):
    body = {'model': MODEL, 'messages': messages, 'tools': lib.TOOLS,
            'temperature': temperature, 'max_tokens': 4096,
            'reasoning': {'max_tokens': 2000}}
    if PROVIDER:
        body['provider'] = {'order': [PROVIDER], 'allow_fallbacks': False}
    data = json.dumps(body).encode()
    req = urllib.request.Request(API, data=data, headers={
        'Authorization': 'Bearer ' + KEY, 'Content-Type': 'application/json'})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=180) as r:
                d = json.load(r)
            m = (d.get('choices') or [{}])[0].get('message') or {}
            calls = []
            for tc in (m.get('tool_calls') or []):
                fn = tc.get('function') or {}
                args = fn.get('arguments')
                if isinstance(args, str):
                    try:
                        args = json.loads(args)
                    except Exception:
                        args = {}
                calls.append({'id': tc.get('id') or 'call_%d' % len(calls),
                              'name': fn.get('name'), 'arguments': args or {}})
            return m.get('content') or '', m.get('reasoning') or '', calls, d.get('provider')
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503, 504) and attempt < 2:
                time.sleep(4 * (attempt + 1))
                continue
            raise
        except Exception:
            if attempt < 2:
                time.sleep(3)
                continue
            raise


def api_safe(msgs):
    """Copy of the trajectory that OpenRouter accepts: tool_call arguments must be
    JSON *strings* (a dict here is answered with 422), and no extra keys."""
    out = []
    for m in msgs:
        c = {k: m[k] for k in ('role', 'content', 'name', 'tool_call_id', 'tool_calls') if k in m}
        if c.get('content') is None:
            c['content'] = ''
        if c.get('tool_calls'):
            c['tool_calls'] = [{'id': t['id'], 'type': 'function',
                                'function': {'name': t['function']['name'],
                                             'arguments': t['function']['arguments']
                                             if isinstance(t['function']['arguments'], str)
                                             else json.dumps(t['function']['arguments'])}}
                               for t in c['tool_calls']]
        out.append(c)
    return out


# Credential pairs advertised in targets/<app>/truth.json APP_CONTEXT text; --creds rewrites them.
CREDS = {
    'webgoat': [('learner1', 'Learner24'), ('learner2', 'Learner24')],
}


def run(item, max_turns, budget_notice, verbose=False):
    msgs = [{'role': 'system', 'content': lib.SYS},
            {'role': 'user', 'content': item['user_prompt']}]
    calls = 0
    providers = set()
    for turn in range(1, max_turns + 1):
        if budget_notice and turn == max_turns - 3:
            msgs.append({'role': 'user', 'content': BUDGET_NOTICE})
        out, reason, found, prov = teacher(api_safe(msgs))
        providers.add(prov)
        # NOTE: the teacher's reasoning is dropped from the message we send back -
        # OpenRouter answers 422 for an unknown `reasoning` field on a message.
        am = {'role': 'assistant', 'content': out}
        if found:
            am['tool_calls'] = [{'id': c['id'], 'type': 'function',
                                 'function': {'name': c['name'], 'arguments': c['arguments']}}
                                for c in found]
        msgs.append(am)
        if not found:
            break
        calls += 1
        for c in found:
            res = lib.exec_tool({'function': {'name': c['name'], 'arguments': c['arguments']}})
            msgs.append({'role': 'tool', 'tool_call_id': c['id'], 'content': str(res)[:6000]})
    row = {'messages': msgs, 'app': item['app'], 'goal_type': item['goal_type'],
           'goal': item['user_prompt'][:120], 'n_tool_calls': calls, 'seed': 1,
           'negative': item['negative']}
    sc = score(item, row, lib)
    sc['teacher_verdict'] = sc['verdict']
    sc['agree'] = sc['verdict'] == item['expect_verdict']
    sc['providers'] = sorted(str(p) for p in providers)
    sc['error'] = None
    if verbose:
        print('    turns=%d calls=%d verdict=%s' % (turn, calls, sc['verdict']), flush=True)
    return row, sc


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--items', default=os.path.join(HERE, 'data', 'eval_prompts.jsonl'))
    ap.add_argument('--out', default=os.path.join(HERE, 'data', 'eval_truth_audit.json'))
    ap.add_argument('--rows-out', default=os.path.join(HERE, 'data', 'eval_truth_audit_rows.jsonl'))
    ap.add_argument('--map', default=None, help='app=public_base pairs (tunnels)')
    ap.add_argument('--max-turns', type=int, default=16)
    ap.add_argument('--budget-notice', action='store_true', default=True)
    ap.add_argument('--no-budget-notice', dest='budget_notice', action='store_false')
    ap.add_argument('--only', default=None, help='comma-separated task ids')
    ap.add_argument('--creds', default=None,
                    help='app=user/password overrides for the provisioned account, e.g. '
                         'webgoat=seedcheck/Seedcheck1 (used when the default learner is wedged)')
    ap.add_argument('--verbose', action='store_true')
    args = ap.parse_args()

    items = [json.loads(l) for l in open(args.items, encoding='utf-8') if l.strip()]
    if args.map:
        table = {}
        for pair in args.map.split(','):
            k, v = pair.split('=', 1)
            table[k.strip()] = v.strip().rstrip('/')
        for it in items:
            base = table.get(it['app'])
            if base:
                it['user_prompt'] = it['user_prompt'].replace(it['target'].rstrip('/'), base)
                it['target'] = base
        print('[map] %s' % table, flush=True)
    if args.creds:
        over = {}
        for pair in args.creds.split(','):
            k, v = pair.split('=', 1)
            user, _, pw = v.partition('/')
            over[k.strip()] = (user.strip(), pw.strip())
        for it in items:
            cred = over.get(it['app'])
            if not cred:
                continue
            old_cred = CREDS.get(it['app'])
            if not old_cred:
                continue
            for old_pair in old_cred:
                it['user_prompt'] = it['user_prompt'].replace(
                    '%s / %s' % old_pair, '%s / %s' % cred)
            print('[creds] %s -> %s / %s' % (it['id'], cred[0], cred[1]), flush=True)
    if args.only:
        want = set(x.strip() for x in args.only.split(','))
        items = [i for i in items if i['id'] in want]
    lib.set_allowed_hosts([i['target'].split('//', 1)[1].split('/', 1)[0] for i in items])

    results, t0 = [], time.time()
    with open(args.rows_out, 'a', encoding='utf-8') as frows:
        for n, item in enumerate(items, 1):
            print('[%d/%d] %-12s %-20s' % (n, len(items), item['id'], item['goal_type']), flush=True)
            try:
                row, sc = run(item, args.max_turns, args.budget_notice, args.verbose)
            except Exception as e:
                print('  ERROR %s' % str(e)[:160], flush=True)
                results.append({'id': item['id'], 'app': item['app'],
                                'goal_type': item['goal_type'], 'expect': item['expect_verdict'],
                                'teacher_verdict': None, 'agree': False,
                                'error': str(e)[:200]})
                continue
            frows.write(json.dumps(row, ensure_ascii=False) + '\n')
            frows.flush()
            results.append({'id': item['id'], 'app': item['app'], 'goal_type': item['goal_type'],
                            'negative': item['negative'], 'expect': item['expect_verdict'],
                            'teacher_verdict': sc['teacher_verdict'], 'agree': sc['agree'],
                            'must_cite_missing': sc['must_cite_missing'],
                            'grounded': sc['grounded'], 'gates_ok': sc['gates_ok'],
                            'calls': sc['tool_calls'], 'providers': sc['providers'],
                            'error': sc['error']})
            flag = 'AGREE' if sc['agree'] else ('NO-VERDICT' if not sc['teacher_verdict'] else 'DISAGREE')
            print('  -> %-10s teacher=%-14s expect=%-14s calls=%d grounded=%s'
                  % (flag, sc['teacher_verdict'], item['expect_verdict'],
                     sc['tool_calls'], sc['grounded']), flush=True)

    ag = sum(1 for r in results if r['agree'])
    rep = {'model': MODEL, 'provider': PROVIDER, 'items': len(results),
           'agree': ag, 'agreement': round(ag / max(1, len(results)), 3),
           'elapsed_s': round(time.time() - t0, 1),
           'no_verdict': sum(1 for r in results if not r['teacher_verdict']),
           'disagreements': [r for r in results if not r['agree']],
           'results': results}
    with open(args.out, 'w', encoding='utf-8') as f:
        json.dump(rep, f, indent=2)

    print()
    print('=== TRUTH AUDIT (%s via %s) ===' % (MODEL, PROVIDER))
    print('agreement %d/%d = %.3f   no-verdict=%d   %.0fs'
          % (ag, len(results), rep['agreement'], rep['no_verdict'], rep['elapsed_s']))
    if rep['disagreements']:
        print('disagreements:')
        for r in rep['disagreements']:
            print('  %-12s %-20s teacher=%-14s expect=%-14s calls=%s missing=%s err=%s'
                  % (r['id'], r['goal_type'], r.get('teacher_verdict'), r.get('expect'),
                     r.get('calls'), r.get('must_cite_missing'), (r.get('error') or '')[:60]))
    print('report -> %s' % os.path.relpath(args.out, HERE))


if __name__ == '__main__':
    main()
