# Teacher development comparison

Six independently labeled scenarios are derived from Sonatype's public Nexus Repository documentation. The settings exports and status records are illustrative observations, not live captures. The cases belong to the Nexus development family. Keep them out of SFT and final testing.

From the repository root, validate the files and preview the request count without making API calls:

```powershell
node competition/appsec_teacher_dev/compare_teachers.mjs --dry-run
```

The runner calls Mistral Large 4 and DeepSeek V4.1 Flash through the Mistral API. Both calls use `MISTRAL_API_KEY`. If you stored it in the Git-ignored `.env.teachers` file, load it with Node's `--env-file` option. Use a temporary output directory for raw teacher responses:

```powershell
node --env-file=.env.teachers competition/appsec_teacher_dev/compare_teachers.mjs (Join-Path $env:TEMP 'halo-teacher-dev-results')
```

The script sends the same question, policy, and observations to each model. Scoring compares the predicted verdict and observation IDs against the separate answer key. Review each model's rationale for factual support before choosing a teacher. The six-case result is a pilot and should be expanded before relying on a close margin.
