"""judge_eval.py — wait (with retries) then fetch + judge existing eval jobs.

  python judge_eval.py base:JOBID adapterA:JOBID ...
Job ids may be omitted (name-only) to judge whatever is already in the dataset repo.

Uses the SHARED strict judge from judge_core (same rubric, model, and report
fields as eval_all.py — no drifted copies).
"""
import json, os, sys, time
import concurrent.futures as cf

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, '..', '..'))
for f in ('.env.teachers.txt',):
    p = os.path.join(ROOT, f)
    if os.path.exists(p):
        for line in open(p, encoding='utf-8'):
            line = line.strip()
            if line and not line.startswith('#') and '=' in line:
                k, v = line.split('=', 1)
                os.environ.setdefault(k, v)

from huggingface_hub import get_token, hf_hub_download  # noqa: E402
from judge_core import stage, judge_one, summarize  # noqa: E402

DS = 'kunalkushwaha/appsec-trajectories-qwen'
HF_USER = os.environ.get('HF_USER', 'kunalkushwaha')
TOK = os.environ.get('HF_TOKEN') or get_token()
TKEY = os.environ.get('TEACHER_API_KEY')
TBASE = os.environ.get('TEACHER_BASE_URL', 'https://openrouter.ai/api/v1').rstrip('/')
JUDGE_MODEL = os.environ.get('JUDGE_MODEL', 'openai/gpt-oss-120b')


def main():
    specs = []
    for a in sys.argv[1:]:
        name, _, jid = a.partition(':')
        specs.append((name, jid or None))
    for n, jid in specs:
        if not jid:
            continue
        while True:
            st = stage(jid, TOK, HF_USER)
            print('[wait]', n, st, flush=True)
            if st in ('COMPLETED', 'ERROR', 'CANCELLED', 'UNKNOWN'):
                break
            time.sleep(30)
    path = os.path.join(HERE, 'data', 'eval_report.json')
    report = {}
    if os.path.exists(path):
        try:
            report = json.load(open(path, encoding='utf-8'))
        except Exception:
            report = {}
    for n, _ in specs:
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
            verdicts = list(ex.map(lambda r: judge_one(r, TKEY, TBASE, JUDGE_MODEL), rows))
        report[n] = summarize(n, rows, verdicts)
        json.dump(report, open(path, 'w', encoding='utf-8'), indent=2)
    print('REPORT_WRITTEN', flush=True)


if __name__ == '__main__':
    main()
