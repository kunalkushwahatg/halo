"""rewrite_report.py - regenerate the FINAL report of selected rows under the
current prompts.SLICE_REWRITE_PROMPT policy (severity follows impact, etc.).

Use when a row's evidence is sound but its report applies a policy the corpus no
longer accepts (e.g. calling authenticated shell execution "Info"). The turns are
kept byte-identical; only the last assistant message is replaced, and the rewrite
may cite only what those turns actually show.

  python rewrite_report.py --in data/raw_dvga_b1.jsonl --out data/raw_dvga_b1_fixed.jsonl \
      --rows 5,6 --note "severity policy: RCE=Critical, unauth never below authed"
"""

import os as _os, sys as _sys
# the harness lives at the package root; scripts here run from anywhere
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))

import argparse, json, os, sys, time, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import prompts  # noqa: E402

API = 'https://openrouter.ai/api/v1/chat/completions'


def _key():
    p = os.path.join(os.path.abspath(os.path.join(HERE, '..', '..')), '.env.teachers.txt')
    key = os.environ.get('TEACHER_API_KEY')
    model = os.environ.get('TEACHER_MODEL', 'deepseek/deepseek-v4.1-flash-1017')
    if key:
        return key, model
    for line in open(p, encoding='utf-8'):
        line = line.strip()
        if line.startswith('TEACHER_API_KEY'):
            key = line.split('=', 1)[1].strip().strip('"')
        elif line.startswith('TEACHER_MODEL'):
            model = line.split('=', 1)[1].strip().strip('"')
    return key, model


def transcript(messages, out_cap=1400, think_cap=350):
    lines, n = [], 0
    for m in messages:
        role = m['role']
        if role == 'assistant':
            n += 1
            th = (m.get('reasoning_content') or '').strip()
            if th:
                lines.append('T%d thinking: %s' % (n, th[:think_cap].replace('\n', ' ')))
            txt = (m.get('content') or '').strip()
            if txt:
                lines.append('T%d text: %s' % (n, txt[:out_cap].replace('\n', ' ')))
            for tc in (m.get('tool_calls') or []):
                lines.append('T%d tool %s %s' % (n, tc['function']['name'],
                                                 str(tc['function']['arguments'])[:900]))
        elif role == 'tool':
            lines.append('T%d output: %s' % (n, (m.get('content') or '')[:out_cap].replace('\n', ' | ')))
    return '\n'.join(lines)


def call(key, model, user, retries=3):
    body = {'model': model, 'messages': [{'role': 'user', 'content': user}],
            'temperature': 0.2, 'max_tokens': 2600, 'reasoning': {'max_tokens': 1200}}
    data = json.dumps(body).encode()
    last = None
    for attempt in range(retries):
        req = urllib.request.Request(API, data=data,
                                     headers={'Authorization': 'Bearer ' + key,
                                              'Content-Type': 'application/json'})
        try:
            with urllib.request.urlopen(req, timeout=300) as r:
                d = json.load(r)
            txt = (d['choices'][0]['message'].get('content') or '').strip()
            if txt:
                return txt
            last = 'empty content'
        except Exception as e:
            last = str(e)[:120]
            time.sleep(4 * (attempt + 1))
    raise SystemExit('rewrite failed: %s' % last)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--in', dest='inp', required=True)
    ap.add_argument('--out', required=True)
    ap.add_argument('--rows', required=True, help='1-based, comma separated')
    ap.add_argument('--note', default='')
    args = ap.parse_args()

    key, model = _key()
    want = {int(x) for x in args.rows.split(',') if x.strip()}
    rows = [json.loads(l) for l in open(args.inp, encoding='utf-8')]
    changed = 0
    for i, row in enumerate(rows, 1):
        if i not in want:
            continue
        msgs = row['messages']
        asst = [j for j, m in enumerate(msgs) if m['role'] == 'assistant']
        last = asst[-1]
        n_turns = len(asst)
        prompt = prompts.SLICE_REWRITE_PROMPT.format(
            goal_prompt=msgs[1]['content'], first_proof_turn=n_turns,
            prefix_trajectory=transcript(msgs))
        if args.note:
            prompt += '\nAdditional correction required for this rewrite:\n' + args.note + '\n'
        # Editing the existing report beats regenerating it: this teacher drops
        # findings when asked to write a fresh report from a long trace.
        draft = msgs[last].get('content') or ''
        prompt += (chr(10) + 'Current draft report (keep EVERY finding below, keep its evidence '
                   'verbatim, keep the structure):' + chr(10) + draft + chr(10) +
                   'Rewrite that draft as a full corrected report: same findings, same literal '
                   'evidence, severities fixed per the policy above, nothing dropped, and end with '
                   'the standalone word DONE.' + chr(10))
        new = call(key, model, prompt)
        if 'DONE' not in new[-40:].upper():
            new = new.rstrip() + '\n\nDONE'
        row.setdefault('report_rewrite', {})['note'] = args.note
        row['report_rewrite']['original'] = msgs[last].get('content') or ''
        msgs[last]['content'] = new
        changed += 1
        print('row %d (%s) report regenerated, %d chars' % (i, row.get('goal'), len(new)), flush=True)

    with open(args.out, 'w', encoding='utf-8', newline='') as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + '\n')
    print('wrote %s (%d rows, %d rewritten)' % (args.out, len(rows), changed))


if __name__ == '__main__':
    main()
