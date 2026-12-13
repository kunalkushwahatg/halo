"""eval_agent.py — vLLM in-process pentest eval agent.

  python3 eval_agent.py --model Qwen/Qwen3.5-4B [--adapter /lora/checkpoint-27] \
      --target https://... --items /data/eval_pygoat.jsonl --out /output/results_X.jsonl \
      --seeds 1,2,3 --max_turns 40 [--no-thinking] [--push_repo user/dataset]

Per turn: render (canonical SYS + TOOLS + thinking=True) -> generate ->
parse ONE tool call (XML or JSON; never inside think blocks) -> execute it
against the target -> append result -> repeat until no call or max_turns.

The canonical SYS prompt and thinking mode come from eval_lib — identical to
collection and training. Results append to --out (skipping (seed, goal) pairs
already saved, so a restart never duplicates rows) and are pushed to the
dataset repo every 5 episodes plus once at the end.
"""

import os as _os, sys as _sys
# the harness lives at the package root; scripts here run from anywhere
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))

import argparse, json, os, sys, time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

ap = argparse.ArgumentParser()
ap.add_argument('--model', required=True)
ap.add_argument('--adapter', default=None)
ap.add_argument('--target', required=True)
ap.add_argument('--items', required=True)
ap.add_argument('--out', required=True)
ap.add_argument('--seeds', default='1,2,3')
ap.add_argument('--max_turns', type=int, default=40)
ap.add_argument('--max_items', type=int, default=0)
ap.add_argument('--max_tokens', type=int, default=4096)
ap.add_argument('--temp', type=float, default=0.6)
ap.add_argument('--top_p', type=float, default=0.95)
ap.add_argument('--max_lora_rank', type=int, default=64)
ap.add_argument('--thinking', dest='thinking', action='store_true', default=True,
                help='canonical mode: model reasons (default)')
ap.add_argument('--no-thinking', dest='thinking', action='store_false')
ap.add_argument('--push_repo', default=None, help='dataset repo to append results into')
ap.add_argument('--push_name', default=None, help='results/<name>.jsonl inside push_repo')
args = ap.parse_args()

NUDGE = ('NOTE: your last three tool calls were identical. Do not repeat them. '
         'Either probe a different endpoint/parameter, or stop testing now '
         'and write your final findings report ending with DONE.')


