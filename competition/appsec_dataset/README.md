# Account response dataset pilot

Run from the checkout root with Node.js:

```powershell
node competition/appsec_dataset/capture_accounts.mjs
```

The collector starts a local account app on loopback. It checks signed-out behavior, creates a test session, and captures authenticated profile and preferences responses. The normal app projection returns public account fields. A separate QA-only projection adds a fabricated session marker so the scorer has positive controls. Partial captures provide the insufficient-evidence cases.

`records/cases.jsonl` contains six captured evidence records. `records/answer_key.jsonl` contains the separate, predefined verdicts and citations. The collector checks that actual responses match the expected view before writing records and keeps session credentials out of both exports. A source hash and evidence hash support repeatability. Treat all six rows as one app family when building splits.
