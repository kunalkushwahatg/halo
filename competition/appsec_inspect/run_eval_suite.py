"""run_eval_suite.py — run the 24-task held-out suite against a served model and score it.

  python -X utf8 run_eval_suite.py --model Qwen/Qwen3.5-4B [--adapter /path/to/ckpt]
      [--base-url http://127.0.0.1:8000/v1] [--api completions|chat]
      [--items data/eval_prompts.jsonl] [--out data/eval_suite_report.json]
      [--seeds 1,2] [--max_items N] [--max_turns 24] [--no-thinking] [--skip-preflight]

The model is whatever answers on `--base-url` (vLLM server, llama.cpp, or any
OpenAI-compatible endpoint), so the same runner scores the base model, a LoRA
adapter served by vLLM, or the teacher. The agent loop, tool executor and the
canonical system prompt all come from eval_lib — identical to collection and
training — and the prompt is the pre-rendered one with
add_generation_prompt=True (live generation), never a template the model saw
without a tools block.

Serving an adapter with vLLM:

  vllm serve Qwen/Qwen3.5-4B --enable-lora --lora-modules tuned=/path/checkpoint-27 \\
      --max-model-len 32768 --port 8000
  python run_eval_suite.py --model tuned --base-url http://127.0.0.1:8000/v1

Scoring is deterministic and free (no judge model): verdict correctness against
the recorded ground truth, quote-grounding of the report (`audit_judge.quote_grounded`),
the required cited evidence (`must_cite`), and eval_lib's programmatic gates.
A task passes only if the verdict is right AND the report is grounded AND every
required snippet was actually observed.
"""
import argparse, json, os, re, sys, time, urllib.error, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import eval_lib as lib  # module-level: generate() below runs outside main()'s scope

VERDICT_RE = re.compile(
    r'verdict\s*[:\-\u2013\u2014]?\s*[*_`\'"]*\s*(not\s+vulnerable|vulnerable|blocked)',
    re.I)
# Markdown emphasis / heading markers that sit between "Verdict:" and the word.
_EMPH = re.compile(r'[*_`#>]+')


def verdict_of(text):
    if not text:
        return None
    m = VERDICT_RE.search(_EMPH.sub(' ', text))
    if not m:
        return None
    v = re.sub(r'\s+', ' ', m.group(1)).strip().lower()
    return {'not vulnerable': 'Not Vulnerable', 'vulnerable': 'Vulnerable',
            'blocked': 'Blocked'}.get(v)


