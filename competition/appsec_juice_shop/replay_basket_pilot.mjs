import assert from 'node:assert/strict';
import { readFile, writeFile } from 'node:fs/promises';
import { getAnswer, teacher } from './teacher.mjs';

const [capturePath, outputPath] = process.argv.slice(2);
const apiKey = process.env.MISTRAL_API_KEY?.trim();
assert.ok(capturePath && outputPath && apiKey, 'Provide a capture, output path and MISTRAL_API_KEY.');
const capture = JSON.parse(await readFile(capturePath, 'utf8'));
assert.equal(capture.id, 'js-live-basket-01');
assert.equal(capture.source_kind, 'live_http_capture');
assert.equal(capture.observation_format, 'http_response');
assert.deepEqual(capture.observations.map(({ id }) => id), ['OBS-01', 'OBS-02']);

const messages = [{
  role: 'system',
  content: 'Review the claim using only the recorded observations. The first observation shows the guest outcome. At that point, return JSON with action "check_signed_in_baseline" and reason (one sentence explaining the value of the comparison). When the approved signed-in baseline is supplied, return JSON with verdict (supported, refuted, or insufficient_evidence), evidence_ids, reason (up to two sentences), and limitation (one sentence). Apply the verdict to the claim in the task. Use supported when that claim is true, refuted when it is false, and insufficient_evidence when the observations leave it unresolved. Limit the verdict to the tested basket and workflow.',
}, {
  role: 'user',
  content: JSON.stringify({
    claim: 'A signed-out guest can read the disposable test basket through the basket API.',
    policy: capture.policy,
    observation: capture.observations[0],
  }),
}];

const { action, reason: checkReason } = await getAnswer(apiKey, messages);
assert.ok(action === 'check_signed_in_baseline' && typeof checkReason === 'string' && checkReason.trim(),
  'Teacher did not request the approved comparison.');
messages.push({ role: 'assistant', content: JSON.stringify({ action, reason: checkReason }) });
messages.push({ role: 'user', content: JSON.stringify({ observation: capture.observations[1] }) });

const { verdict, evidence_ids, reason, limitation } = await getAnswer(apiKey, messages);
assert.equal(verdict, 'refuted');
assert.deepEqual([...evidence_ids].sort(), ['OBS-01', 'OBS-02']);
assert.ok(typeof reason === 'string' && reason.trim() && typeof limitation === 'string' && limitation.trim(),
  'Teacher did not provide a rationale and limitation.');
messages.push({ role: 'assistant', content: JSON.stringify({ verdict, evidence_ids, reason, limitation }) });

await writeFile(outputPath, JSON.stringify({
  id: capture.id,
  app_family: capture.app_family,
  split: capture.split,
  app_version: capture.app_version,
  source_kind: capture.source_kind,
  observation_format: capture.observation_format,
  session_mode: 'teacher_replay_of_captured_observations',
  teacher,
  messages,
}) + '\n', { flag: 'wx' });
