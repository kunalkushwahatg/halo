# Two-app response-header pilot

From PowerShell at the repository root, with Ubuntu WSL2 and the local teacher credential file:

```powershell
node --env-file=.env.teachers.txt competition/appsec_batch/run_pilot.mjs competition/appsec_batch/pilot_results
```

The output directory must be unused. The launcher starts pinned official Juice Shop and WebGoat packages in one isolated network with only loopback. The applications are stopped when collection ends. The collector reads one public page on each app and projects three allowlisted response headers from each response. It records a null value when a selected header is absent. It excludes cookies and bodies.

The collector has no app-specific request code. The app entries in `cases.json` supply the loopback ports and page paths. The launcher still has app-specific startup commands because Juice Shop runs on Node and WebGoat runs on Java.

The runner sends each claim and its observation to DeepSeek. `answer_key.json` supplies the expected verdicts after collection and is never sent to the teacher. `capture.jsonl` holds the HTTP observations, `results.jsonl` keeps every grading outcome, and `sft.jsonl` contains the accepted examples. The six assessments correspond to two physical HTTP page responses and are grouped by app family.

Pass an existing capture file as the second argument to rerun teacher grading without launching the apps again. This pilot covers verdict generation from a single observation. The separate live basket pilot covers model-selected follow-up.
