"""watch_hf_eval.py — follow an already-submitted eval job and pull its artifacts.

  python -X utf8 watch_hf_eval.py --job 6b1da477cc12545d6565efb9 --name suite-base-1797104689

Prints the interesting log lines while the job runs, then downloads
results/<name>.json + .jsonl into data/ and prints the headline accuracy.
"""
import argparse, json, os, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
from huggingface_hub import HfApi, get_token  # noqa: E402

DS_REPO = 'kunalkushwaha/appsec-trajectories-qwen'
KEYS = ('[map]', '[preflight]', 'PASS', 'fail', 'EVAL SUITE', 'VLLM_READY', 'RESULTS_PUSHED',
        'Traceback', 'Error', 'ERROR', 'accuracy', 'acc=')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--job', required=True)
    ap.add_argument('--name', required=True)
    ap.add_argument('--interval', type=int, default=30)
    args = ap.parse_args()

    api = HfApi(token=get_token())
    seen = 0
    stage = '?'
    for _ in range(720):
        try:
            lines = list(api.fetch_job_logs(job_id=args.job, follow=False))
            logs = '\n'.join(lines)
        except Exception as e:
            logs = ''
            print('[log] %s' % str(e)[:120], flush=True)
        if len(logs) > seen:
            chunk = logs[seen:]
            seen = len(logs)
            for line in chunk.splitlines():
                if any(k in line for k in KEYS):
                    print('  |', line[:200], flush=True)
        try:
            info = api.inspect_job(job_id=args.job)
            stage = str(getattr(info, 'status', None) or getattr(info, 'stage', None))
        except Exception as e:
            print('[status] %s' % str(e)[:120], flush=True)
        print('[state] %s' % stage, flush=True)
        if stage.upper().find('COMPLETED') >= 0 or stage.upper().find('FAILED') >= 0 \
                or stage.upper().find('ERROR') >= 0 or stage.upper().find('CANCEL') >= 0:
            break
        time.sleep(args.interval)

    got = False
    for fn, out in ((args.name + '.json', os.path.join(HERE, 'data', 'eval_suite_%s.json' % args.name)),
                    (args.name + '.jsonl', os.path.join(HERE, 'data', 'eval_suite_%s.jsonl' % args.name))):
        try:
            path = api.hf_hub_download(repo_id=DS_REPO, repo_type='dataset',
                                       filename='results/' + fn, force_download=True)
            with open(path, 'rb') as src, open(out, 'wb') as dst:
                dst.write(src.read())
            print('[download] %s -> %s' % (fn, os.path.relpath(out, HERE)), flush=True)
            got = got or fn.endswith('.json')
        except Exception as e:
            print('[download] %s failed: %s' % (fn, str(e)[:140]), flush=True)
    if not got:
        print('NO_RESULTS - check the job log above', flush=True)
        return 1

    with open(os.path.join(HERE, 'data', 'eval_suite_%s.json' % args.name), encoding='utf-8') as f:
        r = json.load(f)
    o = r['overall']
    print()
    print('E EVAL_BASE_ACCURACY %.3f  (%d/%d tasks)  verdict_ok=%d grounded=%d gates_ok=%d calls=%.1f'
          % (o['accuracy'], o['passed'], o['tasks'], o['verdict_ok'], o['grounded'],
             o['gates_ok'], o['mean_calls']))
    for a, s in r['by_app'].items():
        print('  %-9s acc=%.3f %d/%d' % (a, s['accuracy'], s['passed'], s['tasks']))
    print('  positives %.3f | negatives %.3f'
          % (r['by_kind']['positive']['accuracy'], r['by_kind']['negative']['accuracy']))
    return 0


if __name__ == '__main__':
    sys.exit(main())
