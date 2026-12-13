# A 20B model that audits a web app, and has to prove what it saw

*White Circle Halo Competition, track `ft-gpt-oss` · @kunalkushwahatg · public fork commit `0f3699c8`*

Public page: <https://huggingface.co/spaces/kunalkushwaha/halo-appsec-writeup> (this file is its text).

## Why this exists

Finding bugs is the easy half. A small model will write down `HTTP 200` for a request it never sent, or paste a
header it remembers from a similar app, and the report still reads perfectly. Train on output like that and the
habit sticks: the model learns the shape of a finding and skips the part where it looks at the response.

So the target was narrower than "an AI pentester". One tool call per turn against a live app. Stop when the goal
is settled, instead of fuzzing for ten more turns. Then a final report where every quoted byte exists in a tool
output from the same episode.

## How it was built

**One module, four tools.** `eval_lib.py` owns the system prompt, the tools (`http`, `bash`, `file_read`,
`file_write`), the harmony rendering and the executor. Collection, training, serving and eval all import it, so a
format change cannot make training and eval disagree. It did, twice, before the prompt and the thinking setting
moved into one place.

**Teacher trajectories, then a filter that can say no.** A teacher model (DeepSeek V4.1 Flash through the Mistral
API) drove that harness against 17 sandboxed vulnerable apps, one episode per task, each on a fresh container,
non-destructively: read-only probes, one disposable account at most, echo and arithmetic markers for
command-execution proofs. Every episode then had to survive three filters:

1. gates a script can check: one tool call per turn, matching ids, final message ends with `DONE`;
2. literal evidence: every fragment quoted in the report must appear in an earlier tool output;
3. a judge model returning KEEP, SLICE or DROP.

Cutting a finished trajectory at turn k to fake an early stop is not one of the filters. I tried it, then dropped
the idea: it trains a report whose evidence the shortened prefix never contained. **364 rows survived.**

**Training.** Halo SFT on `gpt-oss-20b`: LoRA r16/α32 on the attention projections, 3 epochs, effective batch 8,
lr 1e-4 cosine, `max_length` 16384, seed 42. Harmony chat template with completion-only masking on *every*
assistant turn. The shipped gpt-oss SFT template drops tool turns, which trains a model that never calls a tool.

**Two bugs that each produced a believable number.** A harmony call arrives as
`<|channel|>commentary to=functions.http` and vLLM stops right after the arguments object, so a parser waiting for
`<|call|>` parses nothing and every episode ends blank. And an adapter that is only downloaded is not served:
without `--enable-lora --lora-modules` the server answers from base weights and the run looks exactly like an
adapter run.

**An eval anyone can run.** The judge machine has no Docker and no route to our containers, so the three target
apps are frozen instead: responses recorded off the live apps (141 BodgeIt, 57 WebGoat, 46 for the generated
Flask app) and served by a small replay server. `run_eval.sh` starts the snapshot, serves the model, runs the 24
tasks and prints the block. One GPU, no tokens, no containers, and both sides of a comparison read byte-identical
evidence.

## Numbers

24 held-out tasks, 8 per app, two negative controls each, on three app families that appear nowhere in training:
BodgeIt, WebGoat, and a generated Flask app. Seeds 1, 2, 3 on one RTX PRO 6000, temperature 0.6, top_p 0.95, 24
turns. A task counts only if the verdict is right, the report is grounded, and the gates pass.

| side | accuracy | grounded | mean tool calls |
|---|---|---|---|
| base `openai/gpt-oss-20b` | **0.250** (18/72) | 53/72 | 6.6 |
| + adapter, checkpoint-51 | 0.139 (10/72) | 60/72 | 5.1 |
| + adapter, checkpoint-34 | **0.181** (13/72) | 57/72 | 5.4 |

Per app, checkpoint-34 against the base: BodgeIt **8/24 vs 6/24**, WebGoat 0/24 vs 1/24, Flask app 5/24 vs 11/24.

Read straight: the adapter changes format and evidence discipline, and it did not move accuracy on unseen apps the
way I wanted. One family up, one down, one flat. Both checkpoints are published and both numbers are in the
manifest, because reporting only the good half is not a measurement.

The base model's failures are instructive. It stops early on some tasks (a report after one call), loops until
the turn budget on others, and on WebGoat, a client-side app behind a session, declares the target blocked. The
adapter spends its turns and then stops.

## Reproduce

```bash
# base
bash competition/appsec_inspect/run_eval.sh
# adapter
bash competition/appsec_inspect/run_eval.sh kunalkushwaha/gpt-oss-20b-appsec-lora/checkpoint-34
```

Train (Halo 1.3.0 image, one RTX PRO 6000):

```bash
hf jobs run --detach --flavor rtx-pro-6000 --secrets HF_TOKEN \
  -v hf://datasets/kunalkushwaha/appsec-trajectories-qwen:/data:ro \
  public.ecr.aws/whitecircle/halo:blackwell-1.3.0 -- \
  bash -c 'cp -r /data/sft /work/sft && halo launch sft /work/sft/halo-gptoss-v4.yaml'
```

Check the harness before trusting it:

```bash
python -X utf8 competition/appsec_inspect/test_eval_offline.py
PREFLIGHT_ONLY=1 bash competition/appsec_inspect/run_eval.sh
```

## Third-party material

Base model `openai/gpt-oss-20b` (Apache-2.0). Trainer Halo 1.3.0 (White Circle). Serving vLLM. Teacher DeepSeek
V4.1 Flash via the Mistral API. Targets: OWASP Juice Shop, DVWA, VAmPI, crAPI, Hackazon, DVGA, DVWS, Broken
Crystals, PyGoat, NodeGoat, bWAPP, SQLi-Labs, VulnerableApp, vAPI, SKF Labs, BodgeIt, WebGoat, and generated Flask
apps. No external training datasets.

## Platforms used

- **Hugging Face Jobs** (GPU): all SFT training runs, every vLLM eval run, and the final measurement.
- **Hugging Face Hub**: adapter, dataset, eval suite, frozen snapshot.
- **Docker locally**: the 17 vulnerable apps used to capture the trajectories.
- **Mistral API**: the teacher model that wrote them.

## What is still wrong

- 24 tasks means one task is worth four points, and two negative controls per app is a small sample. A single swing
  moves the headline.
- WebGoat renders lessons client-side behind a session, so the snapshot covers its lesson endpoints only. It is a
  wall for both sides.
- A request the recording never saw falls back to the same path without its query, then to the app's recorded 404.
  Novel payloads therefore reach recorded pages, not a live parser.
- Non-destructive by design, which rules out the bug classes that need persistence or load.
- Most remaining failures are protocol failures, where the model stops before writing a report, rather than wrong
  findings.
- Next step with another week: more held-out tasks, and training the stop decision on its own with last-turn-only
  loss instead of mixing it into every token.
