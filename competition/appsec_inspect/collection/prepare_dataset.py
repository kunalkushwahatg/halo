"""prepare_dataset.py — turn data/train_qwen_v4.jsonl into a trainer-ready split.

  python -X utf8 prepare_dataset.py [--in data/train_qwen_v4.jsonl]
                                    [--out-dir data/v4] [--dev-frac 0.10]
                                    [--max-len 0]

What it adds to every row
  text           the exact training string. It is byte-identical to
                 eval_lib.render_prompt(messages, tok, thinking=True,
                 add_generation_prompt=False) - re-verified here for every row.
  assistant_spans [[start, end), ...] token offsets of every ASSISTANT segment
                 (thinking + visible text + tool call) inside `text`, computed by
                 rendering the conversation prefix up to each assistant turn and
                 the prefix including it. Loss on these spans = assistant_only_loss
                 without trusting the trainer's masking behaviour.
  split          'train' | 'dev'

Everything else (messages, app, goal, negative, sliced, src, n_tokens) is passed
through so the trainer can group, filter or stratify later.

The split is deterministic (seed 42) and stratified by app, so every app that has
at least DEV_MIN_ROWS rows appears in dev. A row can never land in both splits:
identical `text` strings are deduplicated before splitting.
"""

import os as _os, sys as _sys
# the harness lives at the package root; scripts here run from anywhere
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))

import argparse, json, os, random, re, statistics, sys
from collections import Counter, defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from eval_lib import render_prompt, normalize_tool_calls, canonicalize_messages, TOOLS  # noqa: E402

DEV_MIN_ROWS = 8        # apps with fewer rows stay train-only (too small to stratify)

