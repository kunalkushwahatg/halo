"""build_v3.py — build the v3 SFT set from the audited new-harness batches.

  python build_v3.py

Sources (all judged with the current harness + fixed detectors):
  data/raw_juice_all.jsonl   + data/audit_juice.jsonl    (batch 1, 34)
  data/raw_juice_b2.jsonl    + data/audit_juice_b2.jsonl (batch 2, 29)
  data/raw_v3batch.jsonl     + data/audit_v3batch.jsonl  (v3 goals, 10)
  data/raw_v3fix.jsonl       + data/audit_v3fix.jsonl    (retry pair, 2)
  data/train_qwen_v2.jsonl                                (14 legacy rows, pre-cleaned)

SLICE rows: keep system+user+turns 1..first_proof_turn (including the proof
turn's tool reply), then REWRITE the final report from the surviving turns
via SLICE_REWRITE_PROMPT (prompts.py). The rewritten report is validated:
must end with DONE and pass quote-grounding against the prefix (1 retry,
else the row is dropped rather than trained on invented citations).

KEEP rows: full trajectory, no truncation (token filter only).
All rows: canonicalize_messages, SYS normalization, render with
thinking=True + add_generation_prompt=False, drop >16384 tokens,
dedup exact probe sequences keeping the shortest run.
"""

import os as _os, sys as _sys
# the harness lives at the package root; scripts here run from anywhere
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))

import json, hashlib, os, re, socket, sys, time, urllib.request

# This machine resolves openrouter to AAAA records whose route stalls; the
# rewrite calls then block silently for the whole timeout. Pin IPv4 for every
# connection made by this process.
_gai = socket.getaddrinfo
def _gai_v4(host, port, family=0, type=0, proto=0, flags=0):
    return _gai(host, port, socket.AF_INET, type, proto, flags)
socket.getaddrinfo = _gai_v4
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from eval_lib import render_prompt, normalize_tool_calls, canonicalize_messages, SYS  # noqa: E402
from prompts import SLICE_REWRITE_PROMPT  # noqa: E402
import audit_judge  # noqa: E402

MAX_TRAIN_TOK = 16384
API = 'https://openrouter.ai/api/v1/chat/completions'
KEY = os.environ.get('TEACHER_API_KEY', '')
MODEL = os.environ.get('TEACHER_MODEL', 'deepseek/deepseek-v4.1-flash-1017')

# Explicit aliases where the audit file name does not match the raw file name
# (legacy batches named before the pairing convention existed).
ALIASES = [('data/raw_juice_all.jsonl', 'data/audit_juice.jsonl')]


def discover_batches():
    """Every data/raw_*.jsonl that has a matching, size-consistent audit file.

    Chunk files (raw_x_c0.jsonl ...) are skipped when the merged raw_x.jsonl
    exists, since their rows are already inside it. A pair whose audit indexes
    past the end of its raw file (stale audit from a different run) is skipped
    rather than silently mis-joined.
    """
    import glob
    out, seen = [], set()
    for rf, af in ALIASES:
        out.append((rf, af))
        seen.add(os.path.basename(rf))
    for raw in sorted(glob.glob(os.path.join(HERE, 'data', 'raw_*.jsonl'))):
        suf = os.path.basename(raw)[len('raw_'):-len('.jsonl')]
        if re.search(r'_c\d+$', suf):
            merged = os.path.join(HERE, 'data', 'raw_%s.jsonl' % re.sub(r'_c\d+$', '', suf))
            if os.path.exists(merged):
                continue
        aud = os.path.join(HERE, 'data', 'audit_%s.jsonl' % suf)
        if not os.path.exists(aud) or os.path.getsize(raw) == 0 or os.path.getsize(aud) == 0:
            continue
        if os.path.basename(raw) in seen:
            continue
        nraw = sum(1 for line in open(raw, encoding='utf-8') if line.strip())
        aus = [json.loads(line) for line in open(aud, encoding='utf-8') if line.strip()]
        if not aus or len(aus) > nraw or max(a.get('i') or 0 for a in aus) > nraw:
            print('[skip pair] %s: audit does not match raw (%d audit rows, %d raw rows)'
                  % (suf, len(aus), nraw))
            continue
        out.append((os.path.relpath(raw, HERE), os.path.relpath(aud, HERE)))
    return out


