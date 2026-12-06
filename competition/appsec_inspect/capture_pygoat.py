"""Capture PyGoat public-page guest observations and a (path x header) matrix for eval cases."""

import argparse
import json
import subprocess
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
COMPOSE = ("compose", "-f", str(ROOT / "compose.pygoat.yaml"), "-p", "halo-eval-pygoat")
PORT = 8000
HEADERS = [
    "cache-control", "content-security-policy", "content-type", "permissions-policy",
    "referrer-policy", "strict-transport-security", "x-content-type-options", "x-frame-options",
]
ROUTES = ["/", "/login", "/register", "/about", "/home/", "/profile/", "/labs/", "/logout/"]


def docker(*args: str, timeout: int = 90) -> str:
    return subprocess.run(["docker", *args], check=True, text=True, stdout=subprocess.PIPE, timeout=timeout).stdout


def fetch(container: str, path: str, cookie: str | None = None) -> dict:
    args = ["docker", "exec", container, "wget", "-q", "-O", "/dev/null", "-S", "--timeout=12", "--max-redirect=0"]
    if cookie:
        args += ["--header", f"Cookie: {cookie}"]
    args.append(f"http://127.0.0.1:{PORT}{path}")
    out = subprocess.run(args, capture_output=True, text=True, timeout=60).stderr
    status = 000
    headers = {}
    for line in out.splitlines():
        if line.startswith("  HTTP/"):
            status = int(line.split()[1])
        name, sep, value = line.partition(":")
        if sep and name.strip().lower() in HEADERS + ["location", "set-cookie"]:
            headers.setdefault(name.strip().lower(), []).append(value.strip())
    return {"status": status, "headers": headers}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    start = time.monotonic()
    try:
        docker(*COMPOSE, "up", "--detach", "--wait", "--wait-timeout", "200", timeout=220)
        container = docker(*COMPOSE, "ps", "--quiet", "default").strip()
        routes = {}
        for path in ROUTES:
            routes[path] = fetch(container, path)
        matrix = {}
        for path in ["/", "/login", "/register", "/about"]:
            matrix[path] = {h: fetch(container, path)["headers"].get(h, [None])[0] for h in HEADERS}
            matrix[path]["status"] = fetch(container, path)["status"]
        result = {"routes": routes, "matrix": matrix}
    finally:
        docker(*COMPOSE, "down", "--volumes", "--timeout", "5")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(result, stream, indent=2)
    for path, r in routes.items():
        print(f"{path:12s} status={r['status']} location={r['headers'].get('location', ['-'])[0][:40]}")
    print(f"Captured in {time.monotonic() - start:.1f}s")


if __name__ == "__main__":
    main()
