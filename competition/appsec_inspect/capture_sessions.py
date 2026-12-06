"""Capture fixed ordinary user journeys from fresh, network-isolated containers."""

import argparse
import concurrent.futures
import json
import subprocess
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
FIXTURES = {
    "owasp-juice-shop": (
        "compose.yaml", "session_juice_shop.mjs", ["/nodejs/bin/node"],
    ),
    "webgoat": (
        "compose.webgoat.yaml", "session_webgoat.sh", ["/bin/bash"],
    ),
}


def docker(*args: str, timeout: int = 60) -> str:
    return subprocess.run(
        ["docker", *args], check=True, text=True, stdout=subprocess.PIPE, timeout=timeout,
    ).stdout.strip()


def capture(fixture: tuple[str, str, list[str]]) -> dict:
    config, script, interpreter = fixture
    compose = ("compose", "-f", str(ROOT / config), "-p", f"halo-fixture-{script.split('.')[0].replace('_', '-')}")
    try:
        docker(*compose, "up", "--no-build", "--detach", "--wait", "--wait-timeout", "130", timeout=145)
        container = docker(*compose, "ps", "--quiet", "default")
        remote = "/tmp/" + script
        docker("cp", str(ROOT / script), f"{container}:{remote}")
        observations = {}
        for line in docker("exec", container, *interpreter, remote, timeout=90).splitlines():
            route, state, path, status, mime, redirect, identity = line.split("\t")
            status = int(status)
            if not 200 <= status < 500:
                print(f"Skipping fixture read {route}/{state} with status {status}.")
                continue
            response = {"status": status}
            for name, value in (("media_type", mime), ("redirect_target", redirect), ("identity", identity)):
                if value != "-":
                    response[name] = value
            observations.setdefault(route, {})[state] = {
                "session": state,
                "request": {"method": "POST" if route == "logout" else "GET", "path": path},
                "response": response,
            }
        return observations
    finally:
        docker(*compose, "down", "--volumes", "--timeout", "5")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    start = time.monotonic()
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(FIXTURES)) as pool:
        captured = dict(zip(FIXTURES, pool.map(capture, FIXTURES.values()), strict=True))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(captured, stream, indent=2)
    for app, routes in captured.items():
        print(f"{app}: {len(routes)} routes; {sum(map(len, routes.values()))} observations.")
    print(f"Capture took {time.monotonic() - start:.1f}s.")


if __name__ == "__main__":
    main()
