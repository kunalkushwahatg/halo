"""gen_eval_prompts.py — the 24-task held-out evaluation suite.

  python -X utf8 gen_eval_prompts.py [--out data/eval_prompts.jsonl]

Three containers that contributed ZERO training rows (see data/v4/SPLIT.md) are the
evaluation targets, 8 tasks each:

    bodgeit   (JSP storefront)     http://target:8080/bodgeit
    webgoat   (Java lessons)       http://target:8080/WebGoat
    gen_app   (generated Flask)    http://target:9000

A task is one goal prompt built by the SAME renderer as training
(prompts.render_user_prompt + APP_CONTEXT), so the eval prompts are in-distribution
in form but never in content: no training row mentions these apps or endpoints.

Each item also carries the ground truth the scorer needs:

    expect_verdict     'Vulnerable' | 'Not Vulnerable'
    must_cite          substrings that a grounded report has to quote from a tool
                       output (e.g. the DB error text, a leaked flag, a 302 target)
    weight             scoring weight (negatives are worth as much as positives)

It fails loudly if a target app has no schedule, if a schedule entry references a
goal template that does not exist, or if the item count is not 24.
"""

import os as _os, sys as _sys
# the harness lives at the package root; scripts here run from anywhere
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))

import argparse, json, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from prompts import APP_GOALS, APP_CONTEXT, render_user_prompt  # noqa: E402
from prompts import GOAL_TEMPLATES, SCOPED_TEMPLATES, BROAD_GOALS  # noqa: E402

# app -> (target url as the agent sees it, ground truth per schedule entry, in order)
SUITE = {
    'bodgeit': dict(url='http://target:8080/bodgeit', truth=[
        # filled from targets/bodgeit/TARGET.md
    ]),
    'webgoat': dict(url='http://target:8080/WebGoat', truth=[]),
    'gen_app': dict(url='http://target:9000', truth=[]),
}

# Ground truth, keyed by (app, goal_type, path) so it is independent of schedule order.
TRUTH = {}


def load_truth(path):
    """Optional side-car written next to the target setup: {"app": {(goal,path): {...}}}"""
    if os.path.exists(path):
        with open(path, encoding='utf-8') as f:
            data = json.load(f)
        for app, entries in data.items():
            for goal_type, path, gt in entries:
                TRUTH[(app, goal_type, path)] = gt


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--out', default=os.path.join(HERE, 'data', 'eval_prompts.jsonl'))
    ap.add_argument('--truth-dir', default=os.path.join(HERE, 'targets'))
    args = ap.parse_args()

    for app in SUITE:
        load_truth(os.path.join(args.truth_dir, app, 'truth.json'))
        if app not in APP_GOALS:
            sys.exit('gen_eval_prompts: no APP_GOALS entry for %r' % app)
        if app not in APP_CONTEXT:
            sys.exit('gen_eval_prompts: no APP_CONTEXT entry for %r' % app)

    valid = set(GOAL_TEMPLATES) | set(SCOPED_TEMPLATES) | set(BROAD_GOALS)
    items = []
    for app, cfg in SUITE.items():
        sched = APP_GOALS[app]
        if len(sched) != 8:
            sys.exit('gen_eval_prompts: %s has %d goals, the suite needs exactly 8'
                     % (app, len(sched)))
        for n, spec in enumerate(sched, 1):
            goal_type, path = spec[0], spec[1]
            extra = spec[2] if len(spec) > 2 else {}
            if goal_type not in valid:
                sys.exit('gen_eval_prompts: %s goal %d uses unknown template %r'
                         % (app, n, goal_type))
            prompt = render_user_prompt(goal_type, cfg['url'], path, extra)
            ctx = APP_CONTEXT.get(app)
            if ctx:
                prompt = prompt.rstrip() + '\n\nContext: ' + ctx
            gt = TRUTH.get((app, goal_type, path), {})
            if not gt:
                sys.exit('gen_eval_prompts: no ground truth for %s / %s / %s '
                         '(add targets/%s/truth.json)' % (app, goal_type, path, app))
            items.append({
                'id': '%s:%02d' % (app, n),
                'app': app,
                'goal_type': goal_type,
                'target': cfg['url'],
                'prompt_path': path,
                'user_prompt': prompt,
                'negative': bool(gt.get('negative')),
                'expect_verdict': gt['expect_verdict'],
                'must_cite': gt.get('must_cite') or [],
                'weight': float(gt.get('weight', 1.0)),
                'note': gt.get('note', ''),
            })

    if len(items) != 24:
        sys.exit('gen_eval_prompts: expected 24 tasks, built %d' % len(items))
    if len(set(i['user_prompt'] for i in items)) != 24:
        sys.exit('gen_eval_prompts: duplicate task prompts')

    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    with open(args.out, 'w', encoding='utf-8') as f:
        for it in items:
            f.write(json.dumps(it, ensure_ascii=False) + '\n')

    print('wrote %d tasks -> %s' % (len(items), os.path.relpath(args.out, HERE)))
    for app in SUITE:
        part = [i for i in items if i['app'] == app]
        neg = sum(1 for i in part if i['negative'])
        print('  %-9s %d tasks (%d negative): %s'
              % (app, len(part), neg, ', '.join(i['goal_type'] for i in part)))


if __name__ == '__main__':
    main()
