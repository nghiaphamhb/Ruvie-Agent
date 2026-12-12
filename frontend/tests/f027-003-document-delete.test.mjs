import assert from 'node:assert/strict';
import test from 'node:test';
import { readFile } from 'node:fs/promises';
import { setImmediate as flush } from 'node:timers/promises';
import { fileURLToPath } from 'node:url';
import { createServer } from 'vite';
import { svelte } from '@sveltejs/vite-plugin-svelte';
import { parse } from 'svelte/compiler';
import { deleteDocument, DocumentsApiError } from '../src/lib/features/documents/documents-api.ts';
import { loadState, json } from './state-loader.mjs';

const { createDocumentsState } = await loadState(
  '../src/lib/features/documents/documents-state.svelte.ts',
);
const company = { type: 'company', project: null };
const project = {
  type: 'project',
  project: { id: 'p-old', code: 'old', name: 'Old project', archived: true },
};
const row = {
  document_id: 'doc-1',
  title: '<script>unsafe</script> & "Guide"',
  original_filename: 'guide.txt',
  mime_type: 'text/plain',
  size_bytes: 10,
  status: 'ready',
  uploaded_at: '2026-12-12T09:00:00Z',
  uploader: null,
  error_code: null,
  library: company,
};
const page = (items = []) => json({ items, next_cursor: null });
const failure = (status, code) => json({ detail: { code } }, status);
const noContent = () => new Response(null, { status: 204 });
const source = (path) => readFile(new URL(`../src/lib/${path}`, import.meta.url), 'utf8');

function owner(t, options = {}) {
  const state = createDocumentsState({ csrfToken: 'csrf-token', onexpired() {}, ...options });
  t.after(() => state.dispose());
  return state;
}

test('delete API sends an encoded ID, DELETE, session cookies, CSRF and abort signal', async (t) => {
  const signal = new AbortController().signal;
  const fetchMock = t.mock.method(globalThis, 'fetch', async () => noContent());
  const id = 'guide /?#%&"<Документ>';
  assert.equal(await deleteDocument(id, 'csrf-token', signal), undefined);
  assert.equal(fetchMock.mock.callCount(), 1);
  const [url, options] = fetchMock.mock.calls[0].arguments;
  assert.equal(url, `/admin/documents/${encodeURIComponent(id)}`);
  assert.deepEqual(options, {
    method: 'DELETE',
    credentials: 'same-origin',
    headers: { 'X-CSRF-Token': 'csrf-token' },
    signal,
  });
});

for (const status of [200, 202, 205, 206]) {
  test(`delete API rejects HTTP ${status} instead of treating it as deleted`, async (t) => {
    t.mock.method(globalThis, 'fetch', async () => new Response(null, { status }));
    await assert.rejects(deleteDocument('doc-1', 'csrf'), {
      name: 'DocumentsApiError',
      kind: 'invalid_response',
    });
  });
}

for (const [status, code, expected] of [
  [404, 'document_not_found', 'document_not_found'],
  [403, 'admin_required', 'admin_required'],
  [403, 'csrf_invalid', 'csrf_invalid'],
  [403, 'origin_not_allowed', 'origin_not_allowed'],
  [401, 'authentication_required', 'authentication_required'],
  [500, 'private SQL details', undefined],
]) {
  test(`delete API preserves only safe HTTP codes: ${status} ${code}`, async (t) => {
    t.mock.method(globalThis, 'fetch', async () => failure(status, code));
    await assert.rejects(deleteDocument('doc-1', 'csrf'), (error) => {
      assert.ok(error instanceof DocumentsApiError);
      assert.equal(error.kind, 'http');
      assert.equal(error.status, status);
      assert.equal(error.code, expected);
      assert.equal(error.message, 'Documents request failed.');
      return true;
    });
  });
}

test('delete API maps network failure to a safe error', async (t) => {
  t.mock.method(globalThis, 'fetch', async () => {
    throw new TypeError('private network details');
  });
  await assert.rejects(deleteDocument('doc-1', 'csrf'), {
    name: 'DocumentsApiError',
    kind: 'network',
    message: 'Documents request failed.',
  });
});

