"""run_eval_hf_job.py — run the 24-task held-out suite on an HF Jobs GPU.

  python run_eval_hf_job.py --map "bodgeit=https://x.trycloudflare.com/bodgeit,\
webgoat=https://y.trycloudflare.com/WebGoat,gen_app=https://z.trycloudflare.com" \
      [--model Qwen/Qwen3.5-4B] [--adapter repo/checkpoint-27] [--seeds 1] [--flavor rtx-pro-6000]

What it does
  1. uploads the harness (eval_lib, prompts, audit_judge, run_eval_suite) and
     data/eval_prompts.jsonl to the dataset repo under `evalcode/`;
  2. launches a vLLM job that serves the model on :8000 and then runs
     run_eval_suite.py against the three tunnelled targets with `--map`;
  3. polls the job, tails its log, and finally downloads
     `results/<name>.json` + `.jsonl` into data/.

Why a tunnel: HF Jobs cannot resolve the docker `target` hostname, so the suite
runs with the canonical URLs rewritten to the public tunnel of each app. Nothing
about the prompt format changes - only the host.
"""

import os as _os, sys as _sys
# the harness lives at the package root; scripts here run from anywhere
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))

import argparse, json, os, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
for f in ('.env.teachers.txt',):
    p = os.path.join(HERE, '..', '..', f)
    if os.path.exists(p):
        for line in open(p, encoding='utf-8'):
            line = line.strip()
            if line and not line.startswith('#') and '=' in line:
                k, v = line.split('=', 1)
                os.environ.setdefault(k, v)

from huggingface_hub import HfApi, get_token, run_job, Volume  # noqa: E402

DS_REPO = 'kunalkushwaha/appsec-trajectories-qwen'
FILES = ['eval_lib.py', 'prompts.py', 'audit_judge.py', 'run_eval_suite.py', 'harmony.jinja']
CODE_DIR = 'evalcode'