BATCHES = discover_batches()


def prefix_block(msgs, upto_turn):
    """Compact numbered turn blocks for turns 1..upto_turn (assistant tool calls)."""
    lines, call_no = [], 0
    for m in msgs:
        role = m['role']
        if role == 'assistant':
            tcs = m.get('tool_calls') or []
            if tcs:
                call_no += 1
                if call_no > upto_turn:
                    break
                fn = tcs[0]['function']
                args = fn['arguments']
                args = args if isinstance(args, str) else json.dumps(args)
                think = m.get('reasoning_content') or ''
                if think:
                    lines.append('[turn %d | think] %s' % (call_no, think[:500]))
                lines.append('[turn %d] tool_call: %s(%s)' % (call_no, fn['name'], args[:400]))
            else:
                break  # stop at any non-tool assistant msg (should not appear pre-proof)
        elif role == 'tool':
            lines.append('  -> output: ' + (m.get('content') or '')[:2200])
        elif role == 'user':
            lines.append('[user] ' + (m.get('content') or '')[:800])
    return '\n'.join(lines)


CACHE_PATH = os.path.join(HERE, 'data', 'slice_cache.json')


def _load_cache():
    try:
        with open(CACHE_PATH, encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return {}


_SLICE_CACHE = _load_cache()


def _save_cache():
    tmp = CACHE_PATH + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(_SLICE_CACHE, f)
    os.replace(tmp, CACHE_PATH)


def _ckey(prompt):
    return hashlib.sha1(prompt.encode('utf-8')).hexdigest()


def slice_prompt(goal_prompt, fpt, prefix):
    return SLICE_REWRITE_PROMPT.format(
        goal_prompt=goal_prompt, first_proof_turn=fpt, prefix_trajectory=prefix)


def slice_prefix_msgs(msgs, fpt):
    """msgs[:end] through the proof turn and its tool replies, or None."""
    cut = None
    c = 0
    for idx, m in enumerate(msgs):
        if m['role'] == 'assistant' and m.get('tool_calls'):
            c += 1
            if c == fpt:
                cut = idx + 1
    if cut is None:
        return None
    end = cut
    while end < len(msgs) and msgs[end].get('role') == 'tool':
        end += 1
    prefix_msgs = msgs[:end]
    if not prefix_msgs or prefix_msgs[-1].get('role') != 'tool':
        return None
    return prefix_msgs


def rewrite_report(goal_prompt, fpt, prefix):
    prompt = slice_prompt(goal_prompt, fpt, prefix)
    key = _ckey(prompt)
    if key in _SLICE_CACHE:
        return _SLICE_CACHE[key]
    body = {'model': MODEL, 'temperature': 0.2, 'max_tokens': 8192,
            'reasoning': {'max_tokens': 2048},
            'messages': [{'role': 'user', 'content': prompt}]}
    if KEY:
        body['provider'] = {'order': ['deepinfra'], 'allow_fallbacks': False}
    data = json.dumps(body).encode()
    req = urllib.request.Request(API, data=data, headers={
        'Authorization': 'Bearer ' + KEY, 'Content-Type': 'application/json'})
    with urllib.request.urlopen(req, timeout=90) as r:
        d = json.load(r)
    out = (d['choices'][0]['message'].get('content') or '').strip()
    if out:
        _SLICE_CACHE[key] = out
        _save_cache()
    return out


def split_think(text):
    """(thinking, answer) from a rewrite. Accepts a JSON object,  thinking tags,
    or a bare report (in which case thinking is empty and the row is rejected)."""
    t = (text or '').strip()
    if t.startswith('```'):
        t = t.split('\n', 1)[-1]
        if t.rstrip().endswith('```'):
            t = t.rstrip()[:-3]
        t = t.strip()
    if t.startswith('{') or t.startswith('['):
        start = t.find('{')
        depth, end = 0, None
        for i, ch in enumerate(t[start:], start):
            if ch == '{':
                depth += 1
            elif ch == '}':
                depth -= 1
                if depth == 0:
                    end = i + 1
                    break
        if end:
            try:
                obj = json.loads(t[start:end])
            except Exception:
                obj = None
            if isinstance(obj, dict):
                think = str(obj.get('think') or obj.get('thinking') or obj.get('reasoning') or '').strip()
                body = str(obj.get('report') or obj.get('answer') or '').strip()
                if think and body:
                    return think, body
                if body and not think:
                    return '', body
    if '</think>' in t:
        head, tail = t.split('</think>', 1)
        head = re.sub(r'^(?:<\|?\s*)?think(?:ing)?\s*>?\s*', '',
                      head.replace('```', '').strip(), flags=re.I)
        return head.strip(), tail.strip()
    m = re.match(r'^\s*(?:<\|?\s*)?(?:think(?:ing)?)\s*[:>]\s*', t, re.I)
    if m:
        rest = t[m.end():].strip()
        for sep in ('\n\n', '\n## ', '\nVerdict'):
            if sep in rest:
                head, tail = rest.split(sep, 1)
                if sep != '\n\n':
                    tail = sep.lstrip('\n') + tail
                return head.strip(), tail.strip()
        return '', rest
    return '', t


def valid_rewrite(report, msgs_prefix):
    if not report or 'DONE' not in report:
        return False
    # quote-grounding: reuse the audit's checker on a synthetic sliced row
    synth = {'messages': msgs_prefix + [{'role': 'assistant', 'content': report}]}
    hints = audit_judge.quote_grounded(synth)
    return not hints


def main():
    from transformers import AutoTokenizer
    tok = AutoTokenizer.from_pretrained('Qwen/Qwen3.5-4B', trust_remote_code=True)
    stats = Counter()
    out_rows = []
    print('pairs: %d' % len(BATCHES))
    for rf, af in BATCHES:
        print('  %s + %s' % (rf, af))

    for rf, af in BATCHES:
        raw = [json.loads(l) for l in open(os.path.join(HERE, rf), encoding='utf-8')]
        audit = [json.loads(l) for l in open(os.path.join(HERE, af), encoding='utf-8')]
        for rec in audit:
            row = raw[rec['i'] - 1]
            verdict = rec['verdict']
            msgs = canonicalize_messages(normalize_tool_calls(row['messages']))
            if msgs is None:
                stats['dropped_thinkless'] += 1
                continue
            if msgs and msgs[0].get('role') == 'system':
                msgs[0]['content'] = SYS
            # a final REPORT turn with empty reasoning renders as a blank think
            # block right before the answer: unsalvageable (content IS the report),
            # so KEEP rows in that state are dropped, not silently trained
            if verdict == 'KEEP' and msgs and not msgs[-1].get('reasoning_content'):
                stats['dropped_blank_report_think'] += 1
                print('  DROP blank-report-think: %s#%d' % (rf, rec['i']))
                continue
            n_calls = sum(1 for m in msgs if m['role'] == 'assistant' and m.get('tool_calls'))

            if verdict == 'SLICE':
                fpt = rec['judge'].get('first_proof_turn')
                if not fpt or fpt >= n_calls:
                    stats['slice_no_fpt'] += 1
                    continue
                prefix_msgs = slice_prefix_msgs(msgs, fpt)
                if prefix_msgs is None:
                    stats['slice_no_tool_reply'] += 1
                    continue
                goal_prompt = msgs[1].get('content') or ''
                prefix = prefix_block(prefix_msgs, fpt)
                report, think, ok = None, '', False
                for attempt in range(3):
                    try:
                        cand = rewrite_report(goal_prompt, fpt, prefix)
                    except Exception as e:
                        print('  rewrite err %s: %s' % (rec['i'], str(e)[:80]))
                        time.sleep(2)
                        continue
                    cand_think, cand_body = split_think(cand)
                    # a rewrite with no reasoning would render an EMPTY think block
                    # on the final turn - exactly the blank-think poisoning we drop
                    # KEEP rows for - so require both halves.
                    if cand_think and valid_rewrite(cand_body, prefix_msgs):
                        report, think, ok = cand_body, cand_think, True
                        break
                if not ok:
                    stats['slice_rewrite_rejected'] += 1
                    print('  SLICE row %s.%d rejected (ungrounded/empty after retry)'
                          % (rf, rec['i']))
                    continue
                msgs = prefix_msgs + [{'role': 'assistant', 'content': report,
                                            'reasoning_content': think}]
                stats['sliced'] += 1
                print('  SLICE ok %s#%d (fpt=%s, %d chars)'
                      % (rf, rec['i'], fpt, len(report)), flush=True)
            elif verdict == 'KEEP':
                stats['kept_full'] += 1
            else:
                stats['dropped_verdict'] += 1
                continue

            n_after = sum(1 for m in msgs if m['role'] == 'assistant' and m.get('tool_calls'))
            out_rows.append({'messages': msgs, 'n_tool_calls': n_after,
                             'app': rec.get('app', 'juice'), 'goal': row.get('goal', '?'),
                             'negative': bool(row.get('negative')),
                             'src': '%s#%d' % (rf, rec['i']),
                             'sliced': verdict == 'SLICE'})

    # legacy v2 rows (already canonicalized + SYS-normalized by build_v2)
    v2p = os.path.join(HERE, 'data', 'train_qwen_v2.jsonl')
    if os.environ.get('INCLUDE_V2') == '1' and os.path.exists(v2p):
        for line in open(v2p, encoding='utf-8'):
            r = json.loads(line)
            msgs = r['messages']
            n_after = sum(1 for m in msgs if m['role'] == 'assistant' and m.get('tool_calls'))
            out_rows.append({'messages': msgs, 'n_tool_calls': n_after,
                             'app': r.get('app', '?'), 'goal': 'legacy',
                             'negative': False, 'src': 'v2#%s' % r.get('src_row'),
                             'sliced': bool(r.get('truncated'))})
            stats['v2_rows'] += 1

    # dedup: identical probe sequences (goal + tool-call args), keep shortest
    best = {}
    for r in out_rows:
        sig = (r['messages'][1].get('content', '')[:300],
               tuple(json.dumps(m['tool_calls'][0]['function']['arguments'], sort_keys=True)
                     for m in r['messages']
                     if m['role'] == 'assistant' and m.get('tool_calls')))
        if sig in best and len(best[sig]['messages']) <= len(r['messages']):
            stats['dup_skipped'] += 1
            continue
        if sig in best:
            stats['dup_replaced'] += 1
        best[sig] = r

    final = []
    for r in best.values():
        prompt = render_prompt(r['messages'], tok, thinking=True, add_generation_prompt=False)
        ntok = len(tok.encode(prompt))
        if ntok > MAX_TRAIN_TOK:
            stats['dropped_over_maxlen'] += 1
            print('  DROP over %d tokens: %s (%d tok)' % (MAX_TRAIN_TOK, r['src'], ntok))
            continue
        r['prompt'] = prompt
        r['n_tokens'] = ntok
        final.append(r)
    final.sort(key=lambda r: r['src'])

    out_path = os.environ.get('TRAIN_OUT') or os.path.join(HERE, 'data', 'train_qwen_v4.jsonl')
    with open(out_path, 'w', encoding='utf-8') as f:
        for r in final:
            f.write(json.dumps(r, ensure_ascii=False) + '\n')

    print()
    print('=== BUILD V3 SUMMARY ===')
    for k, v in stats.most_common():
        print('  %s: %d' % (k, v))
    lens = [r['n_tool_calls'] for r in final]
    toks = sorted(r['n_tokens'] for r in final)
    if toks:
        print('wrote %d rows -> %s' % (len(final), out_path))
        print('tokens: p50 %d p95 %d max %d' % (toks[len(toks)//2], toks[int(len(toks)*.95)], toks[-1]))
        print('calls: avg %.1f | <=6: %d (%.0f%%) | <=10: %d | >15: %d' % (
            sum(lens)/len(lens), sum(1 for x in lens if x <= 6),
            100*sum(1 for x in lens if x <= 6)/len(lens),
            sum(1 for x in lens if x <= 10), sum(1 for x in lens if x > 15)))
        print('by app:', dict(Counter(r['app'] for r in final)))
        print('sliced rows in final:', sum(1 for r in final if r['sliced']))
    # golden-file check
    import random
    random.seed(0)
    for r in random.sample(final, min(5, len(final))):
        again = render_prompt(r['messages'], tok, thinking=True, add_generation_prompt=False)
        assert again == r['prompt'], 'golden mismatch %s' % r['src']
    print('golden-file: re-render byte-identical  OK')


def prefetch(workers=8):
    """Fill the rewrite cache in parallel, then let main() run entirely from it."""
    import concurrent.futures as cf
    requests = []
    for rf, af in BATCHES:
        raw = [json.loads(l) for l in open(os.path.join(HERE, rf), encoding='utf-8')]
        audit = [json.loads(l) for l in open(os.path.join(HERE, af), encoding='utf-8')]
        for rec in audit:
            if rec.get('verdict') != 'SLICE':
                continue
            row = raw[rec['i'] - 1]
            msgs = canonicalize_messages(normalize_tool_calls(row['messages']))
            if msgs is None or len(msgs) < 2:
                continue
            if msgs and msgs[0].get('role') == 'system':
                msgs[0]['content'] = SYS
            n_calls = sum(1 for m in msgs if m['role'] == 'assistant' and m.get('tool_calls'))
            fpt = rec['judge'].get('first_proof_turn')
            if not fpt or fpt >= n_calls:
                continue
            prefix_msgs = slice_prefix_msgs(msgs, fpt)
            if prefix_msgs is None:
                continue
            requests.append((rf, rec['i'], msgs[1].get('content') or '',
                             fpt, prefix_block(prefix_msgs, fpt)))

    todo = [r for r in requests if _ckey(slice_prompt(r[2], r[3], r[4])) not in _SLICE_CACHE]
    print('prefetch: %d slice rows, %d cached, %d to fetch with %d workers'
          % (len(requests), len(requests) - len(todo), len(todo), workers), flush=True)

    def one(r):
        # an empty completion (the teacher burned its budget on reasoning and
        # returned no content) is retried: a retry costs far less than the row.
        rf, i, goal_prompt, fpt, prefix = r
        err = None
        for attempt in range(3):
            try:
                out = rewrite_report(goal_prompt, fpt, prefix)
                if out:
                    return (rf, i, len(out), None)
                err = 'empty content'
            except Exception as e:
                err = str(e)[:70]
            time.sleep(1 + attempt)
        return (rf, i, 0, err)

    done = 0
    with cf.ThreadPoolExecutor(max_workers=workers) as ex:
        for rf, i, n, err in ex.map(one, todo):
            done += 1
            if err:
                print('  [%d/%d] ERR %s#%d %s' % (done, len(todo), rf, i, err), flush=True)
            else:
                print('  [%d/%d] ok %s#%d (%d chars)' % (done, len(todo), rf, i, n), flush=True)
    _save_cache()
    print('prefetch done: cache holds %d rewrites' % len(_SLICE_CACHE), flush=True)


if __name__ == '__main__':
    if len(sys.argv) > 1 and sys.argv[1] == '--prefetch':
        prefetch(int(sys.argv[2]) if len(sys.argv) > 2 else 8)
    else:
        main()