for (const phase of ['fetch', 'error body']) {
  test(`delete API propagates abort during ${phase}`, async (t) => {
    const controller = new AbortController();
    const aborted = new DOMException('Aborted', 'AbortError');
    const abort = () => {
      controller.abort();
      throw aborted;
    };
    t.mock.method(globalThis, 'fetch', async () =>
      phase === 'fetch' ? abort() : { ok: false, status: 403, json: abort },
    );
    await assert.rejects(
      deleteDocument('doc-1', 'csrf', controller.signal),
      (error) => error === aborted,
    );
  });
}

for (const library of [company, project]) {
  for (const gone of [false, true]) {
    test(`state deletes ${library.type}, gone=${gone}: forget, callbacks, reload in order`, async (t) => {
      const document = { ...row, library };
      const other = { ...row, document_id: 'keep' };
      const events = [];
      let state;
      let lists = 0;
      t.mock.method(globalThis, 'fetch', async (url, options) => {
        if (options.method === 'DELETE') {
          events.push('delete');
          assert.equal(url, '/admin/documents/doc-1');
          assert.equal(options.headers['X-CSRF-Token'], 'csrf-token');
          return gone ? failure(404, 'document_not_found') : noContent();
        }
        if (++lists === 1) return page([document, other]);
        events.push('reload');
        assert.deepEqual([...state.items], [other]);
        return page([other]);
      });
      state = owner(t, {
        ondocumentdeleted(id, ref) {
          assert.equal(id, document.document_id);
          assert.deepEqual(ref, library);
          assert.deepEqual([...state.items], [other]);
          events.push('deleted');
        },
        ondocumentschanged(ref) {
          assert.deepEqual(ref, library);
          events.push('changed');
        },
      });
      await state.reload();
      assert.deepEqual(await state.deleteDocument(document), { ok: true, gone });
      await flush();
      assert.deepEqual(events, ['delete', 'deleted', 'changed', 'reload']);
      assert.equal(lists, 2);
      assert.deepEqual([...state.items], [other]);
      assert.equal(state.error, null);
    });
  }
}

for (const [name, response, code] of [
  ['CSRF', () => failure(403, 'csrf_invalid'), 'session_check'],
  ['Origin', () => failure(403, 'origin_not_allowed'), 'session_check'],
  ['unknown 403', () => failure(403, 'private'), 'delete_failed'],
  ['5xx', () => failure(500, 'document_delete_failed'), 'delete_failed'],
  ['404 without document_not_found', () => failure(404), 'delete_failed'],
  ['404 unknown code', () => failure(404, 'private'), 'delete_failed'],
  ['invalid response', () => json({}), 'delete_failed'],
  ['network', () => Promise.reject(new TypeError('offline')), 'delete_failed'],
]) {
  test(`state ${name}: retains list and draft, no callbacks or reload`, async (t) => {
    const events = [];
    const fetchMock = t.mock.method(globalThis, 'fetch', async (_url, options) =>
      options.method === 'DELETE' ? response() : page([row]),
    );
    const state = owner(t, {
      onexpired: () => events.push('expired'),
      onadminrequired: () => events.push('admin'),
      ondocumentdeleted: () => events.push('deleted'),
      ondocumentschanged: () => events.push('changed'),
    });
    await state.reload();
    state.openUpload(company);
    state.selectFiles([new File(['guide'], 'guide.txt', { type: 'text/plain' })]);
    state.setTitle('Retained draft');
    assert.deepEqual(await state.deleteDocument(row), { ok: false, code });
    await flush();
    assert.deepEqual([...state.items], [row]);
    assert.equal(state.draftTitle, 'Retained draft');
    assert.equal(state.draftFile.name, 'guide.txt');
    assert.equal(state.uploadOpen, true);
    assert.equal(state.uploadLocked, false);
    assert.deepEqual(events, []);
    assert.equal(fetchMock.mock.callCount(), 2);
  });
}

test('state admin_required locks deletion and discards draft before notifying; restore unlocks', async (t) => {
  let adminCalls = 0;
  const fetchMock = t.mock.method(globalThis, 'fetch', async () => failure(403, 'admin_required'));
  const state = owner(t, {
    onadminrequired() {
      adminCalls++;
      assert.equal(state.uploadLocked, true);
      assert.equal(state.uploadOpen, false);
      assert.equal(state.draftFile, null);
      assert.equal(state.draftTarget, null);
      assert.equal(state.draftTitle, '');
    },
  });
  state.openUpload(company);
  state.selectFiles([new File(['guide'], 'guide.txt', { type: 'text/plain' })]);
  state.setTitle('Private draft');
  assert.deepEqual(await state.deleteDocument(row), { ok: false, code: 'admin_required' });
  assert.equal(adminCalls, 1);
  assert.deepEqual(await state.deleteDocument(row), { ok: false, code: 'admin_required' });
  state.openUpload(company);
  assert.equal(state.uploadOpen, false);
  assert.equal(fetchMock.mock.callCount(), 1);
  state.restoreUpload();
  await state.deleteDocument(row);
  assert.equal(fetchMock.mock.callCount(), 2);
  assert.equal(adminCalls, 2);
});

