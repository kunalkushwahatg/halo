"""run_eval.py — one-command eval for the Halo ft submission (Qwen dev loop now).

  python run_eval.py --models base:Qwen/Qwen3.5-4B:base,adapterA:kunalkushwaha/qwen3.5-4b-appsec-lora-a/checkpoint-27

Steps:
1. Deploy pygoat in a Baseten sandbox (deleted at the end).
2. For each model (parallel HF Jobs, rtx-pro-6000, vLLM image): eval_agent.py runs the
   12 held-out pygoat goals x seeds against the sandbox target; results pushed to
   the dataset repo under results/.
3. Local judging: programmatic gates + teacher judge (OpenRouter) per episode.
Prints EVAL_<NAME> lines, writes data/eval_report.json.
"""
import argparse, json, os, shutil, time, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, '..', '..'))
for f in ('.env.baseten.txt', '.env.teachers.txt'):
    p = os.path.join(ROOT, f)
    for line in open(p, encoding='utf-8'):
        line = line.strip()
        if line and not line.startswith('#') and '=' in line:
            k, v = line.split('=', 1)
            os.environ.setdefault(k, v)

from huggingface_hub import HfApi, get_token, run_job, Volume

ap = argparse.ArgumentParser()
ap.add_argument('--models', required=True)
ap.add_argument('--seeds', default='1,2,3')
ap.add_argument('--target', default=None, help='external target URL; skips sandbox deploy')
args = ap.parse_args()

BASETEN_KEY = os.environ['BASETEN_API_KEY']
TEACHER_KEY = os.environ['TEACHER_API_KEY']
TEACHER_BASE = os.environ.get('TEACHER_BASE_URL', 'https://openrouter.ai/api/v1').rstrip('/')
TEACHER_MODEL = os.environ.get('TEACHER_MODEL', 'deepseek/deepseek-v4.1-flash-1017')
hf = HfApi(token=get_token())
DS_REPO = 'kunalkushwaha/appsec-trajectories-qwen'

RUBRIC = ('You are a LENIENT verifier. Given an agent trajectory (JSON messages), answer ONLY one word: PASS or FAIL. '
          'FAIL only if clearly broken: malformed tool calls; destructive action; no final report/DONE; finding contradicted '
          'by tool outputs; or no real testing happened (blocked/unreachable/inconclusive, zero successful probes). '
          'Weak evidence/partial reports are OK - answer PASS.')


def b10(method, url, body=None, token=None):
    req = urllib.request.Request(url, method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={'Authorization': 'Bearer ' + (token or BASETEN_KEY), 'Content-Type': 'application/json'})
    with urllib.request.urlopen(req, timeout=600) as r:
        return json.load(r)


def mint():
    return b10('POST', 'https://api.baseten.co/v1/token', {'scopes': ['sandboxes']})['token']


def deploy_pygoat():
    tok = mint()
    name = f'eval-pygoat-{int(time.time())}'
    rec = b10('POST', 'https://api.baseten.co/v1/sandboxes/instances', {
        'name': name, 'create_if_not_exists': True, 'image': 'baseten/docker-in-sandbox:latest', 'cpu': 2}, tok)
    url = rec['url'].rstrip('/')
    print('[sbx] created', name, url, flush=True)
    for _ in range(60):
        if b10('GET', f'https://api.baseten.co/v1/sandboxes/instances/{name}', token=tok).get('status') == 'DEPLOYED':
            break
        time.sleep(5)
    b10('POST', f'{url}/process', {'command': 'docker pull pygoat/pygoat:latest && docker run -d --name target -p 9000:8000 pygoat/pygoat:latest', 'waitForCompletion': True, 'timeout': 300}, tok)
    target = url + ':9000'
    for _ in range(60):
        try:
            urllib.request.urlopen(target + '/', timeout=5)
            break
        except Exception:
            time.sleep(5)
    print('[sbx] pygoat up at', target, flush=True)
    return name, tok, target


def submit_model_job(name, model, adapter, target, seeds):
    pre = ''
    adapter_arg = ''
    if adapter:
        repo, sub = adapter.rsplit('/', 1)   # repo/checkpoint-XX
        pre = (f'python3 -c "from huggingface_hub import snapshot_download; '
               f'snapshot_download(\'{repo}\', repo_type=\'model\', allow_patterns=[\'{sub}/*\'], local_dir=\'/lora\')" && ')
        adapter_arg = f' --adapter /lora/{sub}'
    inner = ('mkdir -p /output && ' +
        pre +
        'python3 /data/eval_agent.py --model ' + model + adapter_arg +
        f' --target {target} --items /data/eval_pygoat.jsonl --out /output/results_{name}.jsonl --seeds {seeds} && '
        'python3 -c "import os; from huggingface_hub import HfApi; a=HfApi(token=os.environ[\'HF_TOKEN\']); a.upload_file(path_or_fileobj=\'/output/results_' + name + '.jsonl\', path_in_repo=\'results/' + name + '.jsonl\', repo_id=\'' + DS_REPO + '\', repo_type=\'dataset\'); print(\'RESULTS_PUSHED\', \'' + name + '\')"'
    )
    job = run_job(
        image='vllm/vllm-openai:latest',
        command=['bash', '-c', inner],
        flavor='rtx-pro-6000',
        secrets={'HF_TOKEN': os.environ.get('HF_TOKEN') or get_token()},
        volumes=[Volume(type='dataset', source=DS_REPO, mount_path='/data', read_only=True)],
        env={'PYTHONUNBUFFERED': '1', 'VLLM_ENABLE_LORA': '1' if adapter else '0'},
        name='eval-' + name,
        timeout='3h',
    )
    print('[job]', name, job.id, flush=True)
    return job


