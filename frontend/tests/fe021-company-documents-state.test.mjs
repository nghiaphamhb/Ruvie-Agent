import assert from 'node:assert/strict';
import test from 'node:test';
import { setImmediate as flush } from 'node:timers/promises';
import { loadState, json } from './state-loader.mjs';

const mod = await loadState('../src/lib/features/documents/documents-state.svelte.ts');
const row = {
  document_id: 'doc-1',
  title: 'Guide',
  original_filename: 'guide.txt',
  mime_type: 'text/plain',
  size_bytes: 10,
  status: 'ready',
  uploaded_at: '2026-12-06T09:00:00Z',
  uploader: null,
  error_code: null,
  library: { type: 'company', project: null },
};

test('loadMore sends current filters and cursor and merges duplicate IDs', async (t) => {
  const fetchMock = t.mock.method(globalThis, 'fetch', async () =>
    json({ items: [row], next_cursor: 'page-2' }),
  );
  const state = mod.createDocumentsState({ onexpired() {} });
  t.after(() => state.dispose());
  state.setQuery('Guide');
  await state.setStatus('ready');
  const updated = { ...row, title: 'Updated Guide' };
  const second = { ...row, document_id: 'doc-2' };
  fetchMock.mock.mockImplementation(async () =>
    json({ items: [updated, second], next_cursor: null }),
  );
  await state.loadMore();
  const params = new URL(fetchMock.mock.calls[1].arguments[0], 'http://localhost').searchParams;
  assert.equal(params.get('query'), 'Guide');
  assert.equal(params.get('status'), 'ready');
  assert.equal(params.get('cursor'), 'page-2');
  assert.deepEqual([...state.items], [updated, second]);
  assert.equal(state.nextCursor, null);
  assert.equal(state.loadingMore, false);
  await state.loadMore();
  assert.equal(fetchMock.mock.callCount(), 2);
});

test('loadMore blocks duplicate requests and retains data on failure', async (t) => {
  let release;
  const fetchMock = t.mock.method(globalThis, 'fetch', async () =>
    json({ items: [row], next_cursor: 'page-2' }),
  );
  const state = mod.createDocumentsState({ onexpired() {} });
  t.after(() => state.dispose());
  await state.loadMore();
  assert.equal(fetchMock.mock.callCount(), 0);
  await state.reload();
  fetchMock.mock.mockImplementation(
    () =>
      new Promise((resolve) => {
        release = resolve;
      }),
  );
  const pending = state.loadMore();
  await state.loadMore();
  assert.equal(fetchMock.mock.callCount(), 2);
  assert.equal(state.loadingMore, true);
  release(json({}, 503));
  await pending;
  assert.deepEqual([...state.items], [row]);
  assert.equal(state.nextCursor, 'page-2');
  assert.equal(state.error, 'load_failed');
  assert.equal(state.loadingMore, false);
  fetchMock.mock.mockImplementation(async () => json({ items: [], next_cursor: null }));
  await state.loadMore();
  assert.equal(state.error, null);
  assert.equal(state.nextCursor, null);
});

test('filter changes discard a late loadMore response', async (t) => {
  t.mock.timers.enable({ apis: ['setTimeout'] });
  let release;
  let signal;
  const fetchMock = t.mock.method(globalThis, 'fetch', async () =>
    json({ items: [row], next_cursor: 'page-2' }),
  );
  const state = mod.createDocumentsState({ onexpired() {} });
  t.after(() => state.dispose());
  await state.reload();
  fetchMock.mock.mockImplementation((_url, options) => {
    signal = options.signal;
    return new Promise((resolve) => {
      release = resolve;
    });
  });
  const pending = state.loadMore();
  state.setQuery('VPN');
  assert.equal(signal.aborted, true);
  release(json({ items: [row], next_cursor: 'page-3' }));
  await pending;
  assert.deepEqual([...state.items], []);
  assert.equal(state.nextCursor, null);
  assert.equal(state.loadingMore, false);
  assert.equal(state.loading, true);
});

test('search waits 300 ms after the last edit and resets previous results', async (t) => {
  t.mock.timers.enable({ apis: ['setTimeout'] });
  const fetchMock = t.mock.method(globalThis, 'fetch', async () =>
    json({ items: [row], next_cursor: 'next' }),
  );
  const state = mod.createDocumentsState({ onexpired() {} });
  t.after(() => state.dispose());
  await state.reload();
  state.setQuery('V');
  assert.deepEqual([...state.items], []);
  assert.equal(state.nextCursor, null);
  assert.equal(state.loaded, false);
  assert.equal(state.loading, true);
  t.mock.timers.tick(200);
  state.setQuery('VPN');
  t.mock.timers.tick(299);
  assert.equal(fetchMock.mock.callCount(), 1);
  t.mock.timers.tick(1);
  await flush();
  assert.equal(fetchMock.mock.callCount(), 2);
  const params = new URL(fetchMock.mock.calls[1].arguments[0], 'http://localhost').searchParams;
  assert.equal(params.get('query'), 'VPN');
  assert.equal(params.has('cursor'), false);
  assert.equal(state.loading, false);
  assert.equal(state.loaded, true);
});

