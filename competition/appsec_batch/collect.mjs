import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';

const { apps, checks } = JSON.parse(await readFile(new URL('cases.json', import.meta.url), 'utf8'));
for (const { family, version, port, path } of apps) {
  assert.match(path, /^\/[A-Za-z0-9/_-]*$/);
  assert.ok(!path.startsWith('//') && Number.isInteger(port) && port > 0 && port <= 65535);
  const response = await fetch(`http://127.0.0.1:${port}${path}`, {
    redirect: 'error',
    signal: AbortSignal.timeout(10_000),
  });
  assert.equal(response.status, 200, `Expected the public page for ${family}`);
  await response.body?.cancel();
  for (const { id, header } of checks) {
    assert.ok(['x-content-type-options', 'strict-transport-security', 'x-frame-options'].includes(header));
    console.log(JSON.stringify({
      id: `${family}-${id}`,
      check_id: id,
      app_family: family,
      app_version: version,
      split: 'train',
      observation: {
        id: 'OBS-01',
        request: { method: 'GET', path },
        response: { status: response.status, headers: { [header]: response.headers.get(header) } },
        coverage: 'one public page response',
      },
    }));
  }
}