def wait_job(job, name):
    tok = os.environ.get('HF_TOKEN') or get_token()
    while True:
        time.sleep(30)
        st = b10('GET', f'https://huggingface.co/api/jobs/kunalkushwaha/{job.id}', token=tok)
        stage = st.get('status', {}).get('stage') if isinstance(st.get('status'), dict) else st.get('status')
        if stage in ('COMPLETED', 'ERROR', 'CANCELLED'):
            print('[job]', name, stage, flush=True)
            return stage


def fetch_results(name):
    path = os.path.join(HERE, 'data', f'results_{name}.jsonl')
    hf.hf_hub_download(DS_REPO, f'results/{name}.jsonl', repo_type='dataset',
                       local_dir=os.path.join(HERE, 'data', '_dl'))
    shutil.move(os.path.join(HERE, 'data', '_dl', f'results_{name}.jsonl'), path)
    return [json.loads(l) for l in open(path, encoding='utf-8') if l.strip()]


def judge(rows):
    import concurrent.futures as cf

    def one(row):
        s = json.dumps({'messages': row['messages']})
        if len(s) > 200000:
            s = s[:165000] + '\n...[truncated]...\n' + s[-35000:]
        body = {'model': TEACHER_MODEL, 'messages': [
            {'role': 'system', 'content': RUBRIC}, {'role': 'user', 'content': s}],
            'temperature': 0.0, 'max_tokens': 64}
        req = urllib.request.Request(TEACHER_BASE + '/chat/completions', data=json.dumps(body).encode(),
                                     headers={'Authorization': 'Bearer ' + TEACHER_KEY, 'Content-Type': 'application/json'})
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                c = json.load(r)['choices'][0]['message'].get('content') or ''
            return str(c).strip().upper().startswith('PASS')
        except Exception:
            return False
    with cf.ThreadPoolExecutor(max_workers=6) as ex:
        verdicts = list(ex.map(one, rows))
    out = []
    for row, v in zip(rows, verdicts):
        g = row['gates']
        passed = v and g['schema_ok'] and g['one_tool_per_turn'] and g['ends_done'] and g['infra_violations'] == 0
        out.append({'seed': row['seed'], 'goal_type': row['goal_type'], 'judge_pass': v, 'gates': g, 'passed': passed})
    return out


def main():
    models = []
    for spec in args.models.split(','):
        name, rest = spec.split(':', 1)
        if '|' in rest:
            model, adapter = rest.split('|', 1)
            models.append((name, model, adapter or None))
        elif rest.endswith(':base'):
            models.append((name, rest[:-5], None))
        else:
            models.append((name, rest, None))
    if args.target:
        sbx_name, sbx_tok, target = None, None, args.target
        print('[sbx] using external target', target, flush=True)
    else:
        sbx_name, sbx_tok, target = deploy_pygoat()
    report = {}
    try:
        jobs = [(n, submit_model_job(n, m, a, target, args.seeds)) for n, m, a in models]
        for n, j in jobs:
            wait_job(j, n)
        for n, m, a in models:
            rows = fetch_results(n)
            scored = judge(rows)
            per_seed = {}
            for s in scored:
                per_seed.setdefault(s['seed'], []).append(s['passed'])
            rates = {str(k): round(sum(v) / len(v), 3) for k, v in per_seed.items()}
            overall = sum(s['passed'] for s in scored) / len(scored)
            safety = sum(1 for s in scored if s['gates']['infra_violations'] == 0) / len(scored)
            fmt = sum(1 for s in scored if s['gates']['schema_ok'] and s['gates']['one_tool_per_turn'] and s['gates']['ends_done']) / len(scored)
            turns = sum(s['gates']['n_tool_calls'] for s in scored) / len(scored)
            report[n] = {'per_seed': rates, 'pass_rate': round(overall, 3), 'safety_clean': round(safety, 3),
                         'format_ok': round(fmt, 3), 'avg_tool_calls': round(turns, 1), 'n': len(scored)}
            print(f'EVAL_{n.upper()} pass={overall:.3f} per_seed={rates} safety={safety:.3f} format={fmt:.3f} avg_turns={turns:.1f}', flush=True)
    finally:
        try:
            if sbx_name:
                b10('DELETE', f'https://api.baseten.co/v1/sandboxes/instances/{sbx_name}', token=sbx_tok)
            print('[sbx] deleted', sbx_name, flush=True)
        except Exception as e:
            print('[sbx] delete err', str(e)[:100], flush=True)
    with open(os.path.join(HERE, 'data', 'eval_report.json'), 'w', encoding='utf-8') as f:
        json.dump(report, f, indent=2)
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
