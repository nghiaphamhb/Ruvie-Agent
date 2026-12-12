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
  const payload = {
    items: [
      {
        id: 'p1',
        code: 'alpha',
        name: 'Alpha',
        archived: false,
        description: 'Alpha docs',
        member_count: 2,
        document_count: 0,
      },
    ],
  };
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
  const valid = {
    id: 'p1',
    code: 'alpha',
    name: 'Alpha',
    archived: false,
    description: '',
    member_count: 1,
    document_count: 3,
  };
  for (const items of [
    [{ id: 'p1', code: 'alpha', name: 'Alpha' }],
    [{ ...valid, code: '' }],
    [{ ...valid, archived: 'no' }],
    [{ id: 'p1', code: 'alpha', name: 'Alpha', archived: false }],
    [{ ...valid, description: undefined }],
    [{ ...valid, description: null }],
    [{ ...valid, member_count: -1 }],
    [{ ...valid, member_count: undefined }],
    [{ ...valid, document_count: 1.5 }],
    [{ ...valid, document_count: '3' }],
    null,
  ]) {
    await withFetch(
      async () => Response.json({ items }),
      async () => assert.rejects(listProjects(), { name: 'ProjectsApiError', status: undefined }),
    );
  }
});
