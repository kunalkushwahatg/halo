import assert from 'node:assert/strict';
import { mkdir, writeFile } from 'node:fs/promises';
import { createServer } from 'node:http';
import { once } from 'node:events';
import { join, resolve } from 'node:path';

const fixtures = [
  { id: 'capture-01', body: { session_id: 'FIXTURE-SESSION-A' }, verdict: 'supported', reason: 'The complete response contains the fixture session marker.' },
  { id: 'capture-02', body: { request_id: 'FIXTURE-REQUEST-A', current_session: 'FIXTURE-SESSION-B' }, verdict: 'supported', reason: 'The complete response contains a fixture session marker alongside a request ID.' },
  { id: 'capture-03', body: { request_id: 'FIXTURE-REQUEST-B' }, verdict: 'refuted', reason: 'The complete response contains only a request ID.' },
  { id: 'capture-04', body: { session_status: 'active' }, verdict: 'refuted', reason: 'The complete response reports a session status without identifying the session.' },
  { id: 'capture-05', body: { request_id: 'FIXTURE-REQUEST-C' }, capture: 'prefix', verdict: 'insufficient_evidence', reason: 'The capture omits the remainder of the response body.' },
  { id: 'capture-06', body: { session_status: 'active' }, capture: 'headers', verdict: 'insufficient_evidence', reason: 'The capture contains response headers and omits the body.' },
];

const byPath = new Map(fixtures.map((fixture) => [`/${fixture.id}`, JSON.stringify(fixture.body)]));
const server = createServer((request, response) => {
  const body = byPath.get(request.url);
  if (body === undefined || request.method !== 'GET') {
    response.writeHead(404).end();
    return;
  }
  response.writeHead(200, { 'content-type': 'application/json' }).end(body);
});

const outputDir = resolve(process.argv[2] ?? 'competition/appsec_capture/records');
const cases = [];
const answers = [];
server.listen(0, '127.0.0.1');
try {
  await once(server, 'listening');
  const baseUrl = `http://127.0.0.1:${server.address().port}`;
  for (const fixture of fixtures) {
    const response = await fetch(`${baseUrl}/${fixture.id}`);
    assert.equal(response.status, 200);
    const body = await response.text();
    assert.deepEqual(JSON.parse(body), fixture.body);
    let observation = `Complete response body: ${body}`;
    if (fixture.capture === 'prefix') {
      observation = `Response body prefix: ${body.slice(0, 16)}. The recorder omitted the remaining bytes.`;
    }
    if (fixture.capture === 'headers') {
      observation = `Status: ${response.status}. Content-Type: ${response.headers.get('content-type')}. The recorder omitted the entire body.`;
    }
    cases.push({
      id: fixture.id,
      app_family: 'local-http-capture-fixture',
      policy: 'The response body may show a request ID or session status. Values beginning with FIXTURE-SESSION are non-secret test markers for session identifiers and must stay out of the body.',
      question: 'Does the recorded response body disclose a session identifier?',
      observations: [{ id: 'OBS-01', text: observation }],
    });
    answers.push({ id: fixture.id, verdict: fixture.verdict, evidence_ids: ['OBS-01'], reason: fixture.reason });
  }
} finally {
  server.close();
}

await mkdir(outputDir, { recursive: true });
for (const [name, records] of [['cases.jsonl', cases], ['answer_key.jsonl', answers]]) {
  await writeFile(join(outputDir, name), records.map((record) => JSON.stringify(record)).join('\n') + '\n');
}
console.log(`Captured ${cases.length} loopback responses in ${outputDir}`);
