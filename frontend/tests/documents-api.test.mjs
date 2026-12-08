import assert from 'node:assert/strict';
import test from 'node:test';

async function withFetch(fake, run) {
  const original = globalThis.fetch;
  globalThis.fetch = fake;
  try {
    return await run();
  } finally {
    globalThis.fetch = original;
  }
}

test('lists projects using the session cookie', async () => {
  const { listProjects } = await import('../src/lib/features/projects/projects-api.ts');
  const payload = { items: [{ id: 'p1', code: 'alpha', name: 'Alpha' }] };
  await withFetch(
    async (url, options) => {
      assert.equal(url, '/projects');
      assert.equal(options.credentials, 'same-origin');
      return Response.json(payload);
    },
    async () => assert.deepEqual(await listProjects(), payload.items),
  );
});