test('status changes load immediately with the current search and cancel debounce', async (t) => {
  t.mock.timers.enable({ apis: ['setTimeout'] });
  const fetchMock = t.mock.method(globalThis, 'fetch', async () =>
    json({ items: [], next_cursor: null }),
  );
  const state = mod.createDocumentsState({ onexpired() {} });
  t.after(() => state.dispose());
  state.setQuery('VPN');
  await state.setStatus('ready');
  assert.equal(fetchMock.mock.callCount(), 1);
  let params = new URL(fetchMock.mock.calls[0].arguments[0], 'http://localhost').searchParams;
  assert.equal(params.get('query'), 'VPN');
  assert.equal(params.get('status'), 'ready');
  t.mock.timers.tick(300);
  assert.equal(fetchMock.mock.callCount(), 1);
  await state.setStatus('ready');
  assert.equal(fetchMock.mock.callCount(), 1);
  await state.setStatus(undefined);
  params = new URL(fetchMock.mock.calls[1].arguments[0], 'http://localhost').searchParams;
  assert.equal(params.has('status'), false);
  assert.equal(params.get('query'), 'VPN');
});

test('editing search immediately invalidates an older request', async (t) => {
  t.mock.timers.enable({ apis: ['setTimeout'] });
  let release;
  let expired = 0;
  let signal;
  t.mock.method(globalThis, 'fetch', (_url, options) => {
    signal = options.signal;
    return new Promise((resolve) => {
      release = resolve;
    });
  });
  const state = mod.createDocumentsState({
    onexpired() {
      expired++;
    },
  });
  t.after(() => state.dispose());
  const old = state.reload();
  state.setQuery('VPN');
  assert.equal(signal.aborted, true);
  release(json({}, 401));
  await old;
  assert.equal(expired, 0);
  assert.equal(state.loading, true);
  assert.equal(state.loaded, false);
  assert.equal(state.error, null);
});

test('dispose cancels pending search and clears filters', async (t) => {
  t.mock.timers.enable({ apis: ['setTimeout'] });
  const fetchMock = t.mock.method(globalThis, 'fetch', async () =>
    json({ items: [], next_cursor: null }),
  );
  const state = mod.createDocumentsState({ onexpired() {} });
  await state.setStatus('failed');
  state.setQuery('VPN');
  state.dispose();
  t.mock.timers.tick(300);
  state.setQuery('Revit');
  await state.setStatus('ready');
  assert.equal(fetchMock.mock.callCount(), 1);
  assert.equal(state.query, '');
  assert.equal(state.status, undefined);
  assert.equal(state.loading, false);
});

test('documents list distinguishes initial loading, success and an empty collection', async (t) => {
  let release;
  t.mock.method(
    globalThis,
    'fetch',
    () =>
      new Promise((resolve) => {
        release = resolve;
      }),
  );
  const state = mod.createDocumentsState({ onexpired() {} });
  assert.equal(state.loaded, false);
  const first = state.reload();
  assert.equal(state.loading, true);
  release(json({ items: [row], next_cursor: 'next' }));
  await first;
  assert.equal(state.loading, false);
  assert.equal(state.loaded, true);
  assert.deepEqual([...state.items], [row]);
  assert.equal(state.nextCursor, 'next');
  const empty = state.reload();
  release(json({ items: [], next_cursor: null }));
  await empty;
  assert.equal(state.loaded, true);
  assert.deepEqual([...state.items], []);
  assert.equal(state.nextCursor, null);
  state.dispose();
});

test('documents refresh retains previous data on failure and recovers', async (t) => {
  const fetchMock = t.mock.method(globalThis, 'fetch', async () =>
    json({ items: [row], next_cursor: 'next' }),
  );
  const state = mod.createDocumentsState({ onexpired() {} });
  await state.reload();
  fetchMock.mock.mockImplementation(async () => json({ detail: 'PRIVATE' }, 503));
  await state.reload();
  assert.deepEqual([...state.items], [row]);
  assert.equal(state.nextCursor, 'next');
  assert.equal(state.loaded, true);
  assert.equal(state.loading, false);
  assert.equal(state.error, 'load_failed');
  fetchMock.mock.mockImplementation(async () => json({ items: [], next_cursor: null }));
  await state.reload();
  assert.equal(state.error, null);
  state.dispose();
});

test('initial list failure remains distinct from an empty collection', async (t) => {
  t.mock.method(globalThis, 'fetch', async () => {
    throw new Error('PRIVATE');
  });
  const state = mod.createDocumentsState({ onexpired() {} });
  await state.reload();
  assert.equal(state.loaded, false);
  assert.equal(state.loading, false);
  assert.equal(state.error, 'load_failed');
  state.dispose();
});

