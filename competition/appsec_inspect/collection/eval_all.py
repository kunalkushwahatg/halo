"""eval_all.py — submit base + adapters, wait, fetch, judge, report.

  python eval_all.py --target https://... --seeds 1,2,3 --max_turns 40

Capability  = strict teacher-judge verdict (+ zero infra violations)
Compliance  = schema_ok & one_tool_per_turn & ends_done  (reported, not required)

The judge runs a STRICT rubric (judge_core) with a model family different from
the teacher by default (JUDGE_MODEL env, default openai/gpt-oss-120b).
NOTE: the HF job mounts eval_agent.py/eval_lib.py from the dataset repo —
re-upload them after any local harness change or the job runs the old code.
"""

import os as _os, sys as _sys
# the harness lives at the package root; scripts here run from anywhere
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))

import argparse, json, os, sys, time
from huggingface_hub import HfApi, get_token, hf_hub_download, run_job, Volume

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, '..', '..'))
for f in ('.env.teachers.txt', '.env.baseten.txt'):
    p = os.path.join(ROOT, f)
    if not os.path.exists(p):
        continue
    for line in open(p, encoding='utf-8'):
        line = line.strip()
        if line and not line.startswith('#') and '=' in line:
            k, v = line.split('=', 1)
            os.environ.setdefault(k, v)

from judge_core import stage, judge_one, summarize  # noqa: E402

DS = 'kunalkushwaha/appsec-trajectories-qwen'
HF_USER = os.environ.get('HF_USER', 'kunalkushwaha')
TOK = os.environ.get('HF_TOKEN') or get_token()
TEACHER_KEY = os.environ.get('TEACHER_API_KEY')
TEACHER_BASE = os.environ.get('TEACHER_BASE_URL', 'https://openrouter.ai/api/v1').rstrip('/')
JUDGE_MODEL = os.environ.get('JUDGE_MODEL', 'openai/gpt-oss-120b')

ap = argparse.ArgumentParser()
ap.add_argument('--target', required=True)
ap.add_argument('--seeds', default='1,2,3')
ap.add_argument('--max_turns', type=int, default=40)
ap.add_argument('--max_items', type=int, default=0)
ap.add_argument('--max_tokens', type=int, default=4096)
ap.add_argument('--no-thinking', action='store_true')
ap.add_argument('--items', default='eval_pygoat.jsonl')
ap.add_argument('--models', default='base:Qwen/Qwen3.5-4B|,'
                                    'adapterA:Qwen/Qwen3.5-4B|kunalkushwaha/qwen3.5-4b-appsec-lora-a/checkpoint-27,'
                                    'adapterC:Qwen/Qwen3.5-4B|kunalkushwaha/qwen3.5-4b-appsec-lora-c/checkpoint-30')
args = ap.parse_args()


def submit(name, model, adapter):
    pre = ''
    adapter_arg = ''
    if adapter:
        repo, sub = adapter.rsplit('/', 1)
        pre = (f"python3 -c \"from huggingface_hub import snapshot_download; "
               f"snapshot_download('{repo}', repo_type='model', allow_patterns=['{sub}/*'], local_dir='/lora')\" && ")
        adapter_arg = f' --adapter /lora/{sub}'
    inner = ('mkdir -p /output && ' + pre +
             f'python3 /data/eval_agent.py --model {model}{adapter_arg} --target {args.target.rstrip("/")} '
             f'--items /data/{args.items} --out /output/results_{name}.jsonl '
             f'--seeds {args.seeds} --max_turns {args.max_turns} --max_tokens {args.max_tokens} '
             f'--max_items {args.max_items} --push_repo {DS} --push_name {name}')
    if args.no_thinking:
        inner += ' --no-thinking'
    job = run_job(image='vllm/vllm-openai:latest', command=['bash', '-c', inner], flavor='rtx-pro-6000',
                  secrets={'HF_TOKEN': TOK},
                  volumes=[Volume(type='dataset', source=DS, mount_path='/data', read_only=True)],
                  env={'PYTHONUNBUFFERED': '1', 'VLLM_ENABLE_LORA': '1' if adapter else '0'},
                  name='ev-' + name, timeout='3h')
    print('[job]', name, job.id, flush=True)
    return job.id


def main():
    specs = []
    for spec in args.models.split(','):
        name, rest = spec.split(':', 1)
        model, _, adapter = rest.partition('|')
        specs.append((name, model, adapter or None))
    ids = [(n, submit(n, m, a)) for n, m, a in specs]
    for n, jid in ids:
        while True:
            st = stage(jid, TOK, HF_USER)
            print('[wait]', n, st, flush=True)
            if st in ('COMPLETED', 'ERROR', 'CANCELLED', 'UNKNOWN'):
                break
            time.sleep(30)
    import concurrent.futures as cf
    report = {}
    for n, jid in ids:
        try:
            p = hf_hub_download(DS, f'results/{n}.jsonl', repo_type='dataset',
                                local_dir=os.path.join(HERE, 'data', '_dl'), force_download=True)
            rows = [json.loads(l) for l in open(p, encoding='utf-8') if l.strip()]
        except Exception as e:
            print('[fail]', n, str(e)[:200], flush=True)
            continue
        if not rows:
            print('[fail]', n, 'no result rows', flush=True)
            continue
        with cf.ThreadPoolExecutor(max_workers=6) as ex:
            verdicts = list(ex.map(lambda r: judge_one(r, TEACHER_KEY, TEACHER_BASE, JUDGE_MODEL), rows))
        report[n] = summarize(n, rows, verdicts)
        with open(os.path.join(HERE, 'data', 'eval_report.json'), 'w', encoding='utf-8') as f:
            json.dump(report, f, indent=2)
    print('REPORT_WRITTEN', flush=True)


if __name__ == '__main__':
    main()
