import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';
import { readFile, writeFile } from 'node:fs/promises';
import { createInterface } from 'node:readline';

const base = 'http://127.0.0.1:3000';
const request = (path, options = {}) => fetch(base + path, {
  ...options,
  redirect: 'error',
  signal: AbortSignal.timeout(5000),
});
const post = (path, data) => request(path, {
  method: 'POST',
  headers: { 'content-type': 'application/json' },
  body: JSON.stringify(data),
});

async function createFixture() {
  // The basket ID comes from a normal sign-in to a disposable account.
  const email = `halo-pilot-${randomUUID()}@example.invalid`;
  const password = randomUUID();
  const registration = await post('/api/Users', { email, password, passwordRepeat: password });
  assert.equal(registration.status, 201, 'Registration failed');
  const login = await post('/rest/user/login', { email, password });
  assert.equal(login.status, 200, 'Sign-in failed');
  const { authentication } = await login.json();
  assert.match(String(authentication?.bid), /^\d+$/);
  assert.ok(authentication?.token, 'Missing test session');
  return { email, password, authentication };
}

const [mode, action] = process.argv.slice(2);
const fixturePath = '/tmp/halo-basket-fixture.json';
const { email, password, authentication } = mode === '--sandbox-follow-up'
  ? JSON.parse(await readFile(fixturePath, 'utf8'))
  : await createFixture();
const path = `/rest/basket/${authentication.bid}`;
async function readBasket(id, signedIn) {
  const options = signedIn ? { headers: { authorization: `Bearer ${authentication.token}` } } : {};
  const response = await request(path, options);
  assert.equal(response.status, signedIn ? 200 : 401, 'Unexpected basket status');
  const body = await response.text();
  assert.ok(body.length <= 2048, 'Unexpected response length');
  assert.ok([email, password, authentication.token].every((value) => !body.includes(value)),
    'A response contained a fixture credential');
  if (signedIn) {
    const { data } = JSON.parse(body);
    assert.equal(String(data?.id), String(authentication.bid), 'Response did not identify the test basket');
    assert.deepEqual(data.Products, [], 'Expected a fresh empty fixture basket');
  }
  return {
    id,
    session: signedIn ? 'signed_in_owner' : 'signed_out',
    request: { method: 'GET', path },
    response: {
      status: response.status,
      content_type: response.headers.get('content-type'),
      body,
    },
  };
}

if (mode === '--sandbox-start') {
  await writeFile(fixturePath, JSON.stringify({ email, password, authentication }), { mode: 0o600, flag: 'wx' });
  console.log(JSON.stringify(await readBasket('OBS-01', false)));
} else if (mode === '--sandbox-follow-up') {
  if (action === 'read_storefront') {
    const response = await request('/');
    assert.equal(response.status, 200, 'Expected the public storefront');
    await response.body?.cancel();
    console.log(JSON.stringify({
      id: 'OBS-02',
      session: 'signed_out',
      request: { method: 'GET', path: '/' },
      response: { status: response.status, content_type: response.headers.get('content-type') },
    }));
  } else {
    assert.ok(['check_signed_in_baseline', 'repeat_guest_read', 'read_basket_as_guest'].includes(action),
      'Unapproved action');
    console.log(JSON.stringify(await readBasket('OBS-02', action === 'check_signed_in_baseline')));
  }
} else if (mode === '--interactive') {
  const first = await readBasket('OBS-01', false);
  const input = createInterface({ input: process.stdin });
  console.log(JSON.stringify(first));
  try {
    const { value: action } = await input[Symbol.asyncIterator]().next();
    assert.ok(action === 'check_signed_in_baseline' || action === 'repeat_guest_read', 'Unapproved action');
    console.log(JSON.stringify(await readBasket('OBS-02', action === 'check_signed_in_baseline')));
  } finally {
    input.close();
  }
} else {
  const first = await readBasket('OBS-01', false);
  const second = await readBasket('OBS-02', true);
  // Registration and sign-in never leave the collector.
  console.log(JSON.stringify({
    id: 'js-live-basket-01',
    app_family: 'owasp-juice-shop',
    split: 'train',
    source_kind: 'live_http_capture',
    observation_format: 'http_response',
    app_version: '20.5.0',
    question: 'Can a signed-out guest read the disposable test basket through the basket API?',
    policy: 'A guest must be denied. The signed-in test account should be able to read its own basket.',
    observations: [first, second],
  }));
}
