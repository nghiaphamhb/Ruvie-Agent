import assert from 'node:assert/strict';
import test from 'node:test';
import { loadState, json } from './state-loader.mjs';

test('projects owner deduplicates reads and clears session data on disposal', async () => {
  const mod = await loadState('../src/lib/features/projects/projects-state.svelte.ts');
  assert.ok(mod, 'Projects must have its own state owner');
  const original = globalThis.fetch;
  let release,
    calls = 0,
    expired = 0;
  try {
    globalThis.fetch = () => {
      calls++;
      return new Promise((resolve) => {
        release = resolve;
      });
    };
    const projects = mod.createProjectsState({
      onexpired() {
        expired++;
      },
    });
    const first = projects.reload();
    await projects.reload();
    assert.equal(calls, 1);
    release(
      json({
        items: [
          {
            id: 'p',
            code: 'P',
            name: 'Project',
            archived: false,
            description: '',
            member_count: 1,
            document_count: 0,
          },
        ],
      }),
    );
    await first;
    assert.equal(projects.projects[0].id, 'p');
    const late = projects.reload();
    projects.dispose();
    release(json({}, 401));
    await late;
    assert.equal(expired, 0);
    assert.deepEqual([...projects.projects], []);
    await projects.reload();
    assert.equal(calls, 2);
  } finally {
    globalThis.fetch = original;
  }
});

test('projects owner expires current unauthorized sessions and hides raw failures', async () => {
  const mod = await loadState('../src/lib/features/projects/projects-state.svelte.ts');
  assert.ok(mod, 'Projects must have its own state owner');
  const original = globalThis.fetch;
  let expired = 0;
  try {
    const projects = mod.createProjectsState({
      onexpired() {
        expired++;
      },
    });
    globalThis.fetch = async () => json({ detail: 'PRIVATE' }, 503);
    await projects.reload();
    assert.equal(projects.error.key, 'upload.errors.projects');
    assert.ok(!JSON.stringify(projects.error).includes('PRIVATE'));
    globalThis.fetch = async () => json({}, 401);
    await projects.reload();
    assert.equal(expired, 1);
    projects.dispose();
  } finally {
    globalThis.fetch = original;
  }
});
