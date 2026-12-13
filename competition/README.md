# Submission — White Circle Halo Competition

Track `ft-gpt-oss`: `openai/gpt-oss-20b`, post-trained with Halo 1.3.0 SFT into a non-destructive web-app audit
agent whose report may only quote what it actually observed.

| What | Where |
|---|---|
| Manifest (the judged fields) | [`submission.yaml`](submission.yaml) |
| One-page summary | [`SUBMISSION.md`](SUBMISSION.md) |
| Harness, data pipeline, eval suite, results, docs | [`appsec_inspect/`](appsec_inspect/) — start with its README |
| Writeup | <https://huggingface.co/spaces/kunalkushwaha/halo-appsec-writeup> (source: `appsec_inspect/docs/WRITEUP.md`) |
| Adapter | <https://huggingface.co/kunalkushwaha/gpt-oss-20b-appsec-lora> |
| Rows, suite, frozen snapshot | <https://huggingface.co/datasets/kunalkushwaha/appsec-trajectories-qwen> |

The judged command, the measured numbers (base 0.250 vs adapter 0.181 over 72 task-seeds) and the limits are all in
[`appsec_inspect/README.md`](appsec_inspect/README.md). Everything else in this directory is upstream Halo and is
untouched.
