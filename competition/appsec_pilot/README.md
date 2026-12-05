# Halo AppSec pilot

Six synthetic black-box records exercise one judgment: whether a captured response body discloses a session identifier. The records are fabricated fixtures for checking the scorer. Real application captures are a separate milestone.

## Run the smoke check

```powershell
node score.mjs smoke_predictions.jsonl
```

The included smoke predictions deliberately contain a missing citation, an unsupported finding, and an omitted prediction. Expect four correct verdicts, three evidence-backed correct answers, one unsupported finding, and one missing prediction out of six cases.

## Evaluate a model

1. Give the model only `cases.jsonl`. For each record, request the following shape in `predictions.jsonl`:

   ```json
   {"id":"session-01","verdict":"supported","evidence_ids":["OBS-01"]}
   ```

2. Run `node score.mjs predictions.jsonl`. The scorer checks the verdict and exact match to the reviewed evidence IDs. In this pilot, each case has one predetermined sufficient citation set. A reviewer should evaluate the meaning of free-form rationales separately.
3. For the real-data pilot, save redacted observations from existing defensive regression checks in a local application you control. Record the app family and revision, and review the expected verdict and citations before asking a model to judge it.

Keep `answer_key.jsonl` with the evaluator. The input file represents the evidence available to the model.
