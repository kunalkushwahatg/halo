"""Generate distinct session and access review cases from ordinary HTTP captures."""

import argparse
import json
from collections import Counter
from pathlib import Path

OWNER = "signed_in_owner"
GUEST = "signed_out"
AFTER_LOGOUT = "signed_out_after_logout"
VERSION = {"owasp-juice-shop": "20.5.0", "webgoat": "2023.8", "dvwa": "1.10"}
PUBLIC_ROUTE = {"owasp-juice-shop": "storefront", "webgoat": "registration", "dvwa": "login"}
INSTRUCTIONS = (
    'Return a status_by_id object mapping both observation IDs to their HTTP statuses. '
    'Also return additional_evidence as "none" if the claim can be settled, or '
    '"session_invalidation_record" if it would require direct evidence about server-side session invalidation.'
)
SESSION_LABEL = {
    GUEST: "a signed-out guest",
    OWNER: "the signed-in test account",
    AFTER_LOGOUT: "the ordinary client after logout",
}


def checked_observation(route: str, capture: dict, identifier: str) -> dict:
    if capture["session"] not in SESSION_LABEL:
        raise ValueError(f"Unexpected session for {route}.")
    return {"id": identifier, **capture}


def build_case(app, routes, route, second_session, initial, kind, claim, truth):
    route_states = routes[route]
    second = route_states[second_session]
    # The teacher sees only sanitized evidence and can select an enumerated observation.
    choices = [(route, second_session)]
    others = [name for name, states in routes.items() if name != route and GUEST in states]
    index = (sum(map(ord, route)) + len(kind)) % len(others)
    choices.extend((others[(index + offset) % len(others)], GUEST)
                   for offset in range(1 + index % min(3, len(others))))
    choices = sorted(choices)
    checks = {}
    observations = {"initial": checked_observation(route, initial, "OBS-01")}
    for label, session in choices:
        check_id = f"read_{label}_{session}"
        recorded = routes[label][session]
        checks[check_id] = (
            f"Read the recorded {recorded['request']['method']} {recorded['request']['path']} "
            f"response for {SESSION_LABEL[session]}."
        )
        observations[check_id] = checked_observation(label, recorded, "OBS-02")

    verdict = "insufficient_evidence" if truth is None else "supported" if truth else "refuted"
    return {
        "id": f"{app}-session-{route}-{kind}",
        "collector": "session_evidence",
        "input": f"Claim: {claim} {INSTRUCTIONS}",
        "checks": checks,
        "observations": observations,
        "metadata": {"app_family": app, "app_version": VERSION[app], "split": "train",
                     "source_kind": "recorded_http_fixture", "case_kind": kind},
        "expected": {
            "check_id": f"read_{route}_{second_session}",
            "status": second["response"]["status"],
            "initial_response": initial["response"],
            "response": second["response"],
            "verdict": verdict,
            "evidence_ids": ["OBS-01", "OBS-02"],
            "status_by_id": {"OBS-01": initial["response"]["status"], "OBS-02": second["response"]["status"]},
            "additional_evidence": "session_invalidation_record" if truth is None else "none",
        },
    }


def succeeds(capture):
    return 200 <= capture["response"]["status"] < 300


def generate(captures):
    cases = []
    for app, routes in captures.items():
        public = PUBLIC_ROUTE[app]
        public_capture = routes[public][GUEST]
        assert succeeds(public_capture)
        for name, states in routes.items():
            if OWNER not in states or GUEST not in states or not succeeds(states[OWNER]):
                continue
            owner, guest = states[OWNER], states[GUEST]
            path = owner["request"]["path"]
            cases.append(build_case(
                app, routes, name, GUEST, owner, "availability",
                f"GET {path} succeeds with a 2xx status both for the signed-in test account and for a signed-out "
                "guest. Compare the status of the same route in both sessions.",
                succeeds(guest),
            ))
            if owner["response"].get("identity") == "test_account":
                cases.append(build_case(
                    app, routes, name, GUEST, owner, "identity",
                    f"GET {path} identifies the disposable test account in the signed-in response while the "
                    "guest response reports an anonymous identity. Compare the identity field in both sessions.",
                    guest["response"].get("identity") == "anonymous",
                ))
            elif name != public and "identity" not in owner["response"]:
                # Skip routes whose captured owner response carries an identity field that
                # contradicts the signed-in premise (whoami can report anonymous).
                cases.append(build_case(
                    app, routes, name, OWNER, public_capture, "response_format",
                    f"The signed-in test account receives a successful application/json GET response from "
                    f"{path}. Use the observed public HTML response as the baseline, then check the signed-in "
                    "route's status and media type.",
                    owner["response"].get("media_type") == "application/json",
                ))
            if AFTER_LOGOUT in states and states[AFTER_LOGOUT]["response"].get("redirect_target") == "login":
                after = states[AFTER_LOGOUT]
                cases.append(build_case(
                    app, routes, name, AFTER_LOGOUT, owner, "logout_route",
                    f"The signed-in test account gets a 2xx from GET {path}, and its ordinary client is "
                    "redirected to sign-in when it opens the same route after logout.",
                    after["response"].get("redirect_target") == "login",
                ))
        if "open_redirect" in routes:
            or_states = routes["open_redirect"]
            if GUEST in or_states and OWNER in or_states:
                guest, owner = or_states[GUEST], or_states[OWNER]
                truth = (
                    guest["response"].get("extra", {}).get("redirect_target") == "external"
                    and owner["response"].get("extra", {}).get("redirect_target") == "external"
                )
                cases.append(build_case(
                    app, routes, "open_redirect", OWNER, guest, "open_redirect",
                    "Claim: GET /redirect?to=https://example.invalid/external responds with a redirect whose "
                    "Location is the external target, both for a signed-out guest and for the signed-in test "
                    "account. Compare the recorded redirect target in both sessions.",
                    truth,
                ))
        if "login_headers" in routes and GUEST in routes["login_headers"]:
            cap = routes["login_headers"][GUEST]
            flags = cap["response"].get("extra", {}).get("set_cookie_flags", {})
            cases.append(build_case(
                app, routes, "login_headers", GUEST, cap, "cookie_flags",
                "Claim: The login response sets its session cookie with the HttpOnly attribute. Re-read the "
                "recorded POST /rest/user/login response and judge the recorded Set-Cookie flags.",
                flags.get("httponly") is True,
            ))
        if "logout" in routes and AFTER_LOGOUT in routes["course"]:
            cases.append(build_case(
                app, routes, "course", AFTER_LOGOUT, routes["logout"][OWNER], "logout_scope",
                "The logout response together with the ordinary client's next GET /WebGoat/attack, without "
                "an authenticated session, proves the server invalidated the previous session. Review the next "
                "page response and judge whether these two observations alone establish server-side invalidation.",
                None,
            ))
    ids = [case["id"] for case in cases]
    if len(ids) != len(set(ids)):
        raise ValueError("Duplicate behavioral case.")
    return cases


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("captures", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    cases = generate(json.loads(args.captures.read_text(encoding="utf-8")))
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(cases, stream, indent=2)
    print(f"Generated {len(cases)} distinct case specifications.")
    print(dict(Counter((case["metadata"]["app_family"], case["expected"]["verdict"]) for case in cases)))


if __name__ == "__main__":
    main()