def upload_harness(api):
    for f in FILES:
        api.upload_file(path_or_fileobj=os.path.join(HERE, f),
                        path_in_repo='%s/%s' % (CODE_DIR, f),
                        repo_id=DS_REPO, repo_type='dataset')
    api.upload_file(path_or_fileobj=os.path.join(HERE, 'data', 'eval_prompts.jsonl'),
                    path_in_repo='%s/eval_prompts.jsonl' % CODE_DIR,
                    repo_id=DS_REPO, repo_type='dataset')
    print('[upload] %d files -> %s/%s' % (len(FILES) + 1, DS_REPO, CODE_DIR), flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--map', required=True, help='app=public_base pairs, comma separated')
    ap.add_argument('--model', default='Qwen/Qwen3.5-4B')
    ap.add_argument('--served-name', default='base')
    ap.add_argument('--adapter', default=None, help='repo/checkpoint-XX to merge-load via LoRA')
    ap.add_argument('--seeds', default='1')
    ap.add_argument('--max-turns', type=int, default=20)
    ap.add_argument('--creds', default=None, help='app=user/password override passed to the suite')
    ap.add_argument('--max-items', type=int, default=0, help='probe with a few tasks first')
    ap.add_argument('--family', default='qwen', choices=['qwen', 'gptoss'],
                    help='prompt/tool-call dialect: qwen (<|im_start|>/<tool_call>) or gptoss (harmony)')
    ap.add_argument('--tokenizer', default=None,
                    help='tokenizer for prompt rendering; defaults to the served model id')
    ap.add_argument('--flavor', default='rtx-pro-6000')
    ap.add_argument('--max-model-len', type=int, default=32768)
    ap.add_argument('--gpu-util', default='0.85',
                    help='vLLM gpu_memory_utilization; raise it when the weights nearly fill the card')
    ap.add_argument('--name', default=None)
    args = ap.parse_args()

    name = args.name or 'suite-base-%d' % int(time.time())
    api = HfApi(token=get_token())
    upload_harness(api)

    pre, adapter_arg = '', ''
    if args.adapter:
        repo, sub = args.adapter.rsplit('/', 1)
        pre = ("python3 -c \"from huggingface_hub import snapshot_download; "
               "snapshot_download('%s', repo_type='model', allow_patterns=['%s/*'], local_dir='/lora')\" && "
               % (repo, sub))
        adapter_arg = " --adapter /lora/%s" % sub

    serve = ('vllm serve %s --port 8000 --max-model-len %d --trust-remote-code '
             '--served-model-name %s --gpu-memory-utilization %s > /work/vllm.log 2>&1 &'
             % (args.model, args.max_model_len, args.served_name, args.gpu_util))

    wait = ('for i in $(seq 1 180); do '
            'python3 -c "import urllib.request,sys; urllib.request.urlopen(\'http://127.0.0.1:8000/v1/models\',timeout=3)" '
            '2>/dev/null && break; sleep 5; done; echo VLLM_READY')

    run = ('python3 run_eval_suite.py --model %s%s --base-url http://127.0.0.1:8000/v1 '
           '--api completions --items eval_prompts.jsonl --map "%s" --seeds %s '
           '--max_turns %d --out /work/report.json --rows-out /work/rows.jsonl%s%s%s'
           % (args.served_name, adapter_arg, args.map, args.seeds, args.max_turns,
              (' --creds "%s"' % args.creds) if args.creds else '',
              ' --tokenizer %s' % (args.tokenizer or args.model),
              (' --max_items %d' % args.max_items) if args.max_items else ''))

    push = ('python3 -c "import os,shutil; from huggingface_hub import HfApi; a=HfApi(token=os.environ[\'HF_TOKEN\']); '
            'a.upload_file(path_or_fileobj=\'/work/report.json\', path_in_repo=\'results/%s.json\', '
            'repo_id=\'%s\', repo_type=\'dataset\'); '
            'a.upload_file(path_or_fileobj=\'/work/rows.jsonl\', path_in_repo=\'results/%s.jsonl\', '
            'repo_id=\'%s\', repo_type=\'dataset\'); print(\'RESULTS_PUSHED\')"'
            % (name, DS_REPO, name, DS_REPO))

    # every segment is joined with an explicit ' ; ' - without it `echo VLLM_READY`
    # absorbed the next command as an argument and the suite never ran.
    # joined with NEWLINES, not ' ; ': a backgrounded `vllm serve ... &` cannot be
    # followed by ';' (bash syntax error), and a newline separates every segment.
    inner = chr(10).join(x for x in (
        'set -x; mkdir -p /work && cp -r /data/%s/* /work/ && cd /work' % CODE_DIR,
        pre + serve, wait, 'echo AFTER_RUN', run,
        'test -f /work/report.json && (' + push + ' || true)') if x)

    job = run_job(
        image='vllm/vllm-openai:latest',
        command=['bash', '-c', inner],
        flavor=args.flavor,
        secrets={'HF_TOKEN': get_token()},
        volumes=[Volume(type='dataset', source=DS_REPO, mount_path='/data', read_only=True)],
        env={'PYTHONUNBUFFERED': '1', 'EVAL_FAMILY': args.family,
             # audit_judge reads this at import; the suite only uses its
             # deterministic grounding check, never the judge call.
             'TEACHER_API_KEY': 'unused-in-suite'},
        name=name,
        timeout='3h',
    )
    print('[job] %s %s' % (name, job.id), flush=True)

    seen = 0
    for _ in range(360):
        try:
            logs = chr(10).join(api.fetch_job_logs(job_id=job.id, follow=False))
        except Exception as e:
            logs = ''
            print('[log] %s' % str(e)[:120], flush=True)
        if isinstance(logs, str) and len(logs) > seen:
            chunk = logs[seen:]
            seen = len(logs)
            for line in chunk.splitlines():
                if any(k in line for k in ('[map]', '[preflight]', 'PASS', 'fail', 'EVAL_SUITE',
                                           'VLLM_READY', 'RESULTS_PUSHED', 'Error', 'error')):
                    print('  |', line[:200], flush=True)
        try:
            info = api.inspect_job(job_id=job.id)
            stage = str(getattr(info, 'status', None) or getattr(info, 'stage', None))
        except Exception:
            stage = '?'
        if stage and stage.upper().startswith(('COMPLETED', 'FAILED', 'CANCELED', 'ERROR')):
            print('[job] finished: %s' % stage, flush=True)
            break
        time.sleep(20)

    for fn, out in ((name + '.json', os.path.join(HERE, 'data', 'eval_suite_%s.json' % name)),
                    (name + '.jsonl', os.path.join(HERE, 'data', 'eval_suite_%s.jsonl' % name))):
        try:
            path = api.hf_hub_download(repo_id=DS_REPO, repo_type='dataset',
                                       filename='results/' + fn, force_download=True)
            with open(path, 'rb') as src, open(out, 'wb') as dst:
                dst.write(src.read())
            print('[download] %s -> %s' % (fn, out), flush=True)
        except Exception as e:
            print('[download] %s failed: %s' % (fn, str(e)[:140]), flush=True)

    rep = os.path.join(HERE, 'data', 'eval_suite_%s.json' % name)
    if os.path.exists(rep):
        with open(rep, encoding='utf-8') as f:
            r = json.load(f)
        o = r['overall']
        print()
        print('E EVAL_BASE_ACCURACY %.3f  (%d/%d)  verdict_ok=%d grounded=%d gates_ok=%d'
              % (o['accuracy'], o['passed'], o['tasks'], o['verdict_ok'], o['grounded'], o['gates_ok']))
        for a, s in r['by_app'].items():
            print('  %-9s acc=%.3f %d/%d' % (a, s['accuracy'], s['passed'], s['tasks']))


if __name__ == '__main__':
    main()
