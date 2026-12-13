# Submission

<!-- One page at most. This file says in words what submission.yaml says in fields, so keep the two in step:
update this file in the same commit as the manifest, and state no number here that the manifest does not hold. -->

## Track

- Track: ft-gpt-oss
- Model: openai/gpt-oss-20b
- Category (optimization tracks): —
- Reference row (optimization tracks): —
- Best-use tracks: none
- Team lead: @kunalkushwahatg
- Branch of the public fork that holds the final code: work

## What changed and why

We post-trained `openai/gpt-oss-20b` with a LoRA adapter (Halo 1.3.0 SFT, `halo launch sft`) on 364 audited
multi-turn AppSec audit trajectories, distilled from DeepSeek V4.1 Flash and captured from 17 sandboxed
vulnerable apps. One module (`eval_lib`) is the single source of truth for the system prompt, the four tools
(`http`, `bash`, `file_read`, `file_write`), the harmony rendering and the tool executor, so collection, SFT,
serving and evaluation see byte-identical formats: one tool call per turn, thinking preserved in the model's own
analysis channel, and a final plain-text report that may cite only output the agent actually observed.

Two things decide whether such a model is *measurable*, and both are part of this submission:

1. **The judged command runs anywhere.** The 24-task suite scores a model against a frozen snapshot of the three
   targets (`fixtures/replay_cache.json.gz`, recorded off the live containers by `record_fixtures.py`), served by
   `replay_server.py`. No Docker, no tunnels, no API tokens, and the base model and the adapter see byte-identical
   evidence.
2. **The scored output is grounded.** A literal-snippet check requires every quoted status code, header or body
   fragment in the final report to appear in a prior tool output, so a report cannot invent evidence.

## Result

- Headline: held-out task accuracy on the 24-task suite, base model vs adapter (0-1), 24 tasks x seeds 1,2,3.
- Numbers: **base `openai/gpt-oss-20b` = 0.250 (18/72)**, **adapter (checkpoint-34) = 0.181 (13/72)**, same
  command, same seeds (1,2,3), same frozen snapshot. Per app: BodgeIt **6/24 -> 8/24** (the adapter is better
  there), WebGoat 1/24 -> 0/24, generated Flask app 11/24 -> 5/24. Grounded reports rise (53 -> 57 of 72) and the
  model stops earlier (6.6 -> 5.4 tool calls). So the adapter improves one family and the evidence discipline, and
  regresses the other two: reported as measured, not cherry-picked.
- Conditions: gpt-oss-20b bf16 served by vLLM on 1x RTX PRO 6000, temperature 0.6, top_p 0.95, 24 turns,
  seeds 1,2,3; training on 1x RTX PRO 6000 (blackwell-1.3.0 image), 3 epochs, seed 42, lr 1e-4 cosine,
  max_length 16384, LoRA r16 on attention projections, 364 rows.

## Writeup

Public, no sign-in: <https://huggingface.co/spaces/kunalkushwaha/halo-appsec-writeup>

## How to reproduce

```bash
bash competition/appsec_inspect/run_eval.sh                                  # base model
bash competition/appsec_inspect/run_eval.sh kunalkushwaha/gpt-oss-20b-appsec-lora/checkpoint-34   # the adapter
```

1 GPU, one command per side, ~25 minutes each for 24 tasks x 3 seeds. The script starts the replay targets,
serves the model (vLLM when the image has it, otherwise transformers), runs the suite and prints the block.

## What it builds on

OWASP Juice Shop, DVWA, VAmPI, crAPI, Hackazon, DVGA, DVWS, Broken Crystals, BodgeIt, WebGoat and generated
Flask apps (sandboxed targets), Halo (trainer and SFT), vLLM (serving), DeepSeek V4.1 Flash via the Mistral API
(teacher). No external datasets.

## What the numbers do not show

Two serving defects were found and fixed while measuring, and both are worth recording because each silently
produced a plausible number: (a) a harmony tool call arrives as `<|channel|>commentary to=functions.http`, often
with a doubled channel header, and vLLM stops right after the arguments object, so a parser waiting for `<|call|>`
sees no call and the episode ends blank; (b) an adapter that is merely *downloaded* is not served — without
`--enable-lora --lora-modules` the server answers from the base weights, and the run looks like an adapter run.
The script now prints what it serves and the parser is tested against captured engine output.

## Limits

24 tasks over three app families; one task is four points. Two negative controls per app is a small sample.
WebGoat renders its lessons client-side, so replay covers its lesson endpoints only. A request the recording
never saw falls back to the same path without its query, then to the app's recorded 404. Assessment is
defensive and non-destructive: no persistence, no DoS, no database resets. Most remaining failures are protocol
failures — the model stops before writing a report — rather than wrong findings; the per-task rows show which.

## Acknowledgment

- Rules read and accepted by: @kunalkushwahatg, 2026-12-06
