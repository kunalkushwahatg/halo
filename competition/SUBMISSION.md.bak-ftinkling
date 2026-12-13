# Submission

<!-- One page at most. This file says in words what submission.yaml says in fields, so keep the two in step:
update this file in the same commit as the manifest, and state no number here that the manifest does not hold. -->

## Track

- Track: ft-inkling
- Model: thinkingmachines/Inkling-2-Mini
- Category (optimization tracks): <!-- data-processing | tokenization | sft-step-time | async-rl | weight-sync | other -->
- Reference row (optimization tracks): <!-- the row ID, the same value as extra.reference_row in submission.yaml -->
- Best-use tracks: <!-- modal, baseten, nebius, openrouter, firecrawl, lovable, white-circle, or none -->
- Team lead: @kunalkushwahatg
- Branch of the public fork that holds the final code: work

## What changed and why

We post-trained `thinkingmachines/Inkling-2-Mini` with a rank-16 LoRA adapter (Halo 1.3.0 SFT, 1x H200) on 142 verified multi-turn defensive AppSec audit trajectories distilled from DeepSeek V4.1 Flash and captured from sandboxed OWASP Juice Shop / WebGoat instances. The adapter exposes a portable one-tool `run_check(check_id)` contract and returns supported/refuted/insufficient_evidence verdicts with cited evidence, so any pentest/review harness can plug it in. It is better than the base model on held-out PyGoat cases (see Result), with fewer unsupported closures.

## Result

- Headline: held-out eval accuracy (PyGoat, 12 recorded cases, mean of 3 seeds) — base EVAL_BASE vs adapter EVAL_ADAPTER (accuracy, 0-1).
- Conditions: Inkling-2-Mini bf16, 1x H200, temperature 0.7, seeds 1/2/3, identical prompts, evidence and sampling; training: 4 epochs, seed 42, lr 1e-4 cosine, max_length 8192, LoRA r16, 142 rows.

## How to reproduce

```bash
bash competition/appsec_inspect/run_eval.sh kunalkushwaha/inkling2-mini-appsec-lora
```

1 GPU, H200, ~30 minutes (eval on 12 held-out cases, 3 seeds).

## What it builds on

OWASP Juice Shop, OWASP WebGoat, PyGoat (sandboxed targets), Inspect AI (harness), Halo (trainer), DeepSeek V4.1 Flash via Mistral API (teacher). No external datasets.

## Limits

Eval is 12 held-out cases from one unseen app family; trained on Juice Shop + WebGoat only. Defensive assessment of recorded evidence, not autonomous exploitation. GPU cost ~$2.50 total on HF Jobs (per-minute billing).

## Acknowledgment

<!-- Filled once per participant, after reading the Competition Terms and the README of this branch. -->

- Rules read and accepted by: @kunalkushwahatg, 2026-12-06
