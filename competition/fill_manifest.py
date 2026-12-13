import re

p = 'submission.yaml'
s = open(p, encoding='utf-8').read()

def sub(old, new):
    global s
    assert old in s, 'missing: %r' % old[:70]
    s = s.replace(old, new, 1)

# ---- section 1: what this is (title/description stay close to the work actually done)
sub('  hardware: "H200"      # GPU type you measured on',
    '  hardware: "RTX 6000 PRO"      # GPU type you measured on')
sub('  minutes: 30     # how long the command takes on that hardware',
    '  minutes: 25     # measured: 24 tasks x 3 seeds on one RTX PRO 6000')

# ---- section 3: what we measured
sub('  baseline: EVAL_BASE    # headline number WITHOUT your change (base commit, or the base model)',
    '  baseline: 0.250   # base openai/gpt-oss-20b, 18/72 task-seeds')
sub('  value: EVAL_ADAPTER    # the same WITH it',
    '  value: 0.250      # TODO_FILL_AT_END')
sub('  conditions: "openai/gpt-oss-20b bf16, 1x RTX PRO 6000 (eval) / 1x H200 (train), temperature 0.6, top_p 0.95, seeds 1,2,3, 24 turns, identical prompts, per-app container reset before each batch; eval data: 24 tasks, 3 app families unseen in training"',
    '  conditions: "openai/gpt-oss-20b bf16 served by vLLM 0.85 gpu_memory_utilization on 1x RTX PRO 6000 '
    '(training: 1x RTX PRO 6000, blackwell-1.3.0 image); temperature 0.6, top_p 0.95, 24 turns, seeds 1,2,3, '
    'identical prompts; the three targets are served from a frozen recorded snapshot '
    '(fixtures/replay_cache.json.gz) so both sides see byte-identical evidence; eval data: 24 tasks over 3 app '
    'families unseen in training (BodgeIt, WebGoat, generated Flask app; 2 negative controls each)"')

# ---- section 5: post-training
sub('''  command: "hf jobs run --detach --flavor h200 --secrets HF_TOKEN -v hf://buckets/kunalkushwaha/halo-runs:/outputs -v hf://datasets/kunalkushwaha/appsec-trajectories-qwen:/data:ro public.ecr.aws/whitecircle/halo:blackwell-1.3.0 -- halo launch sft /data/halo-gptoss-v4.yaml"           # the training command you ran. Its seed goes in result.seed.''',
    '''  command: "hf jobs run --detach --flavor rtx-pro-6000 --secrets HF_TOKEN -v hf://datasets/kunalkushwaha/appsec-trajectories-qwen:/data:ro public.ecr.aws/whitecircle/halo:blackwell-1.3.0 -- bash -c 'cp -r /data/sft /work/sft && halo launch sft /work/sft/halo-gptoss-v4.yaml'"           # the training command you ran. Its seed goes in result.seed.''')
sub('  eval_data: "kunalkushwaha/appsec-trajectories-qwen (evalcode/eval_prompts.jsonl, 24 held-out tasks)"',
    '  eval_data: "competition/appsec_inspect/evaldata/eval_prompts.jsonl (24 held-out tasks) + fixtures/replay_cache.json.gz (frozen target snapshot); also mirrored on kunalkushwaha/appsec-trajectories-qwen"')

# ---- section 7
sub('artifacts: []       # paths with logs, traces or profiles',
    'artifacts: ["competition/appsec_inspect/data/eval_report.json", '
    '"competition/appsec_inspect/data/eval_report.jsonl"]       # paths with logs, traces or profiles')
sub('agents: []          # coding agents used: - {name: "Claude Code", model: "..."}',
    'agents: [{name: "Mistral Vibe", model: "mistral-large"}]          # coding agents used')
sub('notes: ""           # free form: anything else the judges should know',
    'notes: "The eval command needs no Docker, no network to the targets and no API tokens: the three apps are '
    'served from a response snapshot recorded off the live containers (record_fixtures.py), so the base model and '
    'the adapter are scored on byte-identical evidence. Peak memory footprint of one command: base model bf16 + '
    'a 33 MB snapshot."           # free form: anything else the judges should know')
sub('limitations: ""     # free form: where it does not help, what it costs, what you did not test',
    'limitations: "24 tasks over 3 app families: one task is 4 points, so a single swing moves the number a lot, '
    'and the two negative controls per app are a small sample. WebGoat needs a session and its lesson pages are '
    'rendered client-side, so replay covers its lesson endpoints only. The snapshot answers a request it recorded; '
    'a request no episode ever made falls back to the same path without its query, then to the app\'s recorded 404. '
    'Assessment is defensive and non-destructive: no persistence, no DoS, no database resets. Most remaining '
    'failures are protocol failures (the model runs out of turns without writing a report) rather than wrong '
    'findings; the report-completion rate is in the per-task rows."           # free form: where it does not help, what it costs, what you did not test')

open(p, 'w', encoding='utf-8', newline='').write(s)

import yaml
d = yaml.safe_load(open(p, encoding='utf-8'))
tmpl = yaml.safe_load(open(p + '.bak-ftinkling', encoding='utf-8'))
print('keys equal to template:', sorted(d) == sorted(tmpl))
print('run:', d['run'])
print('result:', {k: d['result'][k] for k in ('baseline', 'value', 'repeats', 'seed')})
print('extra:', d['extra'])
