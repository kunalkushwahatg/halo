"""build_v2.py — build the cleaned, format-matched v2 training set.

  python build_v2.py

Steps:
1. Keep only rows the LLM audit judged KEEP (data/audit_judge.jsonl),
   minus verified-bad rows (wrong target / uninitialized DB / destructive).
2. Deduplicate by (app, goal text): keep the SHORTEST clean run.
3. Normalize tool-call arguments string -> dict (template requirement).
4. Truncate episodes at MAX_CALLS tool calls — cutting at the assistant
   message of call MAX_CALLS+1, so the kept sequence ends with the 15th tool
   REPLY (never an unanswered tool call) followed by the final report.
5. Render every row with the SHARED renderer and add_generation_prompt=False
   (a completed row must NOT end with a fresh assistant header after DONE).
6. Write data/train_qwen_v2.jsonl (+ stats).

Known limitation (deliberate): rows truncated at MAX_CALLS keep their
original final report, which may cite turns that were cut. The audit judge
marks such rows SLICE with first_proof_turn; the v3 builder rewrites sliced
reports from the surviving turns. Here we only flag `truncated: true`.
"""

import os as _os, sys as _sys
# the harness lives at the package root; scripts here run from anywhere
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))

import json, hashlib, os, sys
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from eval_lib import render_prompt, normalize_tool_calls, canonicalize_messages, SYS  # noqa: E402

MAX_CALLS = 15
MAX_TRAIN_TOK = 16384  # Halo max_length; DROP over-limit rows, never truncate

# Verified bad KEEP rows (2024-12-11 audit): 9,13,15,19,21,22 = goal pointed at
# the bare Tomcat root so the teacher never found /bodgeit (wrong target);
# 34,74 = probed an uninitialized DB (setup.php redirect); 300,491 = hit
# /createdb (destructive seed endpoint); 325 = POSTed a password change
# (mutating target data, violates non-destructive rule).
DROP_ROWS = {9, 13, 15, 19, 21, 22, 34, 74, 300, 325, 491}

rows = [json.loads(l) for l in open(os.path.join(HERE, 'data', 'train_qwen.jsonl'), encoding='utf-8') if l.strip()]
audit = {json.loads(l)['i']: json.loads(l) for l in open(os.path.join(HERE, 'data', 'audit_judge.jsonl'), encoding='utf-8') if l.strip()}
kept_idx = [i for i, r in audit.items() if r['verdict'] == 'KEEP' and i not in DROP_ROWS]
print('audit KEEP rows:', len(kept_idx), '(dropped %d verified-bad)' % len(DROP_ROWS))


def truncate(msgs, max_calls):
    """Keep system+user, up to max_calls complete tool exchanges, then the
    final report. `cut` lands on the assistant message of call max_calls+1,
    so out[-1] is the tool REPLY of the last kept call (never orphaned)."""
    calls, cut = 0, len(msgs)
    for idx, m in enumerate(msgs):
        if m['role'] == 'assistant' and m.get('tool_calls'):
            calls += 1
            if calls > max_calls:
                cut = idx
                break
    out = msgs[:cut]
    last = msgs[-1]
    if (last.get('role') == 'assistant' and not last.get('tool_calls')
            and 'DONE' in (last.get('content') or '')):
        if not (out and out[-1] is last):
            out.append(last)
    return out


def goal_key(row):
    u = row['messages'][1] if len(row['messages']) > 1 else {}
    return hashlib.sha1((u.get('content') or '')[:200].encode('utf-8')).hexdigest()


from transformers import AutoTokenizer  # noqa: E402
tok = AutoTokenizer.from_pretrained('Qwen/Qwen3.5-4B', trust_remote_code=True)

best = {}   # goal_key -> (n_calls, index, normalized msgs)
stats = Counter()
for i in kept_idx:
    row = rows[i - 1]
    msgs = canonicalize_messages(normalize_tool_calls(row['messages']))
    if msgs is None:
        stats['dropped_thinkless'] += 1
        continue                    # a blank-think tool turn must never train
    # The system prompt is the agent SPEC, not data: every row must carry the
    # canonical SYS (v1 rows embed an older prompt). Normalize then re-render.
    if msgs and msgs[0].get('role') == 'system':
        msgs[0]['content'] = SYS
    n_calls = sum(1 for m in msgs if m['role'] == 'assistant' and m.get('tool_calls'))
    k = goal_key(row)
    if k in best and best[k][0] <= n_calls:
        stats['dup_skipped'] += 1
        continue
    if k in best:
        stats['dup_replaced_longer'] += 1
    best[k] = (n_calls, i, msgs)

out_rows = []
for k, (n_before, i, msgs) in best.items():
    truncated = False
    if n_before > MAX_CALLS:
        msgs = truncate(msgs, MAX_CALLS)
        truncated = True
        stats['truncated'] += 1
    n_after = sum(1 for m in msgs if m['role'] == 'assistant' and m.get('tool_calls'))
    prompt = render_prompt(msgs, tok, thinking=True, add_generation_prompt=False)
    ntok = len(tok.encode(prompt))
    if ntok > MAX_TRAIN_TOK:
        stats['dropped_over_maxlen'] += 1
        continue
    out_rows.append({'src_row': i, 'messages': msgs, 'prompt': prompt,
                     'n_tool_calls': n_after, 'n_tokens': ntok, 'app': audit[i]['app'],
                     'truncated': truncated})
    stats['rows'] += 1

out_rows.sort(key=lambda r: r['src_row'])
out_path = os.path.join(HERE, 'data', 'train_qwen_v2.jsonl')
with open(out_path, 'w', encoding='utf-8') as f:
    for r in out_rows:
        f.write(json.dumps(r, ensure_ascii=False) + '\n')

lens = [r['n_tool_calls'] for r in out_rows]
toks = sorted(r['n_tokens'] for r in out_rows)
if toks:
    print('token len: p50 %d p95 %d max %d | dropped_over_maxlen %d' % (
        toks[len(toks) // 2], toks[int(len(toks) * 0.95)], toks[-1], stats['dropped_over_maxlen']))
print('wrote %d rows -> %s' % (len(out_rows), out_path))
print('truncated rows:', stats['truncated'], '| dup skipped:', stats['dup_skipped'])
if lens:
    print('avg calls %.1f | <=10: %d (%.0f%%) | >15: %d' % (
        sum(lens) / len(lens), sum(1 for x in lens if x <= 10),
        100 * sum(1 for x in lens if x <= 10) / len(lens), sum(1 for x in lens if x > 15)))
print('by app:', dict(Counter(r['app'] for r in out_rows)))

# golden-file: re-render 5 stored rows from messages and compare to stored prompt
import random
random.seed(0)
if out_rows:
    for r in random.sample(out_rows, min(5, len(out_rows))):
        again = render_prompt(r['messages'], tok, thinking=True, add_generation_prompt=False)
        assert again == r['prompt'], 'golden-file mismatch row %d' % r['src_row']
    print('golden-file: %d/%d re-renders byte-identical to stored prompt  OK'
          % (min(5, len(out_rows)), min(5, len(out_rows))))