test('state 401 disposes before onexpired and blocks later requests', async (t) => {
  let expired = 0;
  const fetchMock = t.mock.method(globalThis, 'fetch', async (_url, options) =>
    options.method === 'DELETE' ? failure(401, 'authentication_required') : page([row]),
  );
  const state = owner(t, {
    onexpired() {
      expired++;
      assert.deepEqual([...state.items], []);
      assert.equal(state.draftTitle, '');
      assert.equal(fetchMock.mock.calls[1].arguments[1].signal.aborted, true);
    },
    ondocumentdeleted: () => assert.fail('Expired session must not announce deletion'),
    ondocumentschanged: () => assert.fail('Expired session must not announce changes'),
  });
  await state.reload();
  state.openUpload(company);
  state.setTitle('Private draft');
  assert.deepEqual(await state.deleteDocument(row), { ok: false, code: 'delete_failed' });
  await state.deleteDocument(row);
  await state.reload();
  assert.equal(expired, 1);
  assert.equal(fetchMock.mock.callCount(), 2);
});

test('forgetDocument removes accepted receipts and stops tracking without affecting other rows', async (t) => {
  t.mock.timers.enable({ apis: ['setTimeout'] });
  const pending = { ...row, status: 'pending' };
  const other = { ...pending, document_id: 'keep' };
  const polled = [];
  t.mock.method(globalThis, 'fetch', async (url, options) => {
    if (options.method === 'POST')
      return json({ request_id: options.body.get('request_id'), document: pending }, 202);
    if (url.endsWith('/status')) {
      const id = url.split('/')[2];
      polled.push(id);
      return json({ document_id: id, status: 'running', error_code: null });
    }
    return page([other]);
  });
  const state = owner(t);
  await state.reload();
  state.openUpload(company);
  state.selectFiles([new File(['guide'], 'guide.txt', { type: 'text/plain' })]);
  await state.submitUpload();
  assert.deepEqual(
    state.items.map((item) => item.document_id),
    ['doc-1', 'keep'],
  );
  state.forgetDocument('doc-1');
  state.forgetDocument('missing');
  await state.reload();
  t.mock.timers.tick(2000);
  await flush();
  assert.deepEqual(polled, ['keep']);
  assert.deepEqual(
    state.items.map((item) => item.document_id),
    ['keep'],
  );
});

test('forgetDocument clears known terminal status and timeout IDs independently', async (t) => {
  t.mock.timers.enable({ apis: ['setTimeout', 'Date'], now: 0 });
  let items = [row];
  const fetchMock = t.mock.method(globalThis, 'fetch', async () => page(items));
  const state = owner(t);
  await state.reload();
  state.forgetDocument(row.document_id);
  items = [
    { ...row, status: 'pending' },
    { ...row, document_id: 'second', status: 'pending' },
  ];
  await state.reload();
  assert.equal(state.items[0].status, 'pending');
  t.mock.timers.tick(300_000);
  await flush();
  assert.equal(state.processingTimedOut, true);
  assert.equal(fetchMock.mock.callCount(), 2);
  state.forgetDocument(row.document_id);
  assert.equal(state.processingTimedOut, true);
  state.forgetDocument('second');
  assert.equal(state.processingTimedOut, false);
  state.refreshStatuses();
  await flush();
  assert.equal(fetchMock.mock.callCount(), 2);
});

test('forgetDocument prevents an earlier list response from restoring a deleted row', async (t) => {
  let release;
  const fetchMock = t.mock.method(globalThis, 'fetch', async () => page([row]));
  const state = owner(t);
  await state.reload();
  fetchMock.mock.mockImplementation(() => new Promise((resolve) => (release = resolve)));
  const oldList = state.reload();
  state.forgetDocument(row.document_id);
  assert.deepEqual([...state.items], []);
  release(page([row]));
  await oldList;
  assert.deepEqual([...state.items], []);
});

