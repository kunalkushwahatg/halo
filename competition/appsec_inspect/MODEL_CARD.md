---
base_model: openai/gpt-oss-20b
library_name: peft
tags:
- halo-competition
- white-circle-halo
- appsec
- security
- agent
- tool-use
- lora
license: apache-2.0
---

# gpt-oss-20b LoRA — evidence-backed web-app security auditing

A rank-16 LoRA adapter for [`openai/gpt-oss-20b`](https://huggingface.co/openai/gpt-oss-20b), trained with
**Halo 1.3.0 SFT** for the **White Circle Halo Competition**, track `ft-gpt-oss`.

The adapter turns the base model into a *non-destructive web-application security auditor*: it drives four tools
(`http`, `bash`, `file_read`, `file_write`) one call per turn in the model's own harmony channels, keeps its
reasoning in the `analysis` channel, and ends the episode with a plain-text report whose every quoted status code,
header or body fragment must come from a tool output it actually observed.

## Files

| checkpoint | contents |
|---|---|
| `checkpoint-34`, `checkpoint-51` | PEFT adapter (`adapter_config.json`, `adapter_model.safetensors`) — attention projections, r=16, α=32 |
| `training_provenance.json`, `moe_expert_token_counts.json` | sink policy, base revision, expert-token counts |

## Training

- Data: 364 audited multi-turn trajectories, distilled from **DeepSeek V4.1 Flash** (Mistral API) against 17
  sandboxed vulnerable apps (Juice Shop, DVWA, VAmPI, crAPI, Hackazon, DVGA, DVWS, Broken Crystals, PyGoat,
  NodeGoat, bWAPP, SQLi-Labs, VulnerableApp, vAPI, SKF Labs, BodgeIt, WebGoat), each trajectory passed a
  deterministic evidence check plus a judge model before it was kept.
- Recipe: `competition/appsec_inspect/configs/halo-gptoss-appsec-lora.yaml` — 3 epochs, effective batch 8,
  lr 1e-4 cosine, warmup 32, max_length 16384, bf16, seed 42, `gpt-oss-harmony.jinja`, completion-only masking on
  every assistant turn (`<|start|>assistant`), `router_aux_loss_coef 0.001`, `attn_implementation
  flash_attention_2`.
- Adapter also published as `kunalkushwaha/gpt-oss-20b-appsec-lora`.

## How to use

With vLLM (LoRA):

```bash
vllm serve openai/gpt-oss-20b --served-model-name target \
  --enable-lora --lora-modules target=kunalkushwaha/gpt-oss-20b-appsec-lora/checkpoint-51
```

With transformers:

```python
from transformers import AutoModelForCausalLM, AutoTokenizer
from peft import PeftModel
tok = AutoTokenizer.from_pretrained("openai/gpt-oss-20b")
model = PeftModel.from_pretrained(
    AutoModelForCausalLM.from_pretrained("openai/gpt-oss-20b", dtype="bfloat16"),
    "kunalkushwaha/gpt-oss-20b-appsec-lora/checkpoint-51")
```

Prompt it with the harness system prompt and tool schema from
`competition/appsec_inspect/prompts.py`; the model answers in harmony channels
(`<|channel|>analysis`, `<|channel|>commentary to=functions.http`, `<|channel|>final`).

## Evaluation

`bash competition/appsec_inspect/run_eval.sh kunalkushwaha/gpt-oss-20b-appsec-lora` — 24 held-out tasks over
BodgeIt, WebGoat and a generated Flask app (two negative controls each), served from a frozen recorded snapshot so
it needs no Docker and no tokens. Numbers, the base row and the per-task rows are in the competition submission
(`competition/submission.yaml`, `competition/SUBMISSION.md`).

## Limits

Small eval set (24 tasks; one task is four points). Non-destructive by construction: no persistence, no DoS, no
database resets; minimal proofs only (one disposable account, echo/arithmetic markers). Use it on systems you are
authorized to test.

## Acknowledgment

Trained for the White Circle Halo Competition with Halo 1.3.0. Data distilled from DeepSeek V4.1 Flash through
the Mistral API. Base model: `openai/gpt-oss-20b` (Apache-2.0).
