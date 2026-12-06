import assert from 'node:assert/strict';
import { execFile } from 'node:child_process';
import { mkdir, readFile, writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { promisify } from 'node:util';
import { getAnswer, teacher } from '../appsec_juice_shop/teacher.mjs';

const [outputDir, capturePath] = process.argv.slice(2);
const apiKey = process.env.MISTRAL_API_KEY?.trim();
assert.ok(outputDir && apiKey, 'Provide an unused output directory and MISTRAL_API_KEY.');
const { apps, checks } = JSON.parse(await readFile(new URL('cases.json', import.meta.url), 'utf8'));
const key = JSON.parse(await readFile(new URL('answer_key.json', import.meta.url), 'utf8'));
const { MISTRAL_API_KEY: _, WSLENV: _wslEnv, ...childEnv } = process.env;
const capture = capturePath ? await readFile(capturePath, 'utf8') :
  (await promisify(execFile)('wsl.exe', ['-d', 'Ubuntu', '--exec', 'bash', 'competition/appsec_batch/launch_pilot.sh'], {
    env: childEnv,
    timeout: 360_000,
  })).stdout;
const cases = capture.trim().split(/\r?\n/).map((line) => {
  const { claim, ...observation } = JSON.parse(line);
  return observation;
});
assert.equal(cases.length, apps.length * checks.length);
assert.equal(new Set(cases.map(({ id }) => id)).size, cases.length);

for (const { id, app_family, app_version, split, check_id, observation } of cases) {
  const app = apps.find(({ family }) => family === app_family);
  const check = checks.find(({ id }) => id === check_id);
  assert.ok(app && check && Object.hasOwn(key, id) && split === 'train' && id === `${app_family}-${check_id}`);
  assert.equal(app_version, app.version);
  assert.deepEqual(observation.request, { method: 'GET', path: app.path });
  assert.equal(observation.response.status, 200);
  assert.deepEqual(Object.keys(observation.response.headers), [check.header]);
  const value = observation.response.headers[check.header];
  assert.ok(value === null || typeof value === 'string');
  assert.equal(value, key[id].header_value, `Unexpected fixture for ${id}`);
}
await mkdir(outputDir);
await writeFile(join(outputDir, 'capture.jsonl'), cases.map((row) => JSON.stringify(row)).join('\n') + '\n');

const results = [];
for (const { id, app_family, app_version, check_id, split, observation } of cases) {
  const claim = checks.find((check) => check.id === check_id).claim;
  const messages = [{
    role: 'system',
    content: 'Determine whether the claim is supported, refuted, or unresolved by the supplied HTTP observation. A null header value means the named header was absent in this recorded response. Assess only the scope of the observation. Return a JSON object with verdict (supported, refuted, or insufficient_evidence), evidence_ids, and a short reason.',
  }, { role: 'user', content: JSON.stringify({ claim, observation }) }];
  const row = { id, app_family, app_version, split, teacher, messages };
  try {
    const answer = await getAnswer(apiKey, messages);
    messages.push({ role: 'assistant', content: JSON.stringify(answer) });
    const accepted = answer?.verdict === key[id].verdict && Array.isArray(answer.evidence_ids) &&
      answer.evidence_ids.length === 1 && answer.evidence_ids[0] === 'OBS-01' &&
      typeof answer.reason === 'string' && answer.reason.trim().length > 0;
    results.push({ ...row, accepted });
  } catch {
    results.push({ ...row, accepted: false, error: 'Teacher response unavailable or invalid JSON.' });
  }
}

const accepted = results.filter((row) => row.accepted).map(({ accepted, ...row }) => row);
await Promise.all([
  writeFile(join(outputDir, 'results.jsonl'), results.map((row) => JSON.stringify(row)).join('\n') + '\n'),
  writeFile(join(outputDir, 'sft.jsonl'), accepted.map((row) => JSON.stringify(row) + '\n').join('')),
]);
for (const { family } of apps) {
  const total = results.filter((row) => row.app_family === family).length;
  console.log(`${family}: ${accepted.filter((row) => row.app_family === family).length}/${total} accepted`);
}
if (accepted.length !== results.length) process.exitCode = 1;
