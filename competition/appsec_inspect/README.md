# appsec_inspect — evidence-backed AppSec audit agent, end to end

Everything behind the `ft-gpt-oss` submission to the White Circle Halo Competition: the harness that captures and
scores trajectories, the Halo SFT recipe, the 24-task held-out suite, and the command the judges run.

```
competition/appsec_inspect/
├─ run_eval.sh              ★ the judged command: score the base model or an adapter, no Docker, no tokens
├─ run_eval_suite.py           the suite runner: agent loop, scoring, report
├─ eval_lib.py                 harness: system prompt, four tools, harmony rendering, tool executor
├─ prompts.py                  goal templates and app schedules (one source of truth for prompts)
├─ audit_judge.py              deterministic gates + literal-evidence check (+ the LLM judge used offline)
├─ replay_server.py            serves the frozen target snapshot the eval runs against
├─ replay_cache.py             builds a cache from recorded trajectories
├─ record_fixtures.py          records the live containers into that snapshot (needs the targets up)
├─ run_suite_job.py            runs run_eval.sh on an HF Jobs GPU
├─ make_gptoss_sft.py          converts the Qwen-shaped SFT rows to harmony shape
├─ test_eval_offline.py        offline regression tests for the harness (no network, no model)
├─ harmony.jinja               the gpt-oss chat template the model was trained and served with
├─ configs/                    the Halo SFT recipe
├─ evaldata/eval_prompts.jsonl the 24 held-out tasks (8 per app, 2 negative controls each)
├─ fixtures/replay_cache.json.gz  frozen responses of the three eval targets (141 / 57 / 46)
├─ results/                    recorded runs: base model and both adapter checkpoints
├─ collection/                 the dataset pipeline: capture, filter, judge, split, build SFT rows
├─ docs/                       writeup, model card, dataset card
├─ tools/                      the trajectory viewer used while auditing rows
└─ targets/                    docker targets for the 17 capture apps (+ reset scripts)
```

## The judged command

```bash
bash competition/appsec_inspect/run_eval.sh                                                  # base model
bash competition/appsec_inspect/run_eval.sh kunalkushwaha/gpt-oss-20b-appsec-lora/checkpoint-34
```

It (1) starts three replay servers on `127.0.0.1:18107-18109` from `fixtures/replay_cache.json.gz`, (2) serves the
model — vLLM when the image has it, otherwise transformers with the adapter applied through PEFT — and (3) runs
24 tasks × the requested seeds, then prints the block. It needs one GPU, no network to the targets and no API
keys. `SEEDS`, `MAX_TURNS`, `OUT`, `ENGINE` (`auto|vllm|hf`) and `MAX_ITEMS` are the knobs.

## Measured

24 held-out tasks × seeds 1,2,3 on one RTX PRO 6000, temperature 0.6, top_p 0.95 (`results/`):

| side | accuracy | grounded | mean calls |
|---|---|---|---|
| base `openai/gpt-oss-20b` | 0.250 (18/72) | 53/72 | 6.6 |
| adapter checkpoint-51 | 0.139 (10/72) | 60/72 | 5.1 |
| adapter checkpoint-34 | 0.181 (13/72) | 57/72 | 5.4 |

Per app, checkpoint-34 vs base: BodgeIt 8/24 vs 6/24, WebGoat 0/24 vs 1/24, generated Flask app 5/24 vs 11/24.

## Why the harness looks like this

- **One format everywhere.** `eval_lib` owns the prompt, the tool schema, the rendering and the executor, so
  collection, training, serving and evaluation cannot drift apart.
- **Grounded or it does not count.** Every quoted status code, header or body fragment in a final report must
  appear in a prior tool output (`audit_judge.quote_grounded`), and a task passes only with the right verdict.
- **A target that anyone can run.** The judges have no Docker, so the three apps are a recorded snapshot served
  locally: identical evidence for the base model and the adapter, and no shared state between parallel runs.
- **Two serving traps are pinned by tests.** A harmony tool call is `<|channel|>commentary to=functions.http …`
  and vLLM stops right after the arguments object, so no `<|call|>` may be required; and an adapter that is only
  downloaded is not served — `--enable-lora --lora-modules` (under a name other than the base model's) is.

## Data pipeline (collection/)

`collect.py` drives a teacher model (DeepSeek V4.1 Flash via the Mistral API) against one sandboxed app per
episode; `build_v3.py` applies format gates, the evidence check and the judge, and writes the SFT rows;
`prepare_dataset.py` makes the split that keeps the eval apps out of training. 364 rows survived from 17 apps.
The rows, the recipe output and the suite are published on the Hub as
`kunalkushwaha/appsec-trajectories-qwen`.

## Tests

```bash
python -X utf8 test_eval_offline.py          # harness regressions: parsing, gates, grounding, prompt rendering
PREFLIGHT_ONLY=1 bash run_eval.sh            # the replay targets answer, then exit
```

## Docs

- `docs/WRITEUP.md` — the public writeup (method, results, reproduce, limits).
- `docs/MODEL_CARD.md`, `docs/DATASET_CARD.md` — the Hub cards.
