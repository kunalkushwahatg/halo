"""Assert supervision of each tool call and verdict using Halo's SFT collator."""

import argparse
import json
import re
from pathlib import Path

from datasets import load_dataset
from transformers import AutoConfig, AutoTokenizer, GenerationConfig

from halo.data.collators.factory import select_data_collator
from halo.data.pipeline.text_rows import build_chat_row_processor, render_row_conversation
from halo.data.turn_markers import resolve_eos_token_ids

INKLING = "thinkingmachines/Inkling-2-Mini"
MODEL_MARKER = "<|message_model|>"
TOOL_MARKER = "<|message_tool|>"
END = "<|end_message|>"
CALL = re.compile(r"<\|message_model\|>run_check<\|content_invoke_tool_json\|>(.+?)" + re.escape(END), re.DOTALL)
VERDICT = re.compile(r"<\|message_model\|><\|content_text\|>(.+?)" + re.escape(END), re.DOTALL)


def token_positions(offsets, start, end):
    return [i for i, (left, right) in enumerate(offsets) if left < end and right > start]


def verify(data_file: Path, model: str, max_length: int):
    tokenizer = AutoTokenizer.from_pretrained(model)
    tokenizer.pad_token = "<|endoftext|>"
    model_config = AutoConfig.from_pretrained(model)
    generation_config = GenerationConfig.from_pretrained(model)
    settings = {"conversation_field": "messages", "tools_field": "tools"}
    processor = build_chat_row_processor(
        tokenizer, max_length=max_length, **settings,
        eos_token_ids=resolve_eos_token_ids(tokenizer, model_config, generation_config),
    )
    collator = select_data_collator(
        tokenizer, packing=False, train_on_completions_only=True, train_on_last_assistant_only=False,
        assistant_message_template=MODEL_MARKER, model_config=model_config, generation_config=generation_config,
    )
    rows = load_dataset("json", data_files=str(data_file), split="train")
    coverage = []
    for row in rows:
        identifier = row["id"]
        rendered = render_row_conversation(row, tokenizer, **settings)
        tokenized = tokenizer(rendered, add_special_tokens=False, return_offsets_mapping=True)
        processed = processor(row)
        ids = processed["input_ids"]
        assert 0 < len(ids) < max_length, f"{identifier}: empty or truncated SFT input"
        assert ids[:len(tokenized["input_ids"])] == tokenized["input_ids"], identifier
        labels = collator([processed])["labels"][0].tolist()
        call = CALL.search(rendered)
        verdict = VERDICT.search(rendered, rendered.index(TOOL_MARKER))
        assert call and verdict and '"check_id"' in call[1] and '"verdict"' in verdict[1], identifier
        tool_start = rendered.index(TOOL_MARKER)
        tool_end = rendered.index(END, tool_start) + len(END)

        offsets = tokenized["offset_mapping"]
        call_positions = token_positions(offsets, *call.span(1))
        verdict_positions = token_positions(offsets, *verdict.span(1))
        observation_positions = token_positions(offsets, tool_start, tool_end)
        assert call_positions and all(labels[i] == ids[i] for i in call_positions), f"{identifier}: tool call masked"
        assert verdict_positions and all(labels[i] == ids[i] for i in verdict_positions), f"{identifier}: verdict masked"
        assert observation_positions and all(labels[i] == -100 for i in observation_positions), (
            f"{identifier}: tool observation receives unintended supervision"
        )
        assert all(labels[i] == -100 for i in token_positions(offsets, 0, call.start())), (
            f"{identifier}: prompt supervised"
        )
        coverage.append((len(call_positions), len(verdict_positions), len(observation_positions)))
    assert coverage, "No training rows checked."
    print(json.dumps({
        "rows": len(rows), "tool_payload_tokens_supervised": sum(row[0] for row in coverage),
        "final_verdict_tokens_supervised": sum(row[1] for row in coverage),
        "tool_observation_tokens_ignored": sum(row[2] for row in coverage),
    }))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("data", type=Path)
    parser.add_argument("--model", default=INKLING)
    parser.add_argument("--max-length", type=int, default=8192)
    args = parser.parse_args()
    verify(args.data, args.model, args.max_length)


if __name__ == "__main__":
    main()
