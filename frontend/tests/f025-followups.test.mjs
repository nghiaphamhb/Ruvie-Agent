// F025 follow-ups: documents-changed callback for the project overview, upload panel radius.
import assert from 'node:assert/strict';
import test from 'node:test';
import { readFile } from 'node:fs/promises';
import { setImmediate as flush } from 'node:timers/promises';
import { loadState, json } from './state-loader.mjs';

const { createDocumentsState } = await loadState(
  '../src/lib/features/documents/documents-state.svelte.ts',
);
const COMPANY = { type: 'company', project: null };
const PROJECT = {
  type: 'project',
  project: { id: 'p-one', code: 'one', name: 'Project One', archived: false },
};
const row = (id, status, library = PROJECT) => ({
  document_id: id,
  title: `Guide ${id}`,
  original_filename: 'guide.txt',
  mime_type: 'text/plain',
  size_bytes: 5,
  status,
  uploaded_at: '2026-12-11T09:00:00Z',
  uploader: null,
  error_code: null,
  library,
});

function owner(t, library = { type: 'all' }) {
  t.mock.timers.enable({ apis: ['setTimeout', 'Date'], now: 1000 });
  const changes = [];
  const state = createDocumentsState({
    csrfToken: 'csrf',
    onexpired() {},
    library,
    ondocumentschanged: (ref) => changes.push(ref),
  });
  t.after(() => state.dispose());
  return { state, changes };
}

function draft(state, target) {
  state.openUpload(target);
  state.selectFiles([new File(['guide'], 'guide.txt', { type: 'text/plain' })]);
  state.setTitle('Guide');
}

const receipt = (options, status = 'pending') => {
  const { library: _library, ...document } = row('one', status);
  return json({ request_id: options.body.get('request_id'), document }, 202);
};

test('an accepted upload reports its library once, and once more when it finishes', async (t) => {
  const { state, changes } = owner(t);
  let polls = 0;
  t.mock.method(globalThis, 'fetch', async (_url, options) => {
    if (options.method === 'POST') return receipt(options);
    polls++;
    return json({ document_id: 'one', status: 'ready', error_code: null });
  });
  draft(state, PROJECT);
  await state.submitUpload();
  assert.deepEqual(changes, [PROJECT]);
  t.mock.timers.tick(2000);
  await flush();
  assert.equal(polls, 1);
  assert.deepEqual(changes, [PROJECT, PROJECT]);
  t.mock.timers.tick(10_000);
  await flush();
  assert.equal(changes.length, 2, 'a finished document is reported only once');
});

test('a receipt that is already final reports the library only once', async (t) => {
  const { state, changes } = owner(t);
  t.mock.method(globalThis, 'fetch', async (_url, options) => receipt(options, 'ready'));
  draft(state, COMPANY);
  await state.submitUpload();
  t.mock.timers.tick(10_000);
  await flush();
  assert.deepEqual(changes, [COMPANY]);
});

test('a rejected or unknown upload reports nothing', async (t) => {
  const { state, changes } = owner(t);
  t.mock.method(globalThis, 'fetch', async () => json({ detail: { code: 'title_required' } }, 422));
  draft(state, PROJECT);
  await state.submitUpload();
  assert.equal(state.titleError, 'title_required');
  t.mock.method(globalThis, 'fetch', async () => {
    throw new TypeError('offline');
  });
  await state.submitUpload();
  assert.equal(state.uploadPhase, 'unknown');
  assert.deepEqual(changes, []);
});

test('listed rows report only when a followed pending row finishes', async (t) => {
  const { state, changes } = owner(t, { type: 'project', projectId: 'p-one' });
  t.mock.method(globalThis, 'fetch', async (url) => {
    if (url.startsWith('/documents?'))
      return json({ items: [row('done', 'ready'), row('busy', 'running')], next_cursor: null });
    return json({ document_id: 'busy', status: 'failed', error_code: 'extract_failed' });
  });
  await state.reload();
  assert.equal(state.items.length, 2);
  assert.deepEqual(changes, [], 'rows already final when listed are not changes');
  t.mock.timers.tick(2000);
  await flush();
  assert.deepEqual(changes, [PROJECT]);
});

test('upload panel follows the corner radius rule: inputs 4px, buttons 8px', async () => {
  const source = await readFile(
    new URL('../src/lib/features/documents/DocumentUploadPanel.svelte', import.meta.url),
    'utf8',
  );
  const style = source.slice(source.indexOf('<style>'));
  const block = (selector) => {
    // Only a rule whose whole selector is `selector` (not part of a selector list).
    const match = style.match(
      new RegExp(`[}>]\\s*(?:/\\*[^*]*\\*/\\s*)?${selector}\\s*\\{([^}]*)\\}`),
    );
    assert.ok(match, `missing rule ${selector}`);
    return match[1];
  };
  assert.match(block("input\\[type='text'\\]"), /border-radius:\s*4px/);
  assert.match(block('select'), /border-radius:\s*4px/);
  assert.match(block('button'), /border-radius:\s*8px/);
  const radii = [...style.matchAll(/border-radius:\s*([^;]+);/g)].map((m) => m[1].trim());
  assert.deepEqual(
    radii.filter((value) => !['4px', '8px'].includes(value)),
    [],
    'no other radius (no 6px, no pill)',
  );
});