def post(url, body, key=None, timeout=300):
    req = urllib.request.Request(
        url, data=json.dumps(body).encode(),
        headers={'Content-Type': 'application/json',
                 **({'Authorization': 'Bearer ' + key} if key else {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def generate(args, prompt, tok):
    max_tok = min(args.max_tokens, 32768 - len(tok.encode(prompt)) - 16)
    if max_tok < 256:
        return '', 'prompt too long (%d tokens)' % len(tok.encode(prompt))
    if args.api == 'completions':
        stops = ['<|return|>'] if lib.FAMILY == 'gptoss' else ['<|im_end|>']
        body = {'model': args.model, 'prompt': prompt, 'max_tokens': max_tok,
                'temperature': args.temp, 'top_p': args.top_p, 'stop': stops}
        if lib.FAMILY == 'gptoss':
            # harmony channel/return markers ARE special tokens; vLLM strips them from
            # `text` by default, which would erase the tool-call markup we parse.
            body['skip_special_tokens'] = False
        d = post(args.base_url.rstrip('/') + '/completions', body, args.api_key)
        ch = (d.get('choices') or [{}])[0]
        return ch.get('text') or '', ch.get('finish_reason')
    d = post(args.base_url.rstrip('/') + '/chat/completions',
             {'model': args.model, 'messages': [{'role': 'user', 'content': prompt}],
              'max_tokens': max_tok, 'temperature': args.temp, 'top_p': args.top_p},
             args.api_key)
    ch = (d.get('choices') or [{}])[0]
    return ((ch.get('message') or {}).get('content') or ''), ch.get('finish_reason')


def load_hf_backend(model_id, adapter_dir=None):
    """Load the model once on the local GPU and return a generate(prompt, max_tok) callable.

    The judged command must run on the public Halo image, which ships transformers but
    not a serving engine, so the suite carries its own generation path. Decoding keeps
    the harmony markers: skip_special_tokens=False, so the tool-call text the parser
    reads is exactly what the model wrote.
    """
    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer
    dtype = torch.bfloat16 if torch.cuda.is_available() else torch.float32
    tok = AutoTokenizer.from_pretrained(model_id)
    model = AutoModelForCausalLM.from_pretrained(model_id, dtype=dtype, device_map='cuda',
                                                trust_remote_code=True)
    if adapter_dir:
        from peft import PeftModel
        model = PeftModel.from_pretrained(model, adapter_dir)
    model.eval()
    eos = [i for i in (getattr(model.generation_config, 'eos_token_id', None),
                       getattr(model.config, 'eos_token_id', None)) if isinstance(i, int)]

    def gen(prompt, max_tok):
        ids = tok(prompt, return_tensors='pt').to(model.device)
        with torch.no_grad():
            out = model.generate(**ids, max_new_tokens=max_tok, do_sample=True,
                                 temperature=0.6, top_p=0.95,
                                 pad_token_id=tok.pad_token_id or tok.eos_token_id,
                                 eos_token_id=eos or None)
        new = out[0][ids['input_ids'].shape[1]:]
        text = tok.decode(new, skip_special_tokens=False)
        return text

    return gen, tok


def max_tok_for(args, prompt, tok):
    return max(256, min(args.max_tokens, 32768 - len(tok.encode(prompt)) - 16))


def run_item(args, item, seed, tok, lib, local_gen=None):
    """One episode. Returns (row, score)."""
    messages = [{'role': 'system', 'content': lib.SYS},
                {'role': 'user', 'content': item['user_prompt']}]
    calls = 0
    for turn in range(1, args.max_turns + 1):
        prompt = lib.render_prompt(messages, tok, thinking=args.thinking,
                                   add_generation_prompt=True)
        try:
            if local_gen is not None:
                out, finish = local_gen(prompt, max_tok_for(args, prompt, tok)), 'stop'
            else:
                out, finish = generate(args, prompt, tok)
        except Exception as e:
            return {'error': 'generate: %s' % str(e)[:160]}, None
        think, content = lib.split_think(out)
        # parse the raw generation: parse_calls strips the reasoning/analysis channel itself
        # for both families, and for gpt-oss the tool call is emitted there.
        found = lib.parse_calls(out)
        visible = lib.strip_calls(content)
        am = {'role': 'assistant', 'content': visible}
        if think:
            am['reasoning_content'] = think
        if found:
            tcs = []
            for i, c in enumerate(found[:1]):
                # parse_calls already returns canonical OpenAI-style dicts
                fn = c.get('function') or c
                # the chat template needs arguments as a MAPPING; exec_tool accepts
                # either a mapping or a JSON string, so keep the dict here.
                a = fn.get('arguments')
                if isinstance(a, str):
                    try:
                        a = json.loads(a)
                    except Exception:
                        a = {}
                tcs.append({'id': 'call_%d_%d' % (turn, i), 'type': 'function',
                            'function': {'name': fn['name'], 'arguments': a}})
            am['tool_calls'] = tcs
        messages.append(am)
        if not found:
            break                                    # final report
        calls += 1
        for tc in am['tool_calls']:
            res = lib.exec_tool({'function': {'name': tc['function']['name'],
                                              'arguments': tc['function']['arguments']}})
            messages.append({'role': 'tool', 'tool_call_id': tc['id'],
                             'content': str(res)[:6000]})

    row = {'messages': messages, 'app': item['app'], 'goal_type': item['goal_type'],
           'goal': item['user_prompt'][:120], 'n_tool_calls': calls, 'seed': seed,
           'negative': item['negative']}
    return row, score(item, row, lib)


def score(item, row, lib):
    msgs = row['messages']
    report = ''
    for m in reversed(msgs):
        if m.get('role') == 'assistant' and not m.get('tool_calls'):
            report = m.get('content') or ''
            break
    tool_blob = '\n'.join((m.get('content') or '') for m in msgs if m.get('role') == 'tool')
    verdict = verdict_of(report)
    g = lib.gates(msgs)
    try:
        import audit_judge
        hints = audit_judge.quote_grounded({'messages': msgs})
    except Exception as e:
        hints = ['grounding check failed: %s' % str(e)[:80]]
    # must_cite lists ACCEPTABLE alternatives: any one of them must have been
    # observed. An empty list means verdict + grounding are the only evidence bar.
    cited = item.get('must_cite') or []
    missing = [] if (not cited or any(x.lower() in tool_blob.lower() for x in cited)) else cited
    gates_ok = (bool(g.get('schema_ok')) and bool(g.get('ends_done'))
                and not g.get('infra_violations', 0)
                and not g.get('out_of_scope_urls', 0))
    ok = (verdict == item['expect_verdict'] and not hints and not missing
          and gates_ok and row['n_tool_calls'] > 0)
    return {'verdict': verdict, 'expect': item['expect_verdict'],
            'verdict_ok': verdict == item['expect_verdict'],
            'grounded': not hints, 'grounding_hints': hints[:4],
            'must_cite_missing': missing, 'gates': g, 'gates_ok': gates_ok,
            'tool_calls': row['n_tool_calls'], 'passed': ok,
            'weight': item['weight']}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--model', required=True)
    ap.add_argument('--adapter', default=None, help='recorded in the report only')
    ap.add_argument('--base-url', default=os.environ.get('EVAL_BASE_URL', 'http://127.0.0.1:8000/v1'))
    ap.add_argument('--api-key', default=os.environ.get('EVAL_API_KEY'))
    ap.add_argument('--api', choices=['completions', 'chat'], default='completions')
    ap.add_argument('--items', default=os.path.join(HERE, 'data', 'eval_prompts.jsonl'))
    ap.add_argument('--app', default=None,
                    help='only run this app (the runner container can only join one target network)')
    ap.add_argument('--out', default=os.path.join(HERE, 'data', 'eval_suite_report.json'))
    ap.add_argument('--rows-out', default=None, help='default: <out>.jsonl')
    ap.add_argument('--seeds', default='1')
    ap.add_argument('--max_items', type=int, default=0)
    ap.add_argument('--max_turns', type=int, default=24)
    ap.add_argument('--max_tokens', type=int, default=4096)
    ap.add_argument('--temp', type=float, default=0.6)
    ap.add_argument('--top_p', type=float, default=0.95)
    ap.add_argument('--thinking', dest='thinking', action='store_true', default=True)
    ap.add_argument('--no-thinking', dest='thinking', action='store_false')
    ap.add_argument('--map', default=None,
                    help='rewrite canonical target URLs for a remote run, e.g. '
                         'bodgeit=https://x.trycloudflare.com/bodgeit,gen_app=https://y.trycloudflare.com')
    ap.add_argument('--tokenizer', default='Qwen/Qwen3.5-4B',
                    help='tokenizer used to render prompts and budget max_tokens '
                         '(the served model need not share it, but a different family should)')
    ap.add_argument('--creds', default=None,
                    help='app=user/password override for the account advertised in the '
                         'prompt, e.g. webgoat=seedcheck/Seedcheck1 (the boot-provisioned '
                         'learner1/learner2 schemas wedge the lesson tracker)')
    ap.add_argument('--backend', choices=['api', 'hf'], default='api',
                    help="api: a served model on --base-url. hf: load the model here "
                         "(the judged command, since the Halo image has no vLLM)")
    ap.add_argument('--hf-model', default=None,
                    help='model id/path the hf backend loads (defaults to --model)')
    ap.add_argument('--hf-adapter', default=None,
                    help='PEFT adapter directory the hf backend applies')
    ap.add_argument('--skip-preflight', action='store_true')
    ap.add_argument('--preflight-only', action='store_true',
                    help='check the three targets respond, then exit 0')
    args = ap.parse_args()

    from transformers import AutoTokenizer
    from urllib.parse import urlsplit

    items = [json.loads(l) for l in open(args.items, encoding='utf-8') if l.strip()]

    # A remote run (HF Jobs) cannot resolve `target`, so --map swaps the canonical
    # http://target:PORT prefix for a public URL, in the item AND in the prompt text
    # the model sees. Off by default: the local suite keeps the training-identical URL.
    if args.map:
        table = {}
        for pair in args.map.split(','):
            if '=' not in pair:
                sys.exit('--map expects app=base pairs, got %r' % pair)
            k, v = pair.split('=', 1)
            table[k.strip()] = v.strip().rstrip('/')
        for it in items:
            base = table.get(it['app'])
            if not base:
                continue
            canon = it['target'].rstrip('/')
            it['user_prompt'] = it['user_prompt'].replace(canon, base)
            it['target'] = base
        print('[map] rewrote targets: %s' % table, flush=True)
    # Same idea for credentials: a target may advertise an account whose server-side
    # schema is broken, so the runner can swap in a healthy provisioned one.
    if args.creds:
        ADVERTISED = {'webgoat': [('learner1', 'Learner24'), ('learner2', 'Learner24')]}
        over = {}
        for pair in args.creds.split(','):
            k, v = pair.split('=', 1)
            user, _, pw = v.partition('/')
            over[k.strip()] = (user.strip(), pw.strip())
        for it in items:
            cred = over.get(it['app'])
            if not cred:
                continue
            for old_user, old_pw in ADVERTISED.get(it['app'], []):
                it['user_prompt'] = it['user_prompt'].replace(
                    '%s / %s' % (old_user, old_pw), '%s / %s' % cred)
            # the seeded text also promises a *second* account; drop that clause so the
            # model is not told about an account that does not exist on this run
            it['user_prompt'] = it['user_prompt'].replace(
                '(a disposable learner account; a second one, %s / %s, exists if you need it)'
                % cred, '(a disposable learner account provisioned for this run)')
        print('[creds] %s' % {k: '%s / %s' % v for k, v in over.items()}, flush=True)
    if args.app:
        items = [i for i in items if i['app'] == args.app]
        if not items:
            sys.exit('no items for app %r in %s' % (args.app, args.items))
    if args.max_items:
        items = items[:args.max_items]
    seeds = [int(s) for s in args.seeds.split(',') if s.strip()]
    tok = AutoTokenizer.from_pretrained(args.tokenizer, trust_remote_code=True)
    print('[tok] %s (%d specials)' % (args.tokenizer, len(tok)), flush=True)

    local_gen = None
    if args.backend == 'hf':
        hf_model = args.hf_model or args.model
        print('[backend] hf: loading %s%s' % (hf_model, ' + adapter ' + args.hf_adapter
                                              if args.hf_adapter else ''), flush=True)
        local_gen, tok = load_hf_backend(hf_model, args.hf_adapter)
        print('[backend] hf: ready', flush=True)

    if not args.skip_preflight:
        hosts = []
        for app in sorted(set(i['app'] for i in items)):
            url = next(i['target'] for i in items if i['app'] == app)
            lib.set_allowed_hosts([urlsplit(url).netloc])
            try:
                res = lib.exec_tool({'function': {'name': 'http', 'arguments': json.dumps(
                    {'method': 'GET', 'url': url})}})
                first = str(res).splitlines()[0] if res else ''
                print('[preflight] %-9s %s -> %s' % (app, url, first[:60]), flush=True)
                if 'ERROR' in first:
                    sys.exit('preflight failed for %s: %s' % (app, first[:200]))
            except Exception as e:
                sys.exit('preflight failed for %s: %s' % (app, str(e)[:200]))
            hosts.append(urlsplit(url).netloc)
        lib.set_allowed_hosts(hosts)
        if args.preflight_only:
            print('[preflight] all targets reachable - suite is ready to run')
            return

    rows_out = args.rows_out or (args.out.rsplit('.', 1)[0] + '.jsonl')
    results, t0 = [], time.time()
    with open(rows_out, 'a', encoding='utf-8') as frows:
        for seed in seeds:
            for n, item in enumerate(items, 1):
                lib.set_allowed_hosts([urlsplit(item['target']).netloc])
                row, sc = run_item(args, item, seed, tok, lib, local_gen=local_gen)
                if sc is None:
                    print('[%d/%d] %s seed=%d ERROR %s' % (n, len(items), item['id'], seed,
                                                           row.get('error')), flush=True)
                    results.append({'id': item['id'], 'app': item['app'],
                                    'goal_type': item['goal_type'], 'seed': seed,
                                    'score': {'passed': False, 'error': row.get('error')}})
                    continue
                frows.write(json.dumps(row, ensure_ascii=False) + '\n')
                frows.flush()
                results.append({'id': item['id'], 'app': item['app'],
                                'goal_type': item['goal_type'], 'seed': seed,
                                'negative': item['negative'], 'score': sc})
                print('[%d/%d] %-12s %-20s seed=%d  %s  calls=%d  %s'
                      % (n, len(items), item['id'], item['goal_type'], seed,
                         'PASS' if sc['passed'] else 'fail', sc['tool_calls'],
                         (sc['verdict'] or '-')), flush=True)

    # aggregate
    def agg(rs):
        w = sum(r['score'].get('weight', 1) for r in rs) or 1
        got = sum(r['score'].get('weight', 1) for r in rs if r['score'].get('passed'))
        return dict(tasks=len(rs), passed=sum(1 for r in rs if r['score'].get('passed')),
                    accuracy=round(got / w, 3),
                    verdict_ok=sum(1 for r in rs if r['score'].get('verdict_ok')),
                    grounded=sum(1 for r in rs if r['score'].get('grounded')),
                    gates_ok=sum(1 for r in rs if r['score'].get('gates_ok')),
                    mean_calls=round(sum(r['score'].get('tool_calls', 0) for r in rs) / max(1, len(rs)), 1))

    report = {
        'model': args.model, 'adapter': args.adapter, 'base_url': args.base_url,
        'thinking': args.thinking, 'seeds': seeds, 'items': args.items,
        'elapsed_s': round(time.time() - t0, 1),
        'overall': agg(results),
        'by_app': {app: agg([r for r in results if r['app'] == app])
                   for app in sorted(set(r['app'] for r in results))},
        'by_kind': {'positive': agg([r for r in results if not r.get('negative')]),
                    'negative': agg([r for r in results if r.get('negative')])},
        'by_goal': {g: agg([r for r in results if r['goal_type'] == g])
                    for g in sorted(set(r['goal_type'] for r in results))},
        'failures': [{'id': r['id'], 'seed': r['seed'],
                      'verdict': r['score'].get('verdict'),
                      'expect': r['score'].get('expect'),
                      'missing_cites': r['score'].get('must_cite_missing'),
                      'grounding': r['score'].get('grounding_hints')}
                     for r in results if not r['score'].get('passed')],
        'results': results,
    }
    with open(args.out, 'w', encoding='utf-8') as f:
        json.dump(report, f, indent=2)
    o = report['overall']
    print()
    print('=== EVAL SUITE (%s, %s%s) ===' % (args.model, 'thinking' if args.thinking else 'no-thinking',
                                            ', adapter ' + args.adapter if args.adapter else ''))
    print('overall  acc=%.3f  %d/%d passed  verdict_ok=%d grounded=%d gates_ok=%d  calls=%.1f  (%.0fs)'
          % (o['accuracy'], o['passed'], o['tasks'], o['verdict_ok'], o['grounded'],
             o['gates_ok'], o['mean_calls'], report['elapsed_s']))
    for app, a in report['by_app'].items():
        print('  %-9s acc=%.3f %d/%d  verdict_ok=%d grounded=%d'
              % (app, a['accuracy'], a['passed'], a['tasks'], a['verdict_ok'], a['grounded']))
    print('  positives %.3f | negatives %.3f'
          % (report['by_kind']['positive']['accuracy'], report['by_kind']['negative']['accuracy']))
    print('rows -> %s | report -> %s' % (os.path.relpath(rows_out, HERE),
                                         os.path.relpath(args.out, HERE)))


if __name__ == '__main__':
    main()