# one assistant turn exactly as the template writes it: the header, everything up to
# and including the closing <|im_end|>.
ASSISTANT_SEG = re.compile(r'<\|im_start\|>assistant\n.*?<\|im_end\|>', re.S)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--in', dest='inp', default=os.path.join(HERE, 'data', 'train_qwen_v4.jsonl'))
    ap.add_argument('--out-dir', default=os.path.join(HERE, 'data', 'v4'))
    ap.add_argument('--dev-frac', type=float, default=0.10)
    ap.add_argument('--max-len', type=int, default=0,
                    help='drop rows longer than this many tokens (0 = keep all)')
    args = ap.parse_args()

    from transformers import AutoTokenizer
    tok = AutoTokenizer.from_pretrained('Qwen/Qwen3.5-4B', trust_remote_code=True)

    rows = [json.loads(l) for l in open(args.inp, encoding='utf-8') if l.strip()]
    print('loaded %d rows from %s' % (len(rows), os.path.relpath(args.inp, HERE)))

    # ---------------------------------------------------------------- verify + spans
    problems = Counter()
    prepared = []
    seen_text = set()
    for r in rows:
        msgs = r['messages']
        text = render_prompt(msgs, tok, thinking=True, add_generation_prompt=False)
        if text != r.get('prompt'):
            problems['text_mismatch'] += 1
            continue
        if text.rstrip().endswith('<|im_start|>assistant'):
            problems['generation_prompt_leak'] += 1
            continue
        if not str(msgs[-1].get('content', '')).rstrip().endswith('DONE'):
            problems['no_DONE'] += 1
            continue
        if text in seen_text:
            problems['duplicate_text'] += 1
            continue
        seen_text.add(text)

        # Token spans of every assistant segment, taken from an exact char-offset
        # mapping over the final `text` (re-rendering truncated prefixes is NOT
        # reliable: the chat template raises on some prefixes - e.g. system-only -
        # and BPE merges shift token counts across a boundary).
        enc = tok(text, add_special_tokens=False, return_offsets_mapping=True)
        ids, offs = enc['input_ids'], enc['offset_mapping']
        n_tok = len(ids)
        spans = []
        for mseg in ASSISTANT_SEG.finditer(text):
            cs, ce = mseg.start(), mseg.end()
            start = next((k for k, (a, b) in enumerate(offs) if a >= cs), None)
            end = next((k for k, (a, b) in enumerate(offs) if b >= ce and a < ce), None)
            if start is None or end is None:
                spans = []
                break
            spans.append([start, end + 1])
        if not spans:
            problems['no_spans'] += 1
            continue
        # the template closes the last turn with the im_end marker plus a newline, so
        # the final assistant span may stop one whitespace token short of the end.
        # assistant span may stop one whitespace token short of the end.
        if spans[-1][1] > n_tok:
            problems['span_end_mismatch'] += 1
            continue
        if tok.decode(ids[spans[-1][1]:]).strip():
            problems['span_tail_not_blank'] += 1
            continue
        if any(b <= a for a, b in spans):
            problems['empty_span'] += 1
            continue

        if args.max_len and n_tok > args.max_len:
            problems['over_max_len'] += 1
            continue

        prepared.append({
            'messages': msgs, 'text': text, 'assistant_spans': spans,
            'n_tokens': n_tok, 'n_tool_calls': r.get('n_tool_calls'),
            'app': r.get('app', '?'), 'goal': r.get('goal', '?'),
            'negative': bool(r.get('negative')), 'sliced': bool(r.get('sliced')),
            'src': r.get('src', '?'),
        })

    # ---------------------------------------------------------------- stratified split
    by_app = defaultdict(list)
    for r in prepared:
        by_app[r['app']].append(r)
    rng = random.Random(42)
    train, dev = [], []
    for app in sorted(by_app):
        rs = sorted(by_app[app], key=lambda x: x['src'])
        rng.shuffle(rs)
        if len(rs) < DEV_MIN_ROWS:
            train.extend(rs)
            continue
        n_dev = max(1, int(round(len(rs) * args.dev_frac)))
        dev.extend(rs[:n_dev])
        train.extend(rs[n_dev:])
    rng.shuffle(train)
    rng.shuffle(dev)

    out_dir = args.out_dir
    os.makedirs(out_dir, exist_ok=True)
    for name, part in (('train', train), ('dev', dev)):
        path = os.path.join(out_dir, '%s.jsonl' % name)
        with open(path, 'w', encoding='utf-8') as f:
            for r in part:
                f.write(json.dumps(r, ensure_ascii=False) + '\n')
        print('wrote %4d rows -> %s' % (len(part), os.path.relpath(path, HERE)))

    # ---------------------------------------------------------------- assertions
    assert not set(r['text'] for r in train) & set(r['text'] for r in dev), 'split overlap'
    assert len(train) + len(dev) == len(prepared)
    for r in train + dev:
        assert r['assistant_spans'] and r['assistant_spans'][-1][1] <= r['n_tokens'], r['src']

    # ---------------------------------------------------------------- summary
    def stats(part):
        t = sorted(x['n_tokens'] for x in part)
        return dict(rows=len(part), tok_p50=t[len(t) // 2], tok_p95=t[int(len(t) * .95)],
                    tok_max=t[-1], tok_sum=sum(t),
                    calls=round(sum(x['n_tool_calls'] or 0 for x in part) / len(part), 1),
                    sliced=sum(1 for x in part if x['sliced']),
                    negative=sum(1 for x in part if x['negative']))

    st, sd = stats(train), stats(dev)
    print()
    print('=== SPLIT SUMMARY (seed 42, dev_frac %.2f, app-stratified) ===' % args.dev_frac)
    for k in ('rows', 'tok_sum', 'tok_p50', 'tok_p95', 'tok_max', 'calls', 'sliced', 'negative'):
        print('  %-10s train %-10s dev %s' % (k, st[k], sd[k]))
    if problems:
        print('  dropped:', dict(problems))
    print('  apps in dev:', sorted(set(x['app'] for x in dev)))

    md = ['# v4 training split', '',
          '| | train | dev |', '|---|---|---|']
    for k in ('rows', 'tok_sum', 'tok_p50', 'tok_p95', 'tok_max', 'calls', 'sliced', 'negative'):
        md.append('| %s | %s | %s |' % (k, st[k], sd[k]))
    md += ['', 'Files: `data/v4/train.jsonl`, `data/v4/dev.jsonl`.',
           'Fields per row: `messages`, `text`, `assistant_spans`, `n_tokens`, '
           '`n_tool_calls`, `app`, `goal`, `negative`, `sliced`, `src`.', '',
           '## How to use', '',
           '```python',
           'from transformers import AutoTokenizer',
           'from datasets import load_dataset',
           'tok = AutoTokenizer.from_pretrained("Qwen/Qwen3.5-4B", trust_remote_code=True)',
           'ds = load_dataset("json", data_files={"train": "data/v4/train.jsonl",',
           '                                        "dev": "data/v4/dev.jsonl"})',
           '# TRL: feed the pre-rendered string so the trainer cannot re-render a',
           '# different prompt (the tools block and the think handling live in `text`)',
           'SFTTrainer(dataset_text_field="text", ...)',
           '```', '',
           '`assistant_spans` gives [start, end) token offsets of every assistant',
           'segment inside `text` when it is tokenised with this tokenizer: mask the',
           'loss to those spans and you have assistant-only loss without relying on the',
           'trainer to reproduce the chat template.', '']
    with open(os.path.join(out_dir, 'SPLIT.md'), 'w', encoding='utf-8') as f:
        f.write('\n'.join(md))
    print('  wrote %s' % os.path.relpath(os.path.join(out_dir, 'SPLIT.md'), HERE))


if __name__ == '__main__':
    main()
