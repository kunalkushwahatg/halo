"""Capture a (path x security-header) response matrix from fresh isolated containers."""

import argparse
import concurrent.futures
import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent
HEADERS = [
    "access-control-allow-origin", "cache-control", "content-security-policy", "content-type",
    "permissions-policy", "referrer-policy", "strict-transport-security",
    "x-content-type-options", "x-frame-options",
]
APPS = {
    "owasp-juice-shop": (
        "compose.yaml", 3000, "node",
        ["/", "/about", "/photo-wall", "/deluxe-membership", "/robots.txt",
         "/rest/products/search", "/video", "/profile"],
    ),
    "webgoat": (
        "compose.webgoat.yaml", 8080, "curl",
        ["/WebGoat/login", "/WebGoat/registration", "/WebGoat/", "/WebGoat/password-reset"],
    ),
    "thinkphp": (
        "compose.thinkphp.yaml", 80, "wget",
        ["/", "/index.php", "/public/index.php", "/admin.php"],
    ),
    "struts2": (
        "compose.struts2.yaml", 8080, "wget",
        ["/", "/index.action", "/WEB-INF/web.xml"],
    ),
}
NODE_PROBE = (
    "fetch(process.argv[1], {redirect: 'manual'}).then(async r => {"
    "const h = process.argv[2];"
    "const v = r.headers.get(h);"
    "console.log(JSON.stringify({status: r.status, value: v === null ? null : v}));"
    "await r.body?.cancel();"
    "}).catch(() => process.exitCode = 1)"
)


def docker(*args: str, timeout: int = 60) -> str:
    return subprocess.run(
        ["docker", *args], check=True, text=True, stdout=subprocess.PIPE, timeout=timeout,
    ).stdout.strip()


def capture(app: str, spec: tuple) -> dict:
    config, port, client, paths = spec
    project = f"halo-headers-{app}"
    compose = ("compose", "-f", str(ROOT / config), "-p", project)
    try:
        docker(*compose, "up", "--no-build", "--detach", "--wait", "--wait-timeout", "130", timeout=145)
        container = docker(*compose, "ps", "--quiet", "default")
        matrix = {}
        for path in paths:
            cell = {"status": 0, "headers": {}}
            for header in HEADERS:
                url = f"http://127.0.0.1:{port}{path}"
                if client == "node":
                    out = docker("exec", container, "/nodejs/bin/node", "-e", NODE_PROBE, url, header, timeout=30)
                    data = json.loads(out)
                    cell["status"] = data["status"]
                    cell["headers"][header] = data["value"]
                elif client == "wget":
                    proc = subprocess.run(
                        ["docker", "exec", container, "/bin/wget", "-q", "-O", "/dev/null", "-S",
                         "--timeout=12", url],
                        capture_output=True, text=True, timeout=30,
                    )
                    for line in proc.stderr.splitlines():
                        if line.startswith("  HTTP/"):
                            cell["status"] = int(line.split()[1])
                        name, sep, val = line.partition(":")
                        if sep and name.strip().lower() == header:
                            cell["headers"][header] = val.strip()
                else:
                    out = docker(
                        "exec", container, "curl", "--silent", "--show-error", "--noproxy", "*",
                        "--max-time", "12", "--dump-header", "-", "--output", "/dev/null",
                        "--write-out", "\n%{http_code}", url, timeout=30,
                    )
                    *header_lines, status_line = out.strip().splitlines()
                    cell["status"] = int(status_line)
                    for line in header_lines:
                        name, sep, val = line.partition(":")
                        if sep and name.strip().lower() == header:
                            cell["headers"][header] = val.strip()
            matrix[path] = cell
        return matrix
    finally:
        docker(*compose, "down", "--volumes", "--timeout", "5")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(APPS)) as pool:
        captured = dict(zip(APPS, pool.map(lambda kv: capture(*kv), APPS.items()), strict=True))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(captured, stream, indent=2)
    for app, matrix in captured.items():
        present = sum(1 for cell in matrix.values() for v in cell["headers"].values() if v is not None)
        print(f"{app}: {len(matrix)} paths x {len(HEADERS)} headers, {present} present")


if __name__ == "__main__":
    main()
