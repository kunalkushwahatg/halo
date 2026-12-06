"""Assemble and validate the accepted pilot rows and prepare one Halo SFT step."""

import argparse
import json
import re
from collections import Counter
from pathlib import Path


def read_rows(path: Path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def build(runs: list[Path], destination: Path):
    rows = []
    verified_outcomes = set()
    for run in runs:
        accepted = {row["id"] for row in read_rows(run / "attempts.jsonl") if row["status"] == "passed"}
        batch = read_rows(run / "sft.jsonl")
        assert {row["id"] for row in batch} == accepted, run
        assert verified_outcomes.isdisjoint(accepted), "Case IDs overlap between runs."
        verified_outcomes.update(accepted)
        rows.extend(batch)
    assert len(rows) == len(verified_outcomes), "Duplicate case IDs."
    assert 30 <= len(rows) <= 50, f"Expected 30 to 50 verified cases, found {len(rows)}."
    families = Counter()
    verdicts = Counter()
    kinds = Counter()
    for row in rows:
        family, case = row["app_family"], row["id"]
        families[family] += 1
        kinds[row.get("case_kind", "earlier_pilot")] += 1
        messages = row["messages"]
        assert [message["role"] for message in messages] == ["system", "user", "assistant", "tool", "assistant"], case
        first = json.loads(messages[1]["content"])
        call, = messages[2]["tool_calls"]
        tool = json.loads(messages[3]["content"])
        answer = messages[4]["content"].strip()
        verdict = json.loads(re.sub(r"^\s*```(?:json)?\s*|\s*```\s*$", "", answer))
        verdicts[verdict["verdict"]] += 1
        assert call["id"] == messages[3]["tool_call_id"], case
        assert call["function"]["arguments"]["check_id"] in first["allowed_checks"], case
        assert first["observation"]["id"] == "OBS-01" and tool["id"] == "OBS-02", case
        assert "session" in first["observation"] and "session" in tool, case
        assert row["split"] == "train", case
    assert set(families) == {"owasp-juice-shop", "webgoat"}, families
    destination.mkdir(parents=True, exist_ok=True)
    with (destination / "sft.jsonl").open("x", encoding="utf-8") as stream:
        for row in rows:
            stream.write(json.dumps(row) + "\n")
    summary = {
        "distinct_cases": len(rows),
        "app_families": dict(families),
        "case_kinds": dict(kinds),
        "verdicts": dict(verdicts),
    }
    (destination / "batch_summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    parser.add_argument("runs", nargs="+", type=Path)
    args = parser.parse_args()
    build(args.runs, args.destination)


if __name__ == "__main__":
    main()
