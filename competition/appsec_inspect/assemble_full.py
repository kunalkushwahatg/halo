"""Assemble the full verified SFT training set from one or more pilot run directories."""

import argparse
import json
import re
from collections import Counter
from pathlib import Path


def read_rows(path: Path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def validate(row):
    case = row["id"]
    messages = row["messages"]
    assert [m["role"] for m in messages] == ["system", "user", "assistant", "tool", "assistant"], case
    first = json.loads(messages[1]["content"])
    call, = messages[2]["tool_calls"]
    tool = json.loads(messages[3]["content"])
    answer = messages[4]["content"].strip()
    verdict = json.loads(re.sub(r"^\s*```(?:json)?\s*|\s*```\s*$", "", answer))
    assert call["id"] == messages[3]["tool_call_id"], case
    assert isinstance(call["function"]["arguments"], dict), case
    assert call["function"]["arguments"]["check_id"] in first["allowed_checks"], case
    assert first["observation"]["id"] == "OBS-01" and tool["id"] == "OBS-02", case
    assert "session" in first["observation"] and "session" in tool, case
    assert verdict["verdict"] in ("supported", "refuted", "insufficient_evidence"), case
    assert sorted(verdict["evidence_ids"]) == ["OBS-01", "OBS-02"], case
    assert row["split"] == "train", case
    return verdict["verdict"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    parser.add_argument("runs", nargs="+", type=Path)
    args = parser.parse_args()
    rows = []
    for run in args.runs:
        rows.extend(read_rows(run / "sft.jsonl"))
    assert rows, "no rows"
    seen = set()
    for row in rows:
        key = (row["id"], row.get("attempt", 1))
        assert key not in seen, f"duplicate exported row {key}"
        seen.add(key)
        validate(row)
    args.destination.mkdir(parents=True, exist_ok=True)
    out = args.destination / "sft.jsonl"
    with out.open("x", encoding="utf-8") as stream:
        for row in rows:
            stream.write(json.dumps(row) + "\n")
    cases = {row["id"] for row in rows}
    summary = {
        "rows": len(rows),
        "distinct_cases": len(cases),
        "app_families": dict(Counter(row["app_family"] for row in rows)),
        "case_kinds": dict(Counter(row.get("case_kind", "live_control") for row in rows)),
        "verdicts": dict(Counter(validate(row) for row in rows)),
        "teacher": rows[0]["teacher"],
    }
    (args.destination / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
