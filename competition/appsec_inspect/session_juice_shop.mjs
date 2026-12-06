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
  feedbacks: '/api/Feedbacks',
  feedback_detail: '/api/Feedbacks/1',
  quantities: '/api/Quantitys',
  quantity_detail: '/api/Quantitys/1',
  basket_items: '/api/BasketItems',
  basket_item_detail: '/api/BasketItems/1',
  recycle: '/api/Recicle',
  profile_page: '/profile',
  about: '/about',
  photo_wall: '/photo-wall',
  deluxe: '/deluxe-membership',
  search: '/rest/products/search?q=juice',
  product_detail: '/rest/products/1',
  admin_config: '/rest/admin/application-configuration',
  admin_sales: '/rest/admin/sales',
  complaint: '/rest/complaint',
  video: '/video',
  open_redirect: '/redirect?to=https://example.invalid/external',
  open_redirect2: '/redirect?to=/rest/user/whoami',
  socket_probe: '/socket.io/?EIO=4&transport=polling',
};

for (const [name, path] of Object.entries(routes)) {
  for (const session of ['signed_out', 'signed_in_owner']) {
    const headers = session === 'signed_in_owner' ? { authorization: `Bearer ${authentication.token}` } : {};
    const response = await request(path, { headers });
    let identity = '-';
    let extra = '-';
    if (name === 'identity' && response.ok) {
      const body = await response.json();
      identity = body.user?.email === email ? 'test_account' : body.user?.email ? 'unexpected' : 'anonymous';
      assert.notEqual(identity, 'unexpected');
    } else if (name === 'open_redirect') {
      const location = response.headers.get('location') || '-';
      extra = JSON.stringify({ redirect_target: location.startsWith('https://example.invalid') ? 'external' : location === '-' ? 'none' : 'other' });
      await response.body?.cancel();
    } else {
      await response.body?.cancel();
    }
    const displayPath = name === 'basket' ? '/rest/basket/{own_basket}' : path;
    const type = response.headers.get('content-type')?.split(';')[0] || '-';
    console.log([name, session, displayPath, response.status, type, '-', identity, extra].join('\t'));
  }
}

// Session-cookie flags on the login response (defensive configuration check).
const loginHeaders = await post('/rest/user/login', { email, password });
assert.equal(loginHeaders.status, 200, 'Fixture re-login failed');
const cookies = loginHeaders.headers.getSetCookie?.() ?? [];
await loginHeaders.body?.cancel();
const flags = {
  httponly: cookies.some((c) => /httponly/i.test(c)),
  secure: cookies.some((c) => /secure/i.test(c)),
  samesite: cookies.find((c) => /samesite/i.test(c))?.match(/samesite=([^;]+)/i)?.[1] || 'none',
};
console.log(['login_headers', 'signed_out', '/rest/user/login', loginHeaders.status, loginHeaders.headers.get('content-type')?.split(';')[0] || '-', '-', '-', JSON.stringify({ set_cookie_flags: flags })].join('\t'));
