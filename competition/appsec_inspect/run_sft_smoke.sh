#!/usr/bin/env bash
set -euo pipefail

pilot=/pilot
recipe=examples/sft/inkling2/inkling2-mini-1gpu-lora.yaml
export PYTHONPATH=/workspace
uv run --no-sync python "$pilot/check_sft_loss.py" "$pilot/sft.jsonl"
uv run --no-sync python - "$recipe" <<'PY'
from pathlib import Path
from sys import argv

import yaml

settings = yaml.safe_load(Path(argv[1]).read_text())
settings.update(
    dataset=["/pilot/sft.jsonl"],
    tools_field="tools",
    train_on_completions_only=True,
    train_on_last_assistant_only=False,
    packing=False,
    test_size=0.1,
    max_steps=1,
    warmup_steps=0,
    gradient_accumulation_steps=1,
    dataset_num_proc=1,
    dataloader_num_workers=0,
    output_dir="/tmp/halo-inkling-sft-smoke",
    eval_strategy="no",
    save_strategy="no",
    push_to_hub=False,
    report_to="none",
    logging_first_step=True,
)
Path("/tmp/halo-sft-smoke.yaml").write_text(yaml.safe_dump(settings))
PY
halo launch sft /tmp/halo-sft-smoke.yaml
