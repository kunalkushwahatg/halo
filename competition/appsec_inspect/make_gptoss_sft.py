"""make_gptoss_sft.py — convert the Qwen-shaped v4 rows into harmony-shaped rows.

Why: the harmony template reads an assistant turn's reasoning from `thinking` (Qwen rows
carry `reasoning_content`), and it renders a tool-call turn's `content` into the
**analysis** channel. Converting the rows keeps the training prompt identical to what
the served model sees at eval time:

  assistant tool-call turn  ->  <|start|>assistant to=functions.http<|channel|>commentary
                                json<|message|>{args}<|call|>        (+ analysis from content)
  assistant report turn     ->  <|start|>assistant<|channel|>analysis<|message|>thought<|end|>
                                <|start|>assistant<|channel|>final<|message|>report<|return|>

  python make_gptoss_sft.py --in data/v4/sft_v4.jsonl --out data/v4/sft_v4_gptoss.jsonl
"""
import argparse, json, sys

THINK_KEYS = ('thinking', 'reasoning_content')


def convert(row):
    out = dict(row)
    msgs = []
    for m in row['messages']:
        m = dict(m)
        if m.get('role') != 'assistant':
            msgs.append(m)
            continue
        thought = ''
        for k in THINK_KEYS:
            if m.get(k):
                thought = str(m[k]).strip()
                break
        body = str(m.get('content') or '').strip()
        m.pop('reasoning_content', None)
        m.pop('thinking', None)
        if m.get('tool_calls'):
            # harmony renders `content` in the analysis channel for a tool-call turn,
            # and drops `thinking` there, so the turn's reasoning has to ride in content
            m['content'] = (thought + ('\n\n' + body if body else '')).strip()
        else:
            # a final/report turn: analysis comes from `thinking`, the answer from content
            if thought:
                m['thinking'] = thought
            m['content'] = body
        msgs.append(m)
    out['messages'] = msgs
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--in', dest='src', default='data/v4/sft_v4.jsonl')
    ap.add_argument('--out', dest='dst', default='data/v4/sft_v4_gptoss.jsonl')
    args = ap.parse_args()

    rows = [json.loads(l) for l in open(args.src, encoding='utf-8') if l.strip()]
    kept, bad = [], 0
    for r in rows:
        msgs = r.get('messages') or []
        last = msgs[-1] if msgs else {}
        # the training signal is the last assistant turn; without an answer there is none
        if last.get('role') != 'assistant' or not str(last.get('content') or '').strip():
            bad += 1
            continue
        if not any(m.get('tool_calls') for m in msgs):
            bad += 1
            continue
        kept.append(convert(r))

    with open(args.dst, 'w', encoding='utf-8', newline='\n') as f:
        for r in kept:
            f.write(json.dumps(r, ensure_ascii=False) + '\n')

    n_tc = sum(1 for r in kept for m in r['messages'] if m.get('tool_calls'))
    n_rep = len(kept)
    n_think = sum(1 for r in kept for m in r['messages'] if m.get('thinking'))
    print('rows in %d | kept %d | dropped %d' % (len(rows), len(kept), bad))
    print('tool-call turns %d | report turns %d | turns carrying analysis %d' % (n_tc, n_rep, n_think))
    print('-> %s' % args.dst)


if __name__ == '__main__':
    sys.exit(main())