test('superseded requests cannot replace data, clear loading or expire the session', async (t) => {
  for (const status of [200, 401]) {
    const pending = [];
    let expired = 0;
    t.mock.method(
      globalThis,
      'fetch',
      (_url, options) =>
        new Promise((resolve) => {
          pending.push({ resolve, signal: options.signal });
        }),
    );
    const state = mod.createDocumentsState({
      onexpired() {
        expired++;
      },
    });
    const old = state.reload();
    const current = state.reload();
    assert.equal(pending[0].signal.aborted, true);
    pending[0].resolve(json({ items: [row], next_cursor: null }, status));
    await old;
    assert.equal(state.loading, true);
    assert.equal(expired, 0);
    pending[1].resolve(json({ items: [], next_cursor: null }));
    await current;
    assert.deepEqual([...state.items], []);
    state.dispose();
  }
});

test('current 401 clears state, expires once and blocks further loads', async (t) => {
  let expired = 0;
  const fetchMock = t.mock.method(globalThis, 'fetch', async () =>
    json({ items: [row], next_cursor: null }),
  );
  const state = mod.createDocumentsState({
    onexpired() {
      expired++;
    },
  });
  await state.reload();
  fetchMock.mock.mockImplementation(async () => json({}, 401));
  await state.reload();
  await state.reload();
  assert.equal(expired, 1);
  assert.equal(fetchMock.mock.callCount(), 2);
  assert.deepEqual([...state.items], []);
  assert.equal(state.loaded, false);
  assert.equal(state.loading, false);
  assert.equal(state.error, null);
});

test('dispose aborts requests and ignores late success and unauthorized responses', async (t) => {
  for (const status of [200, 401]) {
    let release,
      signal,
      expired = 0;
    const fetchMock = t.mock.method(globalThis, 'fetch', (_url, options) => {
      signal = options.signal;
      return new Promise((resolve) => {
        release = resolve;
      });
    });
    const state = mod.createDocumentsState({
      onexpired() {
        expired++;
      },
    });
    const loading = state.reload();
    state.dispose();
    assert.equal(signal.aborted, true);
    release(json({ items: [row], next_cursor: 'next' }, status));
    await loading;
    await state.reload();
    assert.equal(fetchMock.mock.callCount(), 1);
    assert.equal(expired, 0);
    assert.deepEqual([...state.items], []);
    assert.equal(state.nextCursor, null);
    assert.equal(state.loaded, false);
    assert.equal(state.loading, false);
    assert.equal(state.error, null);
  }
});

test('the owner lists all libraries first, then the chosen library, and maps project_not_found', async (t) => {
  const fetchMock = t.mock.method(globalThis, 'fetch', async () =>
    json({ items: [row], next_cursor: null }),
  );
  const state = mod.createDocumentsState({ onexpired() {} });
  t.after(() => state.dispose());
  await state.reload();
  const firstUrl = new URL(fetchMock.mock.calls[0].arguments[0], 'http://localhost');
  assert.equal(firstUrl.searchParams.get('library'), 'all');
  assert.equal(firstUrl.searchParams.has('project_id'), false);

  fetchMock.mock.mockImplementation(async () =>
    json({ detail: { code: 'project_not_found' } }, 404),
  );
  await state.setLibrary({ type: 'project', projectId: 'project-1' });
  const projectUrl = new URL(fetchMock.mock.calls[1].arguments[0], 'http://localhost');
  assert.equal(projectUrl.searchParams.get('library'), 'project');
  assert.equal(projectUrl.searchParams.get('project_id'), 'project-1');
  assert.deepEqual([...state.items], []);
  assert.equal(state.error, 'project_unavailable');

  // Choosing the same library again sends nothing; another library loads again.
  await state.setLibrary({ type: 'project', projectId: 'project-1' });
  assert.equal(fetchMock.mock.callCount(), 2);
  fetchMock.mock.mockImplementation(async () => json({ items: [row], next_cursor: null }));
  await state.setLibrary({ type: 'company' });
  assert.equal(fetchMock.mock.callCount(), 3);
  assert.equal(state.error, null);
  assert.deepEqual([...state.items], [row]);
});

test('an owner created for one library lists that library first', async (t) => {
  const fetchMock = t.mock.method(globalThis, 'fetch', async () =>
    json({ items: [], next_cursor: null }),
  );
  const state = mod.createDocumentsState({
    onexpired() {},
    library: { type: 'project', projectId: 'project-1' },
  });
  t.after(() => state.dispose());
  await state.reload();
  const url = new URL(fetchMock.mock.calls[0].arguments[0], 'http://localhost');
  assert.equal(url.searchParams.get('library'), 'project');
  assert.equal(url.searchParams.get('project_id'), 'project-1');
});
