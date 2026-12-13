# Baseten sandboxes — measured limits (2026-12-12)

Driver: `bx.py` (token exchange, create/list/delete sandbox, run/poll/sh, volumes).
Everything below was observed against account `kunalkushwahatg@gmail.com` / team `32y7xvq`.

## What works

| Item | Result |
|---|---|
| Auth | `POST https://api.baseten.co/v1/token {"scopes":["sandboxes"]}` with the API key; token lives ~2 h |
| Library image | `baseten/docker-in-sandbox:latest` — real Docker **27.3.1**, git, curl, jq, zsh |
| Internet from sandbox | yes (registry-1.docker.io answers 401 = reachable) |
| Long commands | `post_process` blocks the HTTP call for ~60 s, then CloudFront 504 — must run `waitForCompletion=false` and poll `get_process()` for the pid |
| Ports | `target: 80` is rejected (`ports.target must not be 80`) — publish the app's real port |

## What blocks the harness

1. **Account quota: 4 GB RAM / 2 vCPU.** Requests for 8 GB or 16 GB fail with
   `Quota exceeded: requested memory 8192 MB, but this account's limit is 4096 MB`,
   and 4 vCPU fails with `maximum cpu (2 vCPU) for your account`.
   → **one** sandbox at a time; "10 in parallel" is not available on this account.
2. **Disk: 3.4 GB overlay** (80 % of the 4 GB RAM, i.e. RAM-backed). Volumes are the only
   extra disk and cap **below 5 GiB** (`5Gi` rejected, `2Gi` accepted).
   A ~250 MB image (`youyouorz/ssrf-vulnerable-lab`) already fails with
   `failed to register layer: no space left on device` at 3.3 GB used — Docker needs
   roughly twice the image size while registering layers.
3. **No python3** in `docker-in-sandbox` (only docker/git/curl/jq), so our collector cannot
   run natively; it needs a `python:3.12-slim` + transformers container (~1.5 GB).
4. **Killing dockerd kills the sandbox API** (502 UPSTREAM_ERROR) — there is no clean way to
   move Docker's data root onto the volume at runtime.

Net: one sandbox cannot host a target stack *plus* the collector. To make it work the account
needs ≈16 GB RAM, ≥8 vCPU and a ≥50 GiB volume — a quota increase, not a code change.

## Usage (once quota allows)

```python
import bx
s = bx.create('pygoat', memory=4096, cpu=2, ports=(('sandbox-api', 8080), ('app', 8000)))
c = bx.sbx('pygoat')
status, out = bx.sh(c, 'docker pull pygoat/pygoat:latest', max_wait=600)
bx.server(c, 'docker run -d --name t --network tgt --network-alias target -p 8000:8000 pygoat/pygoat:latest')
code, out, pid = bx.run(c, 'curl -s -o /dev/null -w "%{http_code}" http://127.0.0.1:8000/')
bx.delete('pygoat')
```
