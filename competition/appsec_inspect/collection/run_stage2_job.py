"""run_stage2_job.py — submit the stage-2 stop-polish to an HF Jobs GPU and stream it.

  python run_stage2_job.py --adapter-sub checkpoint-38

Uploads nothing: `sft/sft_v4_budget.jsonl` and `sft/stage2_stop_polish.py` are expected in the
dataset repo (see --dry-check). Mounts the dataset repo at /data, copies it to /work, runs the
script inside the Halo image (torch/transformers/peft already there) and reads the job log.

Deliberately NOT a Halo `launch`: stage 2 initialises the LoRA from checkpoint-38's weights
(`PeftModel.from_pretrained(..., is_trainable=True)`) and masks every turn but the last.
Halo has `train_on_last_assistant_only`, but resuming a Halo run would restore the stage-1
epoch counter (epoch 2 of 3) and stop immediately; a TRL-style trainer here does exactly the
1 epoch at lr 2e-5 that the experiment calls for, with the masking we can inspect.
"""
import argparse, os, sys, time

from huggingface_hub import HfApi, get_token, run_job, Volume

DS_REPO = 'kunalkushwaha/appsec-trajectories-qwen'
IMAGE = 'public.ecr.aws/whitecircle/halo:blackwell-1.3.0'

ap = argparse.ArgumentParser()
ap.add_argument('--adapter-sub', default='checkpoint-38')
ap.add_argument('--adapter-repo', default='kunalkushwaha/qwen3.5-4b-appsec-lora-v4')
ap.add_argument('--push-to', default='kunalkushwaha/qwen3.5-4b-appsec-lora-v4-stop')
ap.add_argument('--name', default='sft-stage2-%d' % int(time.time()))
ap.add_argument('--flavor', default='rtx-pro-6000')
ap.add_argument('--lr', default='2e-5')
ap.add_argument('--epochs', default='1')
ap.add_argument('--dry-check', action='store_true', help='only verify the repo files exist')
args = ap.parse_args()

TOK = get_token()
api = HfApi(token=TOK)

files = set(api.list_repo_files(DS_REPO, repo_type='dataset'))
for need in ('sft/sft_v4_budget.jsonl', 'sft/stage2_stop_polish.py'):
    if need not in files:
        sys.exit('missing %s in %s — upload it first' % (need, DS_REPO))
print('[check] both stage-2 files are in the dataset repo', flush=True)
if args.dry_check:
    sys.exit(0)

inner = chr(10).join([
    'set -x',
    'mkdir -p /work && cp -r /data/sft /work/ && ls -la /work/sft',
    'echo HOST $(hostname); nvidia-smi --query-gpu=name,memory.total --format=csv,noheader',
    'python3 /work/sft/stage2_stop_polish.py --adapter-repo %s --adapter-sub %s '
    '--data /work/sft/sft_v4_budget.jsonl --lr %s --epochs %s --push-to %s'
    % (args.adapter_repo, args.adapter_sub, args.lr, args.epochs, args.push_to),
    'echo STAGE2_DONE',
])

job = run_job(image=IMAGE, command=['bash', '-lc', inner], flavor=args.flavor,
              secrets={'HF_TOKEN': TOK},
              volumes=[Volume(type='dataset', source=DS_REPO, mount_path='/data', read_only=True)],
              env={'PYTHONUNBUFFERED': '1'}, name=args.name, timeout='3h')
print('[job] %s %s' % (args.name, job.id), flush=True)

seen = 0
while True:
    try:
        logs = api.fetch_job_logs(job_id=job.id, follow=False)
        logs = logs if isinstance(logs, str) else chr(10).join(logs)
    except Exception:
        logs = ''
    if len(logs) > seen:
        for line in logs[seen:].splitlines():
            if any(k in line for k in ('loss', 'rows ', 'trainable', 'SAVED_ADAPTER',
                                       'ADAPTER_PUSHED', 'STAGE2_DONE', 'Error', 'error',
                                       'Traceback', 'HOST', 'NVIDIA', 'Supervised', 'supervised')):
                print('  |', line[:200], flush=True)
        seen = len(logs)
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
print(logs[-1500:])
