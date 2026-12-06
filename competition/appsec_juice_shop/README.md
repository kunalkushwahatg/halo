# Juice Shop assessment cases

This batch contains six reviewed assessment questions derived from Juice Shop's public MIT-licensed regression assertions at revision `bbcf269708853b5b0456566e66f812e9104117cc`. Each row cites its upstream source. These records summarize expected response behavior from source review. They are not captured runtime responses or claims about every deployment. The policy text defines the scope of each assessment.

`cases.jsonl` holds the inputs. `answer_key.jsonl` holds the reviewed verdicts and citations. Send only the question, policy, and observations to the model. Keep the source metadata for provenance and the answer key for scoring.

The batch contains two supported, two refuted, and two insufficient-evidence judgments. Several questions share an underlying response. Keep all six together in the Juice Shop training family and count them as six assessment questions, not six distinct workflows.

## Live basket API pilot

`capture_basket_pilot.mjs` targets the official Juice Shop 20.5.0 package at `127.0.0.1:3000`. Run it with Node 24 from the same isolated network as a disposable app instance. It registers a fresh test account, reads that account's basket as a guest and after sign-in, and prints one evidence record. The pilot ran inside a WSL user and network namespace with only a loopback interface. The record preserves the two GET paths, status codes, content types, and verbatim response bodies from the disposable basket. Authentication traffic, authorization headers, and cookies are excluded.

`basket_http_capture.json` contains the direct HTTP evidence. Replay it with DeepSeek through Mistral using the Git-ignored credential file and an unused output filename:

```powershell
node --env-file=.env.teachers.txt competition/appsec_juice_shop/replay_basket_pilot.mjs competition/appsec_juice_shop/basket_http_capture.json competition/appsec_juice_shop/basket_http_sft.jsonl
```

The teacher gets the guest observation first. Its expected comparison action releases the recorded signed-in observation, then a second API call produces the verdict and evidence citations. The JSONL keeps both assistant turns in the message history. The capture and replay are separate phases, and the comparison action is specified in the prompt. The earlier `basket_pilot_capture.json` and `basket_pilot_sft.jsonl` use prose observations and are two views of the same pilot case. Use only the direct HTTP version if adding this case to training.

## Live follow-up selection

From PowerShell at the repository root, run the live variant with Ubuntu WSL2 and an unused output filename:

```powershell
node --env-file=.env.teachers.txt competition/appsec_juice_shop/live_basket_pilot.mjs competition/appsec_juice_shop/basket_live_transcript.jsonl
```

The model gets the first response, then chooses whether to repeat the guest read or read the basket as its signed-in owner. The collector executes the selected action inside the running sandbox after the choice arrives. The transcript records the two HTTP responses and the model's answers. The `accepted` field checks the selected comparison, verdict, and citations. The live transcript and replay represent the same test case, so use one for training.
