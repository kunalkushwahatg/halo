# Inspect AI live audit pilots

Run from the repository root with Docker Desktop's Linux engine running, Docker and Compose on PATH, and `MISTRAL_API_KEY` available in the environment or the Git-ignored `.env.teachers.txt` file.

```powershell
uv venv .venv --python 3.11
uv pip install --python .venv/Scripts/python.exe 'inspect-ai==0.3.295' 'mistralai==3.0.0' 'openai==2.54.0'
.venv/Scripts/python.exe competition/appsec_inspect/run_pilot.py competition/appsec_inspect/pilot_run
.venv/Scripts/python.exe competition/appsec_inspect/run_pilot.py competition/appsec_inspect/pilot_run_webgoat --case webgoat
```

Use a fresh output directory for each run. Pass `--env-file` to select a different local credentials file. The Docker image builds from the pinned official Juice Shop release and adds the shell utilities Inspect uses to copy files and run checks. Inspect starts a disposable container without external networking. Only the host-side model client receives the API key.

The shared task loads the case, supplies the first live observation, and executes one approved follow-up selected by the teacher. The basket case creates a disposable account and reads its basket. The WebGoat case uses the official pinned image and reads a selected response header from public pages over container loopback. The case file supplies the approved paths and checks. An empty header array records absence in that response. The header collector excludes response bodies and cookies.

The independent scorer checks the choice, actual HTTP result, verdict, and citations. It verifies that the reason and limitation are present. Semantic review of their wording is separate.

Inspect writes the run under `logs/`. The exporter creates `sft.jsonl` only when a sample passes. The JSONL preserves the tool schema, tool call, HTTP observation, and final response. Count repeats of the same case once when deduplicating.

## Two-app batch

With both sandbox images already available locally, run the 12 training cases twice each:

```powershell
.venv/Scripts/python.exe competition/appsec_inspect/run_pilot.py competition/appsec_inspect/pilot_run_batch --case pilot_batch --attempts 2 --parallel 2 --prebuilt
```

The batch includes the original basket and WebGoat cases plus ten response-header cases. Inspect provisions a new sample sandbox per attempt. The model can select a single fixed read, and the runner rejects extra tool calls before execution. The answer key stays in the scorer. `attempts.jsonl` records pass, rejection, or runtime error for each attempt. `candidates.jsonl` keeps all passing attempts and `sft.jsonl` keeps the first passing row per case ID. `summary.json` reports counts and provider token usage. Review candidate explanations against the recorded observations before using the rows for training.

The case bank presents two to four approved reads and varies the correct option position. Some cases specifically require reading the same page twice. The model receives the task, allowed checks, and initial observation in a single user message. Observations include session state, and the SFT exporter writes tool-call arguments as JSON objects for Inkling's chat template.

To resume from a completed log with fixture or provider errors, pass the earlier output directory through `--resume-from` and choose a new output directory. Recovery preserves scored outcomes, retries only missing or errored case attempts, and reports cumulative token usage. It requires the same ordered case configuration and answer keys. On this laptop, four concurrent cold starts caused WebGoat startup failures.
