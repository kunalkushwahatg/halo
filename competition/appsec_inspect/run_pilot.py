import argparse
import json
import os
from collections import Counter
from hashlib import sha256
from pathlib import Path

from audit import ROOT, audit_task, load_case, run_check
from dotenv import load_dotenv
from inspect_ai import eval as inspect_eval
from inspect_ai.model import get_model
from inspect_ai.scorer import CORRECT
from inspect_ai.tool import ToolDef

MODEL = "mistral/deepseek-v4-1-flash-1017"


def training_message(message):
    row = {"role": message.role, "content": message.text}
    if message.role == "assistant" and message.tool_calls:
        row["tool_calls"] = [{
            "id": call.id,
            "type": "function",
            "function": {"name": call.function, "arguments": call.arguments},
        } for call in message.tool_calls]
    if message.role == "tool":
        row["tool_call_id"] = message.tool_call_id
    return row


def write_jsonl(path: Path, rows: list[dict]) -> None:
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")


def read_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    parser.add_argument("--case", choices=("basket", "webgoat", "pilot_batch"), default="basket")
    parser.add_argument("--case-file", type=Path, help="Read an automatically generated case list.")
    parser.add_argument("--temperature", type=float, help="Override the teacher sampling temperature.")
    parser.add_argument("--env-file", type=Path, default=Path(".env.teachers.txt"))
    parser.add_argument("--prebuilt", action="store_true", help="Reuse the locally built sandbox image.")
    parser.add_argument("--attempts", type=int, choices=(1, 2, 3, 4), default=1)
    parser.add_argument("--keep", type=int, choices=(1, 2, 3), default=1,
                        help="Passing attempts kept per case in sft.jsonl.")
    parser.add_argument("--parallel", type=int, choices=(1, 2, 3, 4), default=1)
    parser.add_argument("--resume-from", type=Path, help="Retry only missing or errored attempts from an earlier run.")
    args = parser.parse_args()
    load_dotenv(args.env_file)
    if not os.environ.get("MISTRAL_API_KEY", "").strip():
        parser.error("MISTRAL_API_KEY is missing.")

    loaded = (json.loads(args.case_file.read_text(encoding="utf-8"))
              if args.case_file else load_case(args.case))
    cases = loaded if isinstance(loaded, list) else [loaded]
    case_spec = [
        {**case, "expected": case["expected"] if "expected" in case else
         json.loads((ROOT / case["answer_key"]).read_text(encoding="utf-8"))}
        for case in cases
    ]
    case_fingerprint = sha256(json.dumps(case_spec, sort_keys=False).encode()).hexdigest()
    by_id = {case["id"]: case for case in cases}
    planned = [(case["id"], epoch) for case in cases for epoch in range(1, args.attempts + 1)]
    outcomes = []
    candidates = []
    recovery_ids = {}
    previous_usage = {}
    if args.resume_from:
        previous_usage = json.loads((args.resume_from / "summary.json").read_text(encoding="utf-8"))
        prior = read_jsonl(args.resume_from / "attempts.jsonl")
        planned_set = set(planned)
        if previous_usage.get("case_fingerprint") != case_fingerprint or previous_usage["planned_attempts"] != len(planned) or any(
            (row["id"], row["epoch"]) not in planned_set for row in prior
        ):
            parser.error("The prior run used a different case or attempt schedule.")
        outcomes = [row for row in prior if row["status"] != "error"]
        candidates = read_jsonl(args.resume_from / "candidates.jsonl")
        completed = {(row["id"], row["epoch"]) for row in outcomes}
        recovery_ids = {
            f"{case_id}--attempt-{epoch}": (case_id, epoch)
            for case_id, epoch in planned if (case_id, epoch) not in completed
        }
        if not recovery_ids:
            parser.error("The prior run has no infrastructure failures or missing attempts to retry.")
        cases = [{**by_id[case_id], "id": scheduled_id}
                 for scheduled_id, (case_id, _) in recovery_ids.items()]
    args.output.mkdir()
    temperature = args.temperature if args.temperature is not None else 0.3 if args.attempts > 1 else 0
    logs = inspect_eval(
        audit_task(cases, temperature=temperature),
        model=get_model(MODEL, conversation_api=False),
        log_dir=str(args.output / "logs"),
        log_model_api=False,
        log_realtime=False,
        ctl_server=False,
        sandbox_prebuilt=args.prebuilt,
        max_samples=args.parallel,
        max_sandboxes=args.parallel,
        epochs=1 if recovery_ids else args.attempts,
        fail_on_error=False,
    )
    for sample in (sample for log in logs for sample in (log.samples or [])):
        case_id, epoch = recovery_ids.get(sample.id, (sample.id, sample.epoch))
        accepted = (not sample.error and bool(sample.scores)
                    and all(score.value == CORRECT for score in sample.scores.values()))
        outcomes.append({"id": case_id, "epoch": epoch,
                         "status": "error" if sample.error else "passed" if accepted else "rejected"})
        if not accepted:
            continue
        tool = ToolDef(run_check(by_id[case_id]))
        row = {
            "id": case_id,
            **sample.metadata,
            "teacher": MODEL,
            "tools": [{"type": "function", "function": {
                "name": tool.name,
                "description": tool.description,
                "parameters": tool.parameters.model_dump(mode="json", exclude_none=True),
            }}],
            "messages": [training_message(message) for message in sample.messages],
        }
        candidates.append({**row, "epoch": epoch})
    unique = {}
    per_case_counts = Counter(row["id"] for row in candidates)
    for row in sorted(candidates, key=lambda candidate: (candidate["id"], candidate["epoch"])):
        kept = unique.setdefault(row["id"], [])
        if len(kept) < args.keep:
            kept.append({key: value for key, value in row.items() if key != "epoch"} | {"attempt": row["epoch"]})
    flat = [row for rows in unique.values() for row in rows]
    write_jsonl(args.output / "attempts.jsonl", outcomes)
    write_jsonl(args.output / "candidates.jsonl", candidates)
    counts = Counter(row["status"] for row in outcomes)
    model_usage = [usage for log in logs for usage in log.stats.model_usage.values()]
    summary = {
        "planned_attempts": len(planned),
        "case_fingerprint": case_fingerprint,
        "recorded_attempts": len(outcomes),
        "passed": counts["passed"],
        "rejected": counts["rejected"],
        "errors": counts["error"],
        "repeat_case_passes": len(candidates) - len(unique),
        "unique_cases_passed": len(unique),
        "exported_rows": len(flat),
        "input_tokens": previous_usage.get("input_tokens", 0) + sum(usage.input_tokens for usage in model_usage),
        "output_tokens": previous_usage.get("output_tokens", 0) + sum(usage.output_tokens for usage in model_usage),
    }
    (args.output / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2))
    if not flat:
        print("No accepted row. See the Inspect log.")
        return 1
    write_jsonl(args.output / "sft.jsonl", flat)
    print(f"Exported {len(flat)} accepted row(s) across {len(unique)} case(s).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
