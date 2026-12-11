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
  const payload = { items: [{ id: 'p1', code: 'alpha', name: 'Alpha', archived: false }] };
  await withFetch(
    async (url, options) => {
      assert.equal(url, '/projects');
      assert.equal(options.credentials, 'same-origin');
      assert.equal(options.cache, 'no-store');
      return Response.json(payload);
    },
    async () => assert.deepEqual(await listProjects(), payload.items),
  );
});

test('rejects a project list with a malformed project', async () => {
  const { listProjects } = await import('../src/lib/features/projects/projects-api.ts');
  for (const items of [
    [{ id: 'p1', code: 'alpha', name: 'Alpha' }],
    [{ id: 'p1', code: '', name: 'Alpha', archived: false }],
    [{ id: 'p1', code: 'alpha', name: 'Alpha', archived: 'no' }],
    null,
  ]) {
    await withFetch(
      async () => Response.json({ items }),
      async () => assert.rejects(listProjects(), { name: 'ProjectsApiError', status: undefined }),
    );
  }
});
