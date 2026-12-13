# Teaching a 20B model to audit a web app, and proving it with evidence

*White Circle Halo Competition — track `ft-gpt-oss` · Team lead: @kunalkushwahatg*

> This file is the text for the public writeup (HuggingFace Space or Lovable). Replace the two numbers marked
> **TODO** with the values in `competition/submission.yaml` before publishing, and link the published page in the
> manifest's `writeup` field.

## The problem

A security-audit agent is judged on two things at once: *did it find the real bug*, and *can you believe the
report*. Small models fail the second one constantly — they write a confident report quoting a status code they
never saw, or a header copied from a similar bug they memorised. Training on such reports bakes the habit in.

So the target was a 20B model that (a) drives tools one call per turn against a live app, (b) stops when the goal
is settled instead of fuzzing, and (c) writes a report whose every quoted byte exists in a tool output it
observed.

## Method

**One harness, one format.** `eval_lib.py` owns the system prompt, the four tools (`http`, `bash`, `file_read`,
`file_write`), the chat rendering and the tool executor. Collection, training, serving and evaluation import it, so
the model never has to unlearn a format change between phases.

**Teacher trajectories, then a filter that can say no.** A teacher model (DeepSeek V4.1 Flash through the Mistral
API) drove the harness against 17 sandboxed vulnerable apps, one episode per task, each against a freshly reset
container, non-destructively (one disposable account at most; echo/arithmetic markers for command-execution
proofs). Every episode then faced three filters: programmatic gates (one tool call per turn, matching ids, report
ends with `DONE`), a literal-evidence check (every quoted fragment must appear in a prior tool output), and a
judge pass that returned KEEP / SLICE / DROP. Truncating a finished trajectory to fake an early stop was
explicitly rejected: it teaches a report with evidence the prefix never contained. 364 rows survived.

**Halo SFT.** `gpt-oss-20b`, LoRA r16/α32 on attention projections, 3 epochs, effective batch 8, lr 1e-4 cosine,
max_length 16384, harmony template with completion-only masking on **every** assistant turn
(`<|start|>assistant` — the shipped gpt-oss SFT template drops tool turns, which would train a model that never
calls a tool).

**Two bugs worth their own paragraph.** (1) The harmony tool call is emitted as
`<|channel|>commentary to=functions.http`, often with a doubled channel header, and vLLM stops the generation
right after the arguments object — so a parser that waits for `<|call|>` or slices from the last channel marker
sees no call at all and the episode silently ends. (2) Serving an adapter is not implied by "downloading" it:
two of our early eval runs reported adapter numbers that were in fact the base model, because the server was
started without `--enable-lora`. Both are now impossible to hit quietly: the parser is tested against captured
engine output, and the eval script prints what it is actually serving.

**An eval anyone can run.** The judge machine has no Docker and no way to reach our containers, so the three
target apps are frozen into a response snapshot (`fixtures/replay_cache.json.gz`, recorded off the live apps) and
served by a small replay server. `run_eval.sh` starts the snapshot, serves the model, runs the 24 tasks and prints
the block: no tokens, no containers, and the base model and the adapter see byte-identical evidence.

## Results

24 held-out tasks (8 per app; BodgeIt, WebGoat, a generated Flask app; two negative controls per app), seeds
1,2,3 on one RTX PRO 6000, temperature 0.6, top_p 0.95, 24 turns. A task counts only if the verdict is correct,
the report is grounded, and the gates pass.

| side | accuracy | grounded | mean tool calls |
|---|---|---|---|
| base `openai/gpt-oss-20b` | **0.250** (18/72) | 53/72 | 6.6 |
| + adapter, checkpoint-51 | 0.139 (10/72) | 60/72 | 5.1 |
| + adapter, checkpoint-34 | **0.181** (13/72) | 57/72 | 5.4 |

Per app (checkpoint-34 vs base): BodgeIt **8/24 vs 6/24**, WebGoat 0/24 vs 1/24, generated Flask app 5/24 vs
11/24. The adapter is *better* on BodgeIt and on grounding, and worse on the Flask app — the honest summary is
that 364 teacher rows move format and evidence discipline reliably, while task accuracy on unseen apps does not
follow, and the earlier checkpoint is the better of the two.

What the base model does badly is instructive: it stops early on some tasks (a report after one call), it loops
until the turn budget on others, and on WebGoat — a client-side-rendered app behind a session — it declares the
target blocked. The adapter is trained to spend its turns and then stop.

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

## Third-party material

Base model `openai/gpt-oss-20b` (Apache-2.0). Trainer Halo 1.3.0 (White Circle). Serving vLLM. Teacher DeepSeek
V4.1 Flash via the Mistral API. Targets: OWASP Juice Shop, DVWA, VAmPI, crAPI, Hackazon, DVGA, DVWS, Broken
Crystals, PyGoat, NodeGoat, bWAPP, SQLi-Labs, VulnerableApp, vAPI, SKF Labs, BodgeIt, WebGoat, and generated Flask
apps. No external training datasets.

## Platforms used

- **Hugging Face Jobs** (GPU): all SFT training runs, every vLLM evaluation run, and the final measurement.
- **Hugging Face Hub**: the adapter, the dataset, the eval suite and the frozen snapshot.
- **Docker (local)**: the 17 vulnerable apps used to capture the trajectories.
- **Mistral API**: the teacher model that wrote the trajectories.

## Limits

24 tasks: one task is four points, and two negative controls per app is a small sample. WebGoat's lessons render
client-side, so replay covers its lesson endpoints only; a request no recording contains falls back to the same
path without its query. Everything is non-destructive by design, which rules out bug classes that need
persistence or load.
