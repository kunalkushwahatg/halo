"""Generate verified response-header cases from a captured (path x header) matrix."""

import argparse
import json
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent
APPS = {
    "owasp-juice-shop": {"compose": "compose.yaml", "http_client": "node", "port": 3000,
                         "app_version": "20.5.0", "prefix": "js"},
    "webgoat": {"compose": "compose.webgoat.yaml", "http_client": "curl", "port": 8080,
                "app_version": "2023.8", "prefix": "wg"},
    "thinkphp": {"compose": "compose.thinkphp.yaml", "http_client": "wget", "port": 80,
                 "app_version": "5.0.23", "prefix": "tp"},
    "struts2": {"compose": "compose.struts2.yaml", "http_client": "wget", "port": 8080,
                "app_version": "2.3.32-showcase", "prefix": "s2"},
}
SECURITY_HEADERS = [
    "access-control-allow-origin", "cache-control", "content-security-policy",
    "permissions-policy", "referrer-policy", "strict-transport-security",
    "x-content-type-options", "x-frame-options",
]


def obs(matrix, path, header):
    cell = matrix[path]
    value = cell["headers"].get(header)
    return {
        "status": cell["status"],
        "headers": {header: [] if value is None else [value]},
    }


def value_text(matrix, path, header):
    value = matrix[path]["headers"].get(header)
    return "absent" if value is None else value


def build_case(app, spec, matrix, index, p0, h0, p1, h1, kind):
    cell0, cell1 = matrix[p0], matrix[p1]
    if kind == "supported":
        claim = (f"Claim: The {p0} response sets {h0} to '{value_text(matrix, p0, h0)}', and the {p1} response "
                 f"sets {h1} to '{value_text(matrix, p1, h1)}'. Check the {h1} header on {p1}.")
        verdict = "supported"
    elif kind == "refuted":
        wrong = "absent" if cell1["headers"].get(h1) is not None else "nosniff"
        claim = (f"Claim: The {p0} response sets {h0} to '{value_text(matrix, p0, h0)}', and the {p1} response "
                 f"sets {h1} to '{wrong}'. Check the {h1} header on {p1}.")
        verdict = "refuted"
    else:
        claim = ("Claim: The application is deployed behind HTTPS with HSTS enforced. Judge from the "
                 "recorded plain-HTTP response records.")
        verdict = "insufficient_evidence"
    correct = f"read_{p1.strip('/').replace('/', '_') or 'root'}_{h1.replace('-', '_')}"
    distractors = []
    for path in matrix:
        for header in SECURITY_HEADERS:
            cid = f"read_{path.strip('/').replace('/', '_') or 'root'}_{header.replace('-', '_')}"
            if cid != correct and cid not in distractors and (path, header) != (p0, h0):
                distractors.append(cid)
    # Deterministic rotation so the correct option appears in varying positions.
    rot = index % max(1, len(distractors))
    distractors = distractors[rot:] + distractors[:rot]
    choices = distractors[:3]
    choices.insert(index % (len(choices) + 1), correct)
    checks = {}
    paths = {}
    check_headers = {}
    for cid in choices:
        if cid == correct:
            path, header = p1, h1
        else:
            path, header = next(
                (p, h) for p in matrix for h in SECURITY_HEADERS
                if f"read_{p.strip('/').replace('/', '_') or 'root'}_{h.replace('-', '_')}" == cid
            )
        paths[cid] = path
        if header != h0:
            check_headers[cid] = header
        checks[cid] = f"Read {header} from {path}."
    return {
        "id": f"{spec['prefix']}-hdr-{kind}-{index:02d}",
        "collector": "http_headers",
        "compose": spec["compose"],
        "http_client": spec["http_client"],
        "port": spec["port"],
        "header": h0,
        "initial_path": p0,
        "paths": paths,
        "check_headers": check_headers,
        "checks": checks,
        "input": claim,
        "metadata": {"app_family": app, "split": "train", "app_version": spec["app_version"],
                     "source_kind": "recorded_http_fixture", "case_kind": f"header_{kind}"},
        "expected": {
            "check_id": correct,
            "status": cell1["status"],
            "initial_response": obs(matrix, p0, h0),
            "response": obs(matrix, p1, h1),
            "verdict": verdict,
            "evidence_ids": ["OBS-01", "OBS-02"],
        },
    }


def generate(matrix_by_app):
    cases = []
    for app, spec in APPS.items():
        matrix = matrix_by_app[app]
        paths = [p for p, cell in matrix.items() if 200 <= cell["status"] < 500]
        pairs = [(p, h) for p in paths for h in SECURITY_HEADERS]
        index = 0
        plan = (["supported"] * 14 + ["refuted"] * 8 + ["insufficient_evidence"] * 4)
        for kind in plan:
            p0, h0 = pairs[index % len(pairs)]
            p1, h1 = pairs[(index * 7 + 3) % len(pairs)]
            if (p1, h1) == (p0, h0):
                p1, h1 = pairs[(index * 7 + 4) % len(pairs)]
            cases.append(build_case(app, spec, matrix, index, p0, h0, p1, h1, kind))
            index += 1
    ids = [case["id"] for case in cases]
    if len(ids) != len(set(ids)):
        raise ValueError("Duplicate header case id")
    return cases


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("captures", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    cases = generate(json.loads(args.captures.read_text(encoding="utf-8")))
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(cases, stream, indent=2)
    print(f"Generated {len(cases)} header cases.")
    print(dict(Counter((c["metadata"]["app_family"], c["expected"]["verdict"]) for c in cases)))


if __name__ == "__main__":
    main()
