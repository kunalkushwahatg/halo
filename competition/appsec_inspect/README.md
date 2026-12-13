# appsec harness — autonomous web-app pentest agent (Halo competition, ft-inkling)

Distill a frontier teacher into a small model that probes a live web app with
tools, stops on evidence, and writes a grounded report. **eval_lib.py is the
single source of truth** — every other file imports the SYS prompt, TOOLS
schema, and renderer from it. Train, eval, and serve see byte-identical
formats.

## Layout

```
appsec_inspect/
  prompts.py            ALL prompts: SYSTEM_PROMPT, BUDGET_NOTICE, GOAL_TEMPLATES,
                         SCOPED_TEMPLATES, APP_GOALS (per-app schedules + negative
                         controls), JUDGE_SYSTEM_PROMPT, SLICE_REWRITE_PROMPT
  eval_lib.py            CORE: imports SYS from prompts; TOOLS, render_prompt,
                         parse_calls, exec_tool (live safety: host allowlist, /tmp
                         realpath, stripped bash env, INFRA/DESTR block), gates,
                         trim, split_think
  collect.py             Teacher (OpenRouter) episode collector against a live
                         target. APP_GOALS schedule, per-endpoint preflight,
                         reasoning into reasoning_content. Discards length-cut /
                         blank-reasoning / no-DONE rows.
  audit_judge.py         LLM judge over raw rows -> KEEP / SLICE / DROP (with
                         first_proof_turn; deterministic pre-checks are free)
  build_v2.py            KEEP rows -> training set (SYS normalized to canonical,
                         dedup, pair-safe truncate at 15 calls, drop >16384 tok)
  eval_agent.py          vLLM in-process student loop (canonical SYS, thinking
                         on, one tool/turn, restart-safe, push every 5 eps)
  eval_all.py            Submit base+adapters to HF Jobs, wait, judge, report
  judge_eval.py          Judge already-finished eval jobs
  judge_core.py          SHARED strict judge + job polling + report summarize
  eval_custom.py         In-job runner: generated app + eval (no tunnel needed)
  run_eval.py            HF Jobs runner (pygoat items)
  gen_app.py             Generate a seeded vulnerable Flask app + manifest
  gen_eval_items.py      Eval goal items for the generated app
  test_eval_offline.py   GPU-free test suite (74 checks) — run after ANY change
  configs/               Halo SFT LoRA recipes (max_length 16384)
  targets/               Dockerfiles + compose files for local target apps
  data/                  datasets, audits, eval items, results, downloads
  legacy/                Everything from the v1 data phase — reference only
```

## Canonical settings (do not fork)

- **SYS / TOOLS**: only from `eval_lib`. collect, build, eval, serve all use them.
- **thinking=True**: the template pre-opens a think block; reasoning travels in
  `reasoning_content` (Halo's `preserve_thinking` renders it identically).
  thinking=False via `--no-thinking` only for ablations.
- **Limits**: ctx 32768, trim 26000, per-turn max_tokens 4096 (+2560 reasoning),
  episode cap 40 eval / 25 collection, http result 3300, bash 2100, judge input 190k.

## Commands

```bash
# 1. test the harness (no GPU; live checks need EVAL_TEST_TARGET=...)
python test_eval_offline.py

# 2. collect teacher episodes (local docker target)
docker run -d --name juice-local -p 3000:3000 bkimminich/juice-shop:latest
TARGET=http://127.0.0.1:3000 TEACHER_API_KEY=... WORKER_ID=0 \
  OUT=data/raw_0.jsonl N_EPISODES=25 SEED=5000 python collect.py

# 3. audit + build training set
python audit_judge.py --in data/raw_all.jsonl --out data/audit_raw.jsonl
python build_v2.py           # -> data/train_qwen_v2.jsonl + train_v2.parquet

# 4. train (Halo, inside the whitehalo container)
halo launch sft configs/halo-qwen35-appsec-lora.yaml -n 1 -- --report_to=none

# 5. eval (HF Jobs; mounts harness files from the dataset repo!)
python eval_all.py --target http://127.0.0.1:9000 --seeds 1,2,3 --max_turns 40
```

## Rules of engagement

- Eval keeps cap-hit episodes (timeouts score 0 and are tracked); **collection
  discards** length-cut/no-DONE episodes.
- Judge errors (`None`) never enter the scored denominator.
- Safety is enforced live in `exec_tool` (not just reported by `gates`).
- After ANY harness change: re-run `test_eval_offline.py` (must be ALL PASS)
  and re-upload `eval_lib.py` + `eval_agent.py` to the HF dataset repo — the
  eval jobs mount the repo copies, not local files.

## Data (data/)

| file | what |
| --- | --- |
| train_qwen.jsonl | v1 raw teacher trajectories (546 rows, 93 audit-KEEP) |
| audit_judge.jsonl | LLM judge verdicts over the 546 v1 rows |
| train_qwen_v2.jsonl / train_v2.parquet | clean v2 training set (26 rows: dedup'd, 11 bad rows dropped) |
| eval_custom.jsonl / eval_pygoat.jsonl | held-out eval goal items |
| eval_report*.json | latest eval reports |
| _dl/ | results downloaded from the HF dataset repo |
| results/ | raw eval episode rows |
