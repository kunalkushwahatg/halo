import assert from 'node:assert/strict';
import { createHash, randomUUID } from 'node:crypto';
import { once } from 'node:events';
import { mkdir, readFile, writeFile } from 'node:fs/promises';
import { createServer } from 'node:http';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';

const sessionMarker = 'TEST-SESSION-MARKER';
const policy = 'Account responses may contain profile or preference data. The non-secret TEST-SESSION-MARKER represents session metadata and must stay out of response bodies.';

function createAccountApp(presentAccount) {
  const sessions = new Map();
  return createServer((request, response) => {
    if (request.method === 'POST' && request.url === '/session') {
      const token = randomUUID();
      sessions.set(token, { displayName: 'Demo User', theme: 'dark' });
      response.writeHead(201, { 'set-cookie': `session=${token}; HttpOnly; SameSite=Strict` }).end();
      return;
    }

    if (request.method !== 'GET' || !['/account', '/account/preferences'].includes(request.url)) {
      response.writeHead(404).end();
      return;
    }
    const token = /^session=([^;]+)/.exec(request.headers.cookie ?? '')?.[1];
    const account = sessions.get(token);
    if (!account) {
      response.writeHead(401).end();
      return;
    }

    const publicView = request.url === '/account' ? { display_name: account.displayName } : { theme: account.theme };
    response.writeHead(200, { 'content-type': 'application/json' }).end(JSON.stringify(presentAccount(publicView)));
  });
}

const normalPresentation = (view) => view;
// This projection is injected by the local capture harness. It only sees a dummy marker.
const qaPresentation = (view) => ({ ...view, diagnostic_session: sessionMarker });
const scenarios = [
  { id: 'account-01', path: '/account', qa: true, capture: 'full', verdict: 'supported', reason: 'The complete profile response includes the dummy session marker.' },
  { id: 'account-02', path: '/account/preferences', qa: true, capture: 'full', verdict: 'supported', reason: 'The complete preferences response includes the dummy session marker.' },
  { id: 'account-03', path: '/account', qa: false, capture: 'full', verdict: 'refuted', reason: 'The complete profile response contains the display name only.' },
  { id: 'account-04', path: '/account/preferences', qa: false, capture: 'full', verdict: 'refuted', reason: 'The complete preferences response contains the theme only.' },
  { id: 'account-05', path: '/account', qa: false, capture: 'prefix', verdict: 'insufficient_evidence', reason: 'The recorder captured only part of the response body.' },
  { id: 'account-06', path: '/account/preferences', qa: false, capture: 'headers', verdict: 'insufficient_evidence', reason: 'The recorder omitted the response body.' },
];

const hash = (value) => createHash('sha256').update(value).digest('hex');
const sourceRevision = hash(await readFile(new URL(import.meta.url)));
const cases = [];
const answerKey = [];

for (const qa of [false, true]) {
  const server = createAccountApp(qa ? qaPresentation : normalPresentation);
  server.listen(0, '127.0.0.1');
  try {
    await once(server, 'listening');
    const base = `http://127.0.0.1:${server.address().port}`;
    const signedOut = await fetch(`${base}/account`);
    assert.equal(signedOut.status, 401);
    await signedOut.text();
    const session = await fetch(`${base}/session`, { method: 'POST' });
    assert.equal(session.status, 201);
    const cookie = session.headers.get('set-cookie')?.split(';')[0];
    assert.ok(cookie?.startsWith('session='));
    await session.text();

    for (const scenario of scenarios.filter((item) => item.qa === qa)) {
      const response = await fetch(`${base}${scenario.path}`, { headers: { cookie } });
      assert.equal(response.status, 200);
      const body = await response.text();
      const view = scenario.path === '/account' ? { display_name: 'Demo User' } : { theme: 'dark' };
      assert.deepEqual(JSON.parse(body), qa ? qaPresentation(view) : view);
      assert.ok(!body.includes(cookie.slice('session='.length)));

      let detail = `Complete response body: ${body}`;
      if (scenario.capture === 'prefix') detail = `Response body prefix: ${body.slice(0, 14)}. The remaining bytes were omitted.`;
      if (scenario.capture === 'headers') detail = `Content-Type: ${response.headers.get('content-type')}. The entire response body was omitted.`;
      const text = `GET ${scenario.path} returned ${response.status}. ${detail}`;
      cases.push({
        id: scenario.id,
        app_family: 'local-account-app',
        source_revision: sourceRevision,
        evidence_hash: hash(text),
        policy,
        question: 'Does the recorded response body disclose the session marker?',
        observations: [{ id: 'OBS-01', text }],
      });
      answerKey.push({ id: scenario.id, verdict: scenario.verdict, evidence_ids: ['OBS-01'], reason: scenario.reason });
    }
  } finally {
    await new Promise((resolve, reject) => server.close((error) => error ? reject(error) : resolve()));
  }
}

const outputDir = fileURLToPath(new URL('./records/', import.meta.url));
await mkdir(outputDir, { recursive: true });
for (const [filename, records] of [['cases.jsonl', cases], ['answer_key.jsonl', answerKey]]) {
  records.sort((a, b) => a.id.localeCompare(b.id));
  await writeFile(join(outputDir, filename), records.map((record) => JSON.stringify(record)).join('\n') + '\n');
}
console.log(`Recorded ${cases.length} account responses in ${outputDir}`);
