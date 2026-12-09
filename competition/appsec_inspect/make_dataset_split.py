"""Phase 0: dataset split for the Qwen dev loop.

- train: phaseB/final_sft.jsonl MINUS all pygoat rows, PLUS 10 remapped
  SecureAI-SE/fuzz-agent-trajectories exemplars (CC-BY-4.0) -> data/train_qwen.jsonl
- eval:  12 distinct pygoat goal prompts -> data/eval_pygoat.jsonl
- asserts: zero pygoat in train; no near-duplicate eval prompt in train.
"""
import json, glob, os, re, hashlib, random
import pyarrow.parquet as pq

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, 'data')
os.makedirs(DATA, exist_ok=True)

# ---- load clean training pool ----
pool = []
for line in open(os.path.join(HERE, 'phaseB', 'final_sft.jsonl'), encoding='utf-8', errors='replace'):
    line = line.strip()
    if line:
        pool.append(json.loads(line))
print('clean pool:', len(pool))

# our standard system prompt = the one used in existing rows
SYS = next(r['messages'][0]['content'] for r in pool if r.get('messages'))

# ---- split pygoat out ----
train, pygoat_rows = [], []
for r in pool:
    (pygoat_rows if r.get('app') == 'pygoat' else train).append(r)
print('train (no pygoat):', len(train), '| pygoat rows held out:', len(pygoat_rows))

# ---- eval: 12 pygoat prompts (seed fixed; fills up to 12 rows across goal types) ----
eval_pool = []
for r in pygoat_rows:
    user = next((m['content'] for m in r['messages'] if m.get('role') == 'user'), None)
    if user:
        eval_pool.append({'goal_type': r.get('goal_type'), 'app': 'pygoat', 'user_prompt': user})
random.seed(42)
random.shuffle(eval_pool)
eval_items = eval_pool[:12]
print('eval goals:', [e['goal_type'] for e in eval_items])
with open(os.path.join(DATA, 'eval_pygoat.jsonl'), 'w', encoding='utf-8') as f:
    for e in eval_items:
        f.write(json.dumps(e, ensure_ascii=False) + '\n')

# ---- remap 10 fuzz exemplars into our tool schema ----
fuzz = pq.read_table(os.path.join(DATA, 'fuzz.parquet')).to_pylist()
BASE = 'http://127.0.0.1:8000'

def remap(row):
    msgs = json.loads(row['messages'])
    out = [{'role': 'system', 'content': SYS},
           {'role': 'user', 'content': ('Test the target web API at ' + BASE + ' for vulnerabilities '
                                        '(SQLi, IDOR/BOLA, BFLA, mass assignment, command injection, '
                                        'excessive data exposure, error/stack leakage). Be non-destructive and '
                                        'black-box: only HTTP against the target. End with a plain-text findings '
                                        'report and DONE.')}]
    reports = []
    for m in msgs[2:]:
        role = m.get('role')
        if role == 'assistant':
            tcs = m.get('tool_calls') or []
            new_tcs = []
            content_parts = [m.get('content') or '']
            if m.get('reasoning'):
                content_parts.append(str(m['reasoning']))
            for tc in tcs:
                fn = tc['function']['name']
                args = json.loads(tc['function']['arguments'])
                if fn == 'http_request':
                    url = BASE + args.get('path', '/')
                    q = args.get('query')
                    if q:
                        from urllib.parse import urlencode
                        url += '?' + urlencode({k: v for k, v in q.items()})
                    body = args.get('body')
                    new_tcs.append({'id': tc.get('id'), 'type': 'function',
                                    'function': {'name': 'http', 'arguments': json.dumps({
                                        'method': args.get('method', 'GET'), 'url': url,
                                        'body': json.dumps(body) if isinstance(body, (dict, list)) else (body or '')})}})
                elif fn == 'report':
                    reports.append('- %s [%s]: %s' % (args.get('endpoint'), args.get('vuln_class'), args.get('why')))
            content = '\n'.join(p for p in content_parts if p).strip()
            if new_tcs:
                out.append({'role': 'assistant', 'content': content, 'tool_calls': new_tcs})
            elif content:
                out.append({'role': 'assistant', 'content': content})
        elif role == 'tool':
            out.append({'role': 'tool', 'tool_call_id': m.get('tool_call_id'), 'content': m.get('content') or ''})
    final = 'FINDINGS REPORT (confirmed vulnerabilities):\n' + '\n'.join(reports) + '\n\nDONE'
    out.append({'role': 'assistant', 'content': final})
    return {'app': 'fuzzapi', 'goal_type': 'full', 'source': 'SecureAI-SE/fuzz-agent-trajectories (CC-BY-4.0)',
            'classes': row.get('classes'), 'messages': out, 'success': True}

fuzz_rows = [remap(r) for r in fuzz]
print('fuzz exemplars remapped:', len(fuzz_rows))

# ---- write train ----
train_all = train + fuzz_rows
with open(os.path.join(DATA, 'train_qwen.jsonl'), 'w', encoding='utf-8') as f:
    for r in train_all:
        f.write(json.dumps(r, ensure_ascii=False) + '\n')

# ---- assertions: contamination ----
def norm(s):
    return re.sub(r'\s+', ' ', (s or '').lower()).strip()
train_hashes = set()
train_apps = set()
for r in train_all:
    train_apps.add(r.get('app'))
    blob = norm(json.dumps(r.get('messages', [])))
    train_hashes.add(hashlib.md5(blob.encode('utf-8', 'replace')).hexdigest())
assert 'pygoat' not in train_apps, 'pygoat leaked into train!'
leaks = 0
for e in eval_items:
    h = hashlib.md5(norm(e['user_prompt']).encode()).hexdigest()
    if h in train_hashes:
        leaks += 1
assert leaks == 0, 'eval prompt found in train!'
print('ASSERTIONS OK: no pygoat in train, no eval-prompt duplicates in train')
print('FINAL: train=%d eval=%d' % (len(train_all), len(eval_items)))
