import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';

const origin = 'http://127.0.0.1:3000';
const request = (path, options = {}) => fetch(origin + path, {
  ...options, redirect: 'manual', signal: AbortSignal.timeout(8_000),
});
const post = (path, data) => request(path, {
  method: 'POST',
  headers: { 'content-type': 'application/json' },
  body: JSON.stringify(data),
});
const email = `halo-fixture-${randomUUID()}@example.invalid`;
const password = randomUUID();
const registration = await post('/api/Users', { email, password, passwordRepeat: password });
assert.equal(registration.status, 201, 'Fixture registration failed');
await registration.body.cancel();
const login = await post('/rest/user/login', { email, password });
assert.equal(login.status, 200, 'Fixture login failed');
const { authentication } = await login.json();
assert.match(String(authentication?.bid), /^\d+$/);
assert.ok(authentication?.token, 'Fixture session is missing');

const routes = {
  storefront: '/',
  catalog: '/rest/products/search',
  identity: '/rest/user/whoami',
  basket: `/rest/basket/${authentication.bid}`,
  addresses: '/api/Addresss',
  payment_methods: '/api/Cards',
  wallet: '/rest/wallet/balance',
  order_history: '/rest/order-history',
  two_factor_status: '/rest/2fa/status',
};

for (const [name, path] of Object.entries(routes)) {
  for (const session of ['signed_out', 'signed_in_owner']) {
    const headers = session === 'signed_in_owner' ? { authorization: `Bearer ${authentication.token}` } : {};
    const response = await request(path, { headers });
    let identity = '-';
    if (name === 'identity' && response.ok) {
      const body = await response.json();
      identity = body.user?.email === email ? 'test_account' : body.user?.email ? 'unexpected' : 'anonymous';
      assert.notEqual(identity, 'unexpected');
    } else {
      await response.body?.cancel();
    }
    const displayPath = name === 'basket' ? '/rest/basket/{own_basket}' : path;
    const type = response.headers.get('content-type')?.split(';')[0] || '-';
    console.log([name, session, displayPath, response.status, type, '-', identity].join('\t'));
  }
}