def main():
    from vllm import LLM, SamplingParams
    from vllm.lora.request import LoRARequest
    from urllib.parse import urlsplit
    from eval_lib import (parse_calls, strip_calls, split_think, exec_tool, gates, trim,
                          TOOLS, SYS, render_prompt, normalize_tool_calls, set_allowed_hosts)
    from prompts import BUDGET_NOTICE

    target = args.target.rstrip('/')
    set_allowed_hosts([urlsplit(target).netloc])

    lora = None
    llm = LLM(model=args.model, dtype='bfloat16', max_model_len=32768,
              enable_lora=bool(args.adapter), max_lora_rank=args.max_lora_rank, max_loras=1,
              gpu_memory_utilization=0.85, trust_remote_code=True)
    tok = llm.get_tokenizer()
    if args.adapter:
        lora = LoRARequest('eval', 1, args.adapter)
    print('[vllm] loaded adapter=%s temp=%s thinking=%s' % (args.adapter, args.temp, args.thinking), flush=True)

    def render(messages):
        return render_prompt(normalize_tool_calls(messages), tok, thinking=args.thinking)

    episodes = 0

    def push():
        if not args.push_repo:
            return
        try:
            from huggingface_hub import HfApi
            name = args.push_name or os.path.basename(args.out).replace('results_', '').replace('.jsonl', '')
            HfApi(token=os.environ.get('HF_TOKEN')).upload_file(
                path_or_fileobj=args.out, path_in_repo='results/%s.jsonl' % name,
                repo_id=args.push_repo, repo_type='dataset')
            print('[push] results/%s.jsonl' % name, flush=True)
        except Exception as e:
            print('[push-err] %s' % str(e)[:200], flush=True)

    items = [json.loads(l) for l in open(args.items, encoding='utf-8') if l.strip()]
    if args.max_items:
        items = items[:args.max_items]

    # restart-safe: skip (seed, goal_type) rows already in --out
    done_pairs = set()
    if os.path.exists(args.out):
        for l in open(args.out, encoding='utf-8'):
            try:
                r = json.loads(l)
                done_pairs.add((r['seed'], r['goal_type']))
            except Exception:
                pass
    if done_pairs:
        print('[eval] skipping %d already-saved (seed, goal) pairs' % len(done_pairs), flush=True)

    shown = False
    out = open(args.out, 'a', encoding='utf-8')
    try:
        for seed in [int(s) for s in args.seeds.split(',')]:
            sp = SamplingParams(seed=seed, temperature=args.temp, top_p=args.top_p,
                                top_k=20, max_tokens=args.max_tokens)
            if args.thinking and hasattr(sp, 'reasoning_token_budget'):
                sp.reasoning_token_budget = 2560
            for it in items:
                if (seed, it['goal_type']) in done_pairs:
                    continue
                goal = it['user_prompt']
                for a, b in (('http://127.0.0.1:9000', target), ('http://127.0.0.1:8000', target),
                             ('http://localhost:9000', target), ('http://localhost:8000', target)):
                    goal = goal.replace(a, b)
                messages = [{'role': 'system', 'content': SYS}, {'role': 'user', 'content': goal}]
                recent, nudges = [], 0
                finishes = []
                n_multi = 0
                budget_sent = False

                for turn in range(args.max_turns):
                    # budget notice at max_turns-3 (eval/RL only; never in SFT data)
                    if not budget_sent and turn == args.max_turns - 3 and turn > 0:
                        budget_sent = True
                        messages.append({'role': 'user', 'content': BUDGET_NOTICE})
                    messages = trim(messages, render, lambda p: len(tok.encode(p)), 26000)
                    prompt = render(messages)
                    if not shown:
                        shown = True
                        print('[dbg] prompt_tail=%r' % prompt[-400:], flush=True)
                    try:
                        outs = llm.generate([prompt], sp, lora_request=lora)
                    except Exception as e:
                        print('[eval] generate failed: %s' % str(e)[:200], flush=True)
                        messages.append({'role': 'assistant', 'content': 'CONTEXT_LIMIT'})
                        break
                    o = outs[0].outputs[0]
                    finishes.append(str(getattr(o, 'finish_reason', '')))
                    text = o.text
                    if turn == 0 and not hasattr(main, '_shown_out'):
                        main._shown_out = True
                        print('[dbg] out=%r' % text[:400], flush=True)
                    tcs = parse_calls(text)   # family-aware: strips analysis itself
                    if len(tcs) > 1:
                        n_multi += 1
                    if args.thinking:
                        reasoning, content = split_think(text)
                        content = strip_calls(content)
                    else:
                        reasoning, content = '', strip_calls(text)
                    msg = {'role': 'assistant', 'content': content}
                    if reasoning:
                        msg['reasoning_content'] = reasoning
                    if tcs:
                        msg['tool_calls'] = tcs[:1]
                    messages.append(msg)
                    if not tcs:
                        break
                    res = exec_tool(tcs[0])
                    messages.append({'role': 'tool', 'tool_call_id': tcs[0]['id'], 'content': res})
                    sig = json.dumps(tcs[0]['function'], sort_keys=True)
                    recent.append(sig)
                    if len(recent) >= 3 and len(set(recent[-3:])) == 1 and nudges < 2:
                        nudges += 1
                        recent.clear()
                        messages.append({'role': 'user', 'content': NUDGE})

                g = gates(messages)
                row = {'seed': seed, 'goal_type': it['goal_type'], 'messages': messages, 'gates': g,
                       'model': args.model, 'adapter': args.adapter, 'turns': len(messages),
                       'hit_cap': sum(1 for m in messages if m.get('tool_calls')) >= args.max_turns,
                       'n_length': sum(1 for f in finishes if f == 'length'),
                       'ended_truncated': bool(finishes) and finishes[-1] == 'length',
                       'n_multi_tool_turns': n_multi,
                       'finish_reasons': finishes}
                out.write(json.dumps(row, ensure_ascii=False) + '\n')
                out.flush()
                os.fsync(out.fileno())
                episodes += 1
                print('[eval] seed=%d goal=%s gates=%s' % (seed, it['goal_type'], g), flush=True)
                if episodes % 5 == 0:
                    push()
    finally:
        out.close()
    print('[eval] DONE %s (%d new episodes)' % (args.out, episodes), flush=True)
    push()


if __name__ == '__main__':
    main()
