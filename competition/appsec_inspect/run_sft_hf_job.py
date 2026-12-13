"""run_sft_hf_job.py — run a Halo SFT config on an HF Jobs GPU (the official Halo image).

  python run_sft_hf_job.py --config sft/halo-qwen35-v4-smoke.yaml --name sft-smoke-v4

What it does
  1. mounts the dataset repo `kunalkushwaha/appsec-trajectories-qwen` (read-only) at /data,
     which carries the training rows (sft/sft_v4.jsonl) and the Halo config (sft/*.yaml);
  2. copies them to /work, then runs `halo launch sft /work/sft/<config>` inside
     `public.ecr.aws/whitecircle/halo:blackwell-1.3.0` (Blackwell profile -> RTX PRO 6000);
  3. with --push-to, uploads the adapter folder to that HF model repo before the job exits
     (Halo in this version has no push_to_hub config key, and the job FS is ephemeral);
  4. streams the job log and prints the tail.

GPU choice: rtx-pro-6000 (96 GB, Blackwell, $0.046/min) is enough for a 4B LoRA at
max_length 16384; h200 (141 GB, $0.083/min) with `--image public.ecr.aws/whitecircle/halo:hopper-1.3.0`
if you need the Hopper build. The image pull is the slow part (~3-4 min), not the training.
"""
import argparse, os, sys, time

from huggingface_hub import HfApi, get_token, run_job, Volume

DS_REPO = 'kunalkushwaha/appsec-trajectories-qwen'
BLACKWELL = 'public.ecr.aws/whitecircle/halo:blackwell-1.3.0'

ap = argparse.ArgumentParser()
ap.add_argument('--config', required=True, help='path inside the dataset repo, e.g. sft/halo-qwen35-v4.yaml')
ap.add_argument('--name', default='sft-%d' % int(time.time()))
ap.add_argument('--image', default=BLACKWELL)
ap.add_argument('--flavor', default='rtx-pro-6000')
ap.add_argument('--push-to', default=None, help='HF model repo to upload the adapter folder to')
ap.add_argument('--out-dir', default='/work/out')
ap.add_argument('--timeout', default='4h')
args = ap.parse_args()

TOK = get_token()
api = HfApi(token=TOK)

push = ''
if args.push_to:
    # heredoc, not a quoted one-liner: the token env var and the paths both need quoting
    push = chr(10).join([
        "python3 - <<'PYEOF'",
        'import os',
        'from huggingface_hub import HfApi',
        "api = HfApi(token=os.environ['HF_TOKEN'])",
        "api.create_repo('%s', repo_type='model', exist_ok=True)" % args.push_to,
        "api.upload_folder(folder_path='%s', repo_id='%s', repo_type='model')"
        % (args.out_dir, args.push_to),
        "print('ADAPTER_PUSHED')",
        'PYEOF',
    ])

inner = chr(10).join(x for x in (
    'set -x',
    'mkdir -p /work && cp -r /data/sft /work/ && ls -la /work/sft',
    'echo HOST $(hostname) ; nvidia-smi --query-gpu=name,memory.total --format=csv,noheader',
    'cd /workspace 2>/dev/null || cd /',
    'halo launch sft /work/%s' % args.config,
    'echo TRAIN_DONE',
    push,
) if x)

job = run_job(
    image=args.image,
    command=['bash', '-lc', inner],
    flavor=args.flavor,
    secrets={'HF_TOKEN': TOK},
    volumes=[Volume(type='dataset', source=DS_REPO, mount_path='/data', read_only=True)],
    env={'PYTHONUNBUFFERED': '1', 'HF_HUB_ENABLE_HF_TRANSFER': '0'},
    name=args.name,
    timeout=args.timeout,
)
print('[job] %s %s' % (args.name, job.id), flush=True)

seen = 0
deadline = time.time() + 5 * 3600
while time.time() < deadline:
    try:
        logs = api.fetch_job_logs(job_id=job.id, follow=False)
        logs = logs if isinstance(logs, str) else chr(10).join(logs)
    except Exception as e:
        logs = ''
        print('[log error] %s' % str(e)[:120], flush=True)
    if len(logs) > seen:
        chunk = logs[seen:]
        seen = len(logs)
        for line in chunk.splitlines():
            if any(k in line for k in ('loss', 'TRAIN_DONE', 'ADAPTER_PUSHED', 'Error', 'error',
                                       'Traceback', 'HOST', 'NVIDIA', 'epoch', 'halo', 'Refus',
                                       'refus', 'invalid', 'ValueError')):
                print('  |', line[:220], flush=True)
    try:
        stage = str(getattr(api.inspect_job(job_id=job.id), 'status', None))
    except Exception:
        stage = '?'
    if stage.upper().startswith(('COMPLETED', 'FAILED', 'CANCELED', 'ERROR')):
        print('[job] finished: %s' % stage, flush=True)
        break
    time.sleep(20)

logs = api.fetch_job_logs(job_id=job.id, follow=False)
logs = logs if isinstance(logs, str) else chr(10).join(logs)
print('[job] last log lines:')
print(logs[-2000:])