test('dispose aborts an in-flight delete and ignores its late failure', async (t) => {
  let signal;
  let release;
  const events = [];
  t.mock.method(globalThis, 'fetch', (_url, options) => {
    signal = options.signal;
    return new Promise((resolve) => (release = resolve));
  });
  const state = owner(t, {
    onexpired: () => events.push('expired'),
    ondocumentdeleted: () => events.push('deleted'),
    ondocumentschanged: () => events.push('changed'),
  });
  const pending = state.deleteDocument(row);
  assert.equal(signal.aborted, false);
  state.dispose();
  assert.equal(signal.aborted, true);
  release(failure(401, 'authentication_required'));
  assert.deepEqual(await pending, { ok: false, code: 'delete_failed' });
  assert.deepEqual(events, []);
});

const decode = (value) =>
  value
    .replaceAll('&quot;', '"')
    .replaceAll('&lt;', '<')
    .replaceAll('&gt;', '>')
    .replaceAll('&amp;', '&');

test('table and view render localized delete controls only when allowed', async (t) => {
  const server = await createServer({
    root: fileURLToPath(new URL('../', import.meta.url)),
    cacheDir: fileURLToPath(new URL('./node_modules/.cache/f027-delete', import.meta.url)),
    configFile: false,
    plugins: [svelte()],
    optimizeDeps: { noDiscovery: true, include: [] },
    server: { middlewareMode: true, hmr: false, ws: false },
    appType: 'custom',
  });
  try {
    const { render } = await server.ssrLoadModule('svelte/server');
    const { default: Table } = await server.ssrLoadModule(
      '/src/lib/features/documents/DocumentsTable.svelte',
    );
    const { default: View } = await server.ssrLoadModule(
      '/src/lib/features/documents/DocumentsView.svelte',
    );
    const { initI18n, setLocale, i18n } = await server.ssrLoadModule('/src/lib/i18n/index.ts');
    await initI18n();
    const base = {
      items: [row, { ...row, document_id: 'pending', status: 'pending' }],
      loaded: true,
      loading: false,
      loadingMore: false,
      error: null,
      filtered: false,
      hasMore: false,
      onretry() {},
      onloadmore() {},
    };
    for (const locale of ['vi-VN', 'en-US', 'ru-RU']) {
      await setLocale(locale);
      let current;
      i18n.subscribe((value) => (current = value))();
      await t.test(locale, async (t) => {
        for (const showLibrary of [false, true]) {
          for (const allow of [false, true]) {
            await t.test(`table library=${showLibrary}, delete=${allow}`, () => {
              const html = render(Table, {
                props: { ...base, showLibrary, ondelete: allow ? () => {} : undefined },
              }).body;
              const buttons = [
                ...html.matchAll(
                  /<button\b(?=[^>]*class="icon-action delete)(?:[^>"']|"[^"]*"|'[^']*')*>/g,
                ),
              ];
              assert.equal(buttons.length, allow ? base.items.length : 0);
              for (const [tag] of buttons) {
                assert.equal(
                  decode(tag.match(/aria-label="([^"]*)"/)[1]),
                  current.t('documents.actions.delete', { title: row.title }),
                );
                assert.equal(
                  decode(tag.match(/\stitle="([^"]*)"/)[1]),
                  current.t('documents.actions.deleteShort'),
                );
              }
              const widths = [...html.matchAll(/<col style="width: (\d+)%"/g)].map((m) =>
                Number(m[1]),
              );
              assert.deepEqual(
                widths,
                allow
                  ? showLibrary
                    ? [31, 17, 15, 12, 12, 13]
                    : [39, 19, 15, 14, 13]
                  : showLibrary
                    ? [34, 18, 16, 12, 12, 8]
                    : [42, 20, 15, 15, 8],
              );
              assert.doesNotMatch(html, /<script\b/);
            });
          }
        }
        for (const canAdmin of [false, true]) {
          for (const uploadLocked of [false, true]) {
            await t.test(`view admin=${canAdmin}, locked=${uploadLocked}`, () => {
              const documents = {
                ...base,
                library: { type: 'all' },
                query: '',
                status: undefined,
                uploadLocked,
                nextCursor: null,
                draftTarget: null,
              };
              const html = render(View, {
                props: { documents, canAdmin, projects: [project.project] },
              }).body;
              assert.equal(
                [...html.matchAll(/<button\b[^>]*class="icon-action delete/g)].length,
                canAdmin && !uploadLocked ? base.items.length : 0,
              );
            });
          }
        }
      });
    }
  } finally {
    await server.close();
  }
});

test('delete dialog uses translations for every visible text node and the required shape', async () => {
  const dialog = await source('features/documents/DocumentDeleteDialog.svelte');
  const ast = parse(dialog, { modern: true });
  function checkText(node) {
    if (!node || typeof node !== 'object') return;
    if (node.type === 'Attribute' || node.type === 'StyleDirective') return;
    if (node.type === 'Text') assert.equal(node.data.trim(), '', 'Visible text must use i18n');
    for (const value of Object.values(node)) {
      if (Array.isArray(value)) value.forEach(checkText);
      else if (value && typeof value === 'object') checkText(value);
    }
  }
  checkText(ast.fragment);
  for (const key of ['title', 'description', 'citationWarning', 'confirm']) {
    assert.ok(dialog.includes(`$i18n.t('documents.delete.${key}'`));
  }
  assert.match(dialog, /documents.delete.description',\s*\{ title: document\?\.title/);
  assert.match(dialog, /documents\.delete\.errors\.\$\{result\.code\}/);
  assert.match(dialog, /role="alert"/);
  assert.match(dialog, /open=\{document !== null\}/);
  assert.match(dialog, /closeDisabled=\{busy\}/);
  assert.equal([...dialog.matchAll(/disabled=\{busy\}/g)].length, 2);
  assert.match(dialog, /\.actions button\s*\{[^}]*border-radius: 8px/s);
  assert.match(dialog, /\.actions \.danger\s*\{[^}]*background: #b91c1c;[^}]*color: #fff/s);
  const surface = await source('shared/SurfaceDialog.svelte');
  assert.match(surface, /dialog\s*\{[^}]*border-radius: 4px/s);
  const table = await source('features/documents/DocumentsTable.svelte');
  assert.match(table, /\.icon-action\s*\{[^}]*border-radius: 8px/s);
});

test('project overview has no delete action and workspace synchronizes both document owners', async () => {
  const projectPage = await source('features/projects/ProjectPage.svelte');
  const tables = [...projectPage.matchAll(/<DocumentsTable\b[\s\S]*?\/>/g)];
  assert.equal(tables.length, 1);
  assert.match(tables[0][0], /\bcompact\b/);
  assert.doesNotMatch(tables[0][0], /ondelete/);
  const workspace = await source('app/WorkspacePage.svelte');
  assert.equal(
    [
      ...workspace.matchAll(
        /ondocumentdeleted: \(documentId, library\) => documentDeleted\(documentId, library\)/g,
      ),
    ].length,
    2,
  );
  const handler = workspace.match(/function documentDeleted\([^]*?\n {2}\}/)[0];
  assert.match(handler, /documents\.forgetDocument\(documentId\)/);
  assert.match(handler, /projectDocuments\?\.forgetDocument\(documentId\)/);
  assert.match(handler, /if \(library.type === 'project'\) void projects.reload\(\)/);
  assert.match(
    workspace,
    /if \(library.type === 'project' && library.project.id === projectPage\?\.projectId\)\s*\{\s*void projectPage.reload\(\)/,
  );
});

test('all delete translation keys exist with matching title placeholders in three locales', async () => {
  const keys = [
    'documents.actions.delete',
    'documents.actions.deleteShort',
    ...[
      'title',
      'description',
      'citationWarning',
      'confirm',
      'deleted',
      'gone',
      'errors.delete_failed',
      'errors.session_check',
    ].map((key) => `documents.delete.${key}`),
  ];
  const titleKeys = new Set([
    'documents.actions.delete',
    'documents.delete.description',
    'documents.delete.deleted',
    'documents.delete.gone',
  ]);
  for (const locale of ['vi-VN', 'en-US', 'ru-RU']) {
    const catalog = JSON.parse(await source(`i18n/locales/${locale}/translation.json`));
    for (const key of keys) {
      assert.equal(typeof catalog[key], 'string', `${locale}: ${key}`);
      assert.ok(catalog[key].trim(), `${locale}: ${key}`);
      assert.deepEqual(
        [...catalog[key].matchAll(/\{\{([^}]+)\}\}/g)].map((m) => m[1]),
        titleKeys.has(key) ? ['title'] : [],
        `${locale}: ${key}`,
      );
    }
  }
});
