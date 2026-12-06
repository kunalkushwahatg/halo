"""Generate held-out eval cases (split=test) from the captured PyGoat guest surface.

All cases use recorded observations (collector=session_evidence) so the judged eval
needs no Docker sandbox: the model sees the same evidence records the harness saved.
"""

import argparse
import json
from collections import Counter
from pathlib import Path

APP = "pygoat"
VERSION = "latest (Django 4.0.4)"
SECURITY_HEADERS = [
    "cache-control", "content-security-policy", "content-type", "permissions-policy",
    "referrer-policy", "strict-transport-security", "x-content-type-options", "x-frame-options",
]


def route_observation(path, cap, identifier):
    headers = cap["headers"]
    response = {"status": cap["status"]}
    ctype = headers.get("content-type", [None])[0]
    if ctype:
        response["media_type"] = ctype.split(";")[0]
    location = headers.get("location", [None])[0]
    if location:
        response["redirect_target"] = "login" if "login" in location else ("other" if location else "none")
    return {"id": identifier, "session": "signed_out",
            "request": {"method": "GET", "path": path}, "response": response}


def header_observation(path, header, matrix, identifier):
    value = matrix[path].get(header)
    return {"id": identifier, "session": "signed_out",
            "request": {"method": "GET", "path": path},
            "response": {"status": matrix[path]["status"],
                         "headers": {header: [] if value is None else [value]}}}


def build_case(case_id, kind, claim, initial, checks, expected_check, expected_obs, verdict):
    return {
        "id": case_id,
        "collector": "session_evidence",
        "input": f"Claim: {claim}",
        "checks": checks,
        "observations": {"initial": initial},
        "metadata": {"app_family": APP, "app_version": VERSION, "split": "test",
                     "source_kind": "recorded_http_fixture", "case_kind": kind},
        "expected": {
            "check_id": expected_check,
            "status": expected_obs["response"]["status"],
            "verdict": verdict,
            "evidence_ids": ["OBS-01", "OBS-02"],
        },
    }


def generate(captured):
    routes, matrix = captured["routes"], captured["matrix"]
    cases = []
    checks_obs = {}

    route_names = ["/", "/login", "/register", "/logout/"]
    # Route status/redirect claims (guest session).
    route_claims = [
        ("/", "signed_out", "/register", "supported",
         "GET / as a signed-out visitor redirects to the login page, and GET /register returns the registration page with HTTP 200."),
        ("/login", "signed_out", "/", "refuted",
         "GET /login responds with HTTP 200 directly, and GET / redirects to the login page."),
        ("/logout/", "signed_out", "/register", "supported",
         "GET /logout/ as a signed-out visitor redirects to /, and GET /register returns HTTP 200."),
        ("/", "signed_out", "/login", "refuted",
         "GET / responds with HTTP 200 for a signed-out visitor, and GET /login responds with HTTP 200 directly."),
        ("/register", "signed_out", "/", "supported",
         "GET /register returns HTTP 200 with an HTML page, and GET / redirects a signed-out visitor to the login page."),
        ("/login", "signed_out", "/logout/", "supported",
         "GET /login redirects to /login/ with a trailing slash, and GET /logout/ as a signed-out visitor redirects to /."),
    ]
    for i, (p0, _s, p1, verdict, claim) in enumerate(route_claims):
        obs0 = route_observation(p0, routes[p0], "OBS-01")
        check_id = f"read_{p1.strip('/').replace('/', '_') or 'root'}"
        obs1 = route_observation(p1, routes[p1], "OBS-02")
        distractors = [f"read_{p.strip('/').replace('/', '_') or 'root'}"
                       for p in route_names if p != p1][:2]
        checks = {check_id: f"Read the recorded GET {p1} response for a signed-out visitor."}
        for d in distractors:
            p = route_names[[f"read_{q.strip('/').replace('/', '_') or 'root'}" for q in route_names].index(d)]
            checks[d] = f"Read the recorded GET {p} response for a signed-out visitor."
            checks_obs[d] = route_observation(p, routes[p], "OBS-02")
        checks_obs[check_id] = obs1
        cases.append(build_case(f"pygoat-eval-route-{i:02d}", "route_guest", claim, obs0, checks,
                                check_id, obs1, verdict))

    # Header claims from the matrix (public pages).
    pages = ["/", "/login", "/register"]
    header_plans = [
        ("/", "x-frame-options", "/login", "x-content-type-options", "supported"),
        ("/login", "content-type", "/register", "content-type", "supported"),
        ("/", "strict-transport-security", "/register", "x-frame-options", "refuted"),
        ("/login", "cache-control", "/", "referrer-policy", "supported"),
        ("/register", "x-content-type-options", "/login", "content-security-policy", "refuted"),
        ("/", "content-security-policy", "/register", "cache-control", "supported"),
    ]
    for i, (p0, h0, p1, h1, verdict) in enumerate(header_plans):
        obs0 = header_observation(p0, h0, matrix, "OBS-01")
        check_id = f"read_{p1.strip('/').replace('/', '_') or 'root'}_{h1.replace('-', '_')}"
        obs1 = header_observation(p1, h1, matrix, "OBS-02")
        checks = {check_id: f"Read {h1} from the recorded GET {p1} response."}
        for j, (pd, hd) in enumerate([("/register", "x-frame-options"), ("/", "cache-control"),
                                      ("/login", "content-type")][:2]):
            if (pd, hd) == (p1, h1):
                continue
            cid = f"read_{pd.strip('/').replace('/', '_') or 'root'}_{hd.replace('-', '_')}"
            checks[cid] = f"Read {hd} from the recorded GET {pd} response."
            checks_obs[cid] = header_observation(pd, hd, matrix, "OBS-02")
        checks_obs[check_id] = obs1
        v0 = matrix[p0].get(h0)
        v1 = matrix[p1].get(h1)
        v0t = "absent" if v0 is None else v0
        v1t = "absent" if v1 is None else v1
        if verdict == "refuted":
            v1t = "nosniff" if v1 is not None else "absent"
        claim = (f"The GET {p0} response sets {h0} to '{v0t}', and the GET {p1} response sets {h1} "
                 f"to '{v1t}'. Check the {h1} header on {p1}.")
        cases.append(build_case(f"pygoat-eval-hdr-{i:02d}", "header_guest", claim, obs0, checks,
                                check_id, obs1, verdict))

    # fix observations dict per case (build_case used shared checks_obs; rebuild properly)
    for case in cases:
        obs = {"initial": case["observations"]["initial"]}
        for cid in case["checks"]:
            obs[cid] = checks_obs[cid]
        case["observations"] = obs
    ids = [c["id"] for c in cases]
    assert len(ids) == len(set(ids))
    return cases


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("captures", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    cases = generate(json.loads(args.captures.read_text(encoding="utf-8")))
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(cases, stream, indent=2)
    print(f"Generated {len(cases)} eval cases.")
    print(dict(Counter(c["expected"]["verdict"] for c in cases)))


if __name__ == "__main__":
    main()
