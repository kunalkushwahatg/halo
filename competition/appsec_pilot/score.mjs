import { readFileSync } from 'node:fs';

const verdicts = new Set(['supported', 'refuted', 'insufficient_evidence']);

function readRecords(path, label) {
  const records = new Map();
  const contents = readFileSync(path, 'utf8');
  for (const [index, line] of contents.split(/\r?\n/).entries()) {
    if (!line.trim()) continue;
    const record = JSON.parse(line);
    if (typeof record?.id !== 'string' || !record.id || records.has(record.id)) {
      throw new Error(`${label} line ${index + 1}: expected a unique case ID.`);
    }
    records.set(record.id, record);
  }
  return records;
}

function validateAnswer(answer, label) {
  if (!verdicts.has(answer.verdict) || !Array.isArray(answer.evidence_ids) ||
      !answer.evidence_ids.every((id) => typeof id === 'string')) {
    throw new Error(`${label} ${answer.id}: expected a valid verdict and a list of evidence IDs.`);
  }
}

const predictionPath = process.argv[2];
if (!predictionPath) {
  console.error('Usage: node score.mjs <predictions.jsonl>');
  process.exit(2);
}

try {
  const cases = readRecords(new URL('./cases.jsonl', import.meta.url), 'Cases');
  const answers = readRecords(new URL('./answer_key.jsonl', import.meta.url), 'Answer key');
  const predictions = readRecords(predictionPath, 'Predictions');
  for (const prediction of predictions.values()) {
    if (!cases.has(prediction.id)) throw new Error(`Unknown prediction case: ${prediction.id}`);
    validateAnswer(prediction, 'Prediction');
  }
  if (answers.size !== cases.size) throw new Error('Case and answer-key counts must match.');

  const results = [];
  for (const testCase of cases.values()) {
    const expected = answers.get(testCase.id);
    if (!expected) throw new Error(`Missing answer key for ${testCase.id}.`);
    validateAnswer(expected, 'Answer key');
    const availableIds = new Set(testCase.observations.map(({ id }) => id));
    const requiredIds = new Set(expected.evidence_ids);
    if (!requiredIds.size || !expected.evidence_ids.every((id) => availableIds.has(id))) {
      throw new Error(`Answer key for ${testCase.id} must cite available observations.`);
    }

    const prediction = predictions.get(testCase.id);
    const evidenceIds = prediction?.evidence_ids ?? [];
    const citedIds = new Set(evidenceIds);
    const verdictCorrect = prediction?.verdict === expected.verdict;
    const citationsCorrect = citedIds.size === evidenceIds.length &&
      citedIds.size === requiredIds.size && evidenceIds.every((id) => requiredIds.has(id));
    results.push({
      id: testCase.id,
      expected_verdict: expected.verdict,
      predicted_verdict: prediction?.verdict ?? null,
      expected_evidence_ids: expected.evidence_ids,
      predicted_evidence_ids: evidenceIds,
      verdict_correct: verdictCorrect,
      evidence_backed_correct: verdictCorrect && citationsCorrect,
      unsupported_finding: prediction?.verdict === 'supported' && expected.verdict !== 'supported',
    });
  }

  console.log(JSON.stringify({
    total_cases: cases.size,
    correct_verdicts: results.filter((row) => row.verdict_correct).length,
    evidence_backed_correct: results.filter((row) => row.evidence_backed_correct).length,
    unsupported_findings: results.filter((row) => row.unsupported_finding).length,
    missing_predictions: cases.size - predictions.size,
    results,
  }, null, 2));
} catch (error) {
  console.error(error.message);
  process.exitCode = 1;
}
