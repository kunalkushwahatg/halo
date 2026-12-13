---
tags:
- halo-competition
- white-circle-halo
- appsec
- agent-trajectories
- sft
license: apache-2.0
---

# AppSec audit trajectories + held-out eval suite (White Circle Halo Competition)

Everything the `ft-gpt-oss` submission needs, in one repository: the SFT rows, the 24-task held-out suite, the
frozen target snapshot the eval command serves, and the recorded results. Built for the White Circle Halo
Competition with **Halo 1.3.0**.

## Contents

| path | what it is |
|---|---|
| `sft/sft_v4.jsonl` | 364 audited multi-turn trajectories, `messages` + per-row `tools` (the SFT dataset) |
| `sft/sft_v4_gptoss.jsonl` | the same rows harmony-shaped (reasoning in `thinking`, tool-call prose in `content`) |
| `sft/halo-gptoss-v4.yaml` | the Halo SFT recipe used for the published adapter |
| `evalcode/eval_prompts.jsonl` | the 24 held-out tasks (8 per app, 2 negative controls each) |
| `results/*.json(l)` | recorded evaluation runs: report + one row per task-seed |
| `evalcode/*.py` | the harness the rows were collected with (also in the submission's git tree) |

## How the rows were made

1. **Capture.** A teacher (DeepSeek V4.1 Flash through the Mistral API) drove the harness against 17 sandboxed
   vulnerable apps, one tool call per turn, with a single system prompt and a single tool schema. Every episode
   ran against a freshly reset container; writes were bounded (one disposable account, benign echo markers).
2. **Deterministic checks.** Format gates (JSON validity, exactly one tool call per assistant turn, matching
   tool-call ids, report ends with `DONE`), a literal-evidence check (every quoted status/header/body fragment in
   the report must appear in a prior tool output), and no-infrastructure-access rules.
3. **Judge pass.** A judge model marked each episode KEEP / SLICE / DROP; only intact rows that passed every
   check were kept. Truncating a trajectory was rejected as a training signal: it teaches ungrounded reports.
4. **Split.** The three eval apps (BodgeIt, WebGoat, a generated Flask app) never appear in training.

## Held-out suite and the replay snapshot

The suite is 24 tasks over those three apps: reflected/stored XSS, SQLi (endpoint-scoped and broad), IDOR, BFLA,
missing headers, CORS, upload, and negative controls that must be refuted. Scoring requires the right verdict, a
grounded report, and the gates above.

The three apps are not shipped as containers. `fixtures/replay_cache.json.gz` is a snapshot recorded off the live
apps (141 responses for BodgeIt, 57 for WebGoat, 46 for the generated app) and `replay_server.py` serves it, so the
eval command runs with no Docker, no tunnels and no tokens, and both sides of a comparison see identical evidence.

## Licence and provenance

- Rows were produced by an API teacher; they are released for research use in this competition (Apache-2.0 for the
  data files). Base model: `openai/gpt-oss-20b`.
- The vulnerable apps referenced are third-party open-source projects, used only as local targets; their code is
  not redistributed here.
- No secrets are stored: the harness strips `TEACHER_API_KEY`, `HF_TOKEN` and the rest of the environment before a
  trajectory runs a shell command, and the rows contain target URLs only.
