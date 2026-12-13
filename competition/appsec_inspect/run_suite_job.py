"""run_suite_job.py — run the judged command (run_eval.sh) on an HF Jobs GPU.

This launches exactly what `competition/submission.yaml` names:

    bash competition/appsec_inspect/run_eval.sh <target>

inside the Halo vLLM image, with the code shipped as a tarball on the dataset repo. The
targets are the frozen replay snapshot, so no tunnel, no container and no shared state:
several of these run in parallel without contaminating each other.

  python run_suite_job.py --target ""                        --name suite-base-s123
  python run_suite_job.py --target kunalkushwaha/gpt-oss-20b-appsec-lora/checkpoint-51 \
      --name suite-r16-s123
  python run_suite_job.py --target kunalkushwaha/gpt-oss-20b-appsec-lora-r64/checkpoint-51 \
      --name suite-r64-s123
"""
import argparse, io, os, sys, tarfile, time

from huggingface_hub import HfApi, get_token, run_job, Volume

HERE = os.path.dirname(os.path.abspath(__file__))
DS_REPO = 'kunalkushwaha/appsec-trajectories-qwen'
IMAGE = 'vllm/vllm-openai:latest'
SKIP_DIRS = {'data', '__pycache__', '.adapter', '.git', 'legacy', 'targets'}


def build_tarball():
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode='w:gz') as tar:
        for root, dirs, files in os.walk(HERE):
            dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
            for f in files:
                if f.endswith(('.pyc', '.pyo')) or f.startswith('_fix_ws'):
                    continue
                full = os.path.join(root, f)
                rel = os.path.relpath(full, HERE)
                tar.add(full, arcname=os.path.join('appsec_inspect', rel))
    return buf.getvalue()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--target', default='', help='repo[/checkpoint] to score, empty for base')
    ap.add_argument('--name', default=None)
    ap.add_argument('--seeds', default='1,2,3')
    ap.add_argument('--max-turns', type=int, default=24)
    ap.add_argument('--flavor', default='rtx-pro-6000')
    ap.add_argument('--engine', default='vllm')
    ap.add_argument('--max-items', type=int, default=0)
    ap.add_argument('--pip', default='', help='packages this job installs (never the judged run)')
    ap.add_argument('--timeout', default='3h')
    args = ap.parse_args()

    name = args.name or 'suite-%d' % int(time.time())
    tok = get_token()
    api = HfApi(token=tok)

    blob = build_tarball()
    api.upload_file(path_or_fileobj=io.BytesIO(blob), path_in_repo='evalcode/appsec_inspect.tar.gz',
                    repo_id=DS_REPO, repo_type='dataset')
    print('[upload] appsec_inspect.tar.gz %.1f KB' % (len(blob) / 1024.0), flush=True)

    inner = chr(10).join([
        'set -x',
        'mkdir -p /work && cd /work',
    ] + ([('pip install --quiet %s' % args.pip)] if args.pip else []) + [
        'python3 -c "import tarfile; tarfile.open(\'/data/evalcode/appsec_inspect.tar.gz\').extractall(\'/work\')"',
        'ls -la /work/appsec_inspect | head',
        'export SEEDS=%s MAX_TURNS=%d ENGINE=%s OUT=/work/report.json PYTHON=python3%s'
        % (args.seeds, args.max_turns, args.engine,
           (' MAX_ITEMS=%d' % args.max_items) if args.max_items else ''),
        'bash /work/appsec_inspect/run_eval.sh "%s"; echo EVAL_RC=$?' % args.target,
        'test -f /work/report.json && python3 -c "'
        'import os; from huggingface_hub import HfApi; a=HfApi(token=os.environ[\'HF_TOKEN\']); '
        'a.upload_file(path_or_fileobj=\'/work/report.json\', path_in_repo=\'results/%s.json\', '
        'repo_id=\'%s\', repo_type=\'dataset\'); '
        'a.upload_file(path_or_fileobj=\'/work/report.jsonl\', path_in_repo=\'results/%s.jsonl\', '
        'repo_id=\'%s\', repo_type=\'dataset\'); print(\'RESULTS_PUSHED\')" || true'
        % (name, DS_REPO, name, DS_REPO),
    ])

    job = run_job(image=IMAGE, command=['bash', '-c', inner], flavor=args.flavor,
                  secrets={'HF_TOKEN': tok},
                  volumes=[Volume(type='dataset', source=DS_REPO, mount_path='/data', read_only=True)],
                  env={'PYTHONUNBUFFERED': '1', 'EVAL_FAMILY': 'gptoss'},
                  name=name, timeout=args.timeout)
    print('[job] %s %s' % (name, job.id), flush=True)

    seen = 0
    deadline = time.time() + 3.5 * 3600
    while time.time() < deadline:
        try:
            logs = api.fetch_job_logs(job_id=job.id, follow=False)
            logs = logs if isinstance(logs, str) else chr(10).join(logs)
        except Exception:
            logs = ''
        if len(logs) > seen:
            for line in logs[seen:].splitlines():
                if any(k in line for k in ('passed', 'RESULTS_PUSHED', 'EVAL_RC', 'Error', 'error',
                                           'Traceback', 'replay', 'engine', 'vLLM', 'preflight',
                                           'run_eval', '/24]')):
                    print(line, flush=True)
            seen = len(logs)
        info = api.get_job_status(job.id) if hasattr(api, 'get_job_status') else None
        stage = getattr(info, 'stage', None)
        if stage in ('COMPLETED', 'CANCELED', 'ERROR', 'FAILED') and len(logs) == seen:
            print('[job] %s -> %s' % (job.id, stage), flush=True)
            break
        time.sleep(20)


if __name__ == '__main__':
    sys.exit(main())
