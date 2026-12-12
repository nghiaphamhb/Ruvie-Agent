import assert from 'node:assert/strict';
import test from 'node:test';
import { readFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import { createServer } from 'vite';
import { svelte } from '@sveltejs/vite-plugin-svelte';
import { loadState, json } from './state-loader.mjs';

const { createDocumentsState } = await loadState(
  '../src/lib/features/documents/documents-state.svelte.ts',
);
const COMPANY = { type: 'company', project: null };
const PROJECT = {
  type: 'project',
  project: { id: 'p-one', code: 'one', name: 'Project One', archived: false },
};
const ARCHIVED = { id: 'p-old', code: 'old', name: 'Old Project', archived: true };
const document = {
  document_id: 'accepted',
  title: 'Guide',
  original_filename: 'guide.txt',
  mime_type: 'text/plain',
  size_bytes: 5,
  status: 'ready',
  uploaded_at: '2026-12-11T09:00:00Z',
  uploader: null,
  error_code: null,
};

function owner(t, options = {}) {
  t.mock.timers.enable({ apis: ['setTimeout', 'Date'], now: 1000 });
  const state = createDocumentsState({ csrfToken: 'csrf', onexpired() {}, ...options });
  t.after(() => state.dispose());
  state.selectFiles([new File(['guide'], 'guide.txt', { type: 'text/plain' })]);
  state.setTitle('  Guide  ');
  return state;
}

const receipt = (options) => json({ request_id: options.body.get('request_id'), document }, 202);

test('all libraries with no target cannot submit an upload', async (t) => {
  const state = owner(t);
  t.mock.method(globalThis, 'fetch', () => assert.fail('No target must send no request'));
  state.openUpload(null);
  assert.equal(state.draftTarget, null);
  assert.equal(state.uploadOpen, true);
  await state.submitUpload();
  assert.equal(state.uploadPhase, 'idle');
});

for (const [target, url] of [
  [COMPANY, '/admin/documents/company'],
  [PROJECT, '/admin/documents/projects/p-one'],
]) {
  test(`openUpload selects ${target.type} and submits to its endpoint`, async (t) => {
    const state = owner(t);
    t.mock.method(globalThis, 'fetch', async (actual, options) => {
      assert.equal(actual, url);
      assert.equal(options.method, 'POST');
      return receipt(options);
    });
    state.openUpload(target);
    assert.deepEqual(state.draftTarget, target);
    state.closeUpload();
    state.openUpload(null);
    assert.deepEqual(state.draftTarget, target);
    await state.submitUpload();
    assert.deepEqual(state.receiptNotice.library, target);
    assert.equal(state.draftTarget, null);
  });
}

test('changing targets renews request IDs while equivalent targets preserve them', async (t) => {
  const state = owner(t);
  const ids = [];
  t.mock.method(globalThis, 'fetch', async (_url, options) => {
    ids.push(options.body.get('request_id'));
    return json({}, 400);
  });
  state.openUpload(COMPANY);
  await state.submitUpload();
  assert.equal(state.formError, 'upload_failed');
  state.setUploadTarget(PROJECT);
  assert.equal(state.formError, null);
  await state.submitUpload();
  state.setUploadTarget({ type: 'project', project: { ...PROJECT.project } });
  await state.submitUpload();
  assert.notEqual(ids[0], ids[1]);
  assert.equal(ids[1], ids[2]);
  state.openUpload(COMPANY);
  await state.submitUpload();
  assert.notEqual(ids[2], ids[3]);
});

test('changing a target clears an unknown outcome and clearing it prevents submission', async (t) => {
  const state = owner(t);
  t.mock.method(globalThis, 'fetch', async () => {
    throw new TypeError('offline');
  });
  state.openUpload(COMPANY);
  await state.submitUpload();
  assert.equal(state.uploadPhase, 'unknown');
  state.setUploadTarget(PROJECT);
  assert.equal(state.uploadPhase, 'idle');
  state.setUploadTarget(null);
  t.mock.method(globalThis, 'fetch', () => assert.fail('Cleared target must send no request'));
  await state.submitUpload();
  assert.equal(state.draftTarget, null);
});

test('target changes are ignored while an upload is sending', async (t) => {
  const state = owner(t);
  let release;
  t.mock.method(
    globalThis,
    'fetch',
    (_url, options) =>
      new Promise((resolve) => {
        release = () => resolve(receipt(options));
      }),
  );
  state.openUpload(PROJECT);
  const pending = state.submitUpload();
  try {
    assert.equal(state.uploadPhase, 'sending');
    state.setUploadTarget(COMPANY);
    state.setUploadTarget(null);
    assert.deepEqual(state.draftTarget, PROJECT);
  } finally {
    release();
    await pending;
  }
  assert.deepEqual(state.receiptNotice.library, PROJECT);
});

for (const [status, code, error] of [
  [409, 'project_archived', 'target_archived'],
  [404, 'project_not_found', 'target_unavailable'],
]) {
  test(`${code} clears the target but retains the draft and refreshes projects once`, async (t) => {
    let stale = 0;
    const state = owner(t, {
      onprojectsstale() {
        stale++;
      },
    });
    const file = state.draftFile;
    const ids = [];
    t.mock.method(globalThis, 'fetch', async (_url, options) => {
      ids.push(options.body.get('request_id'));
      return ids.length === 1 ? json({ detail: { code } }, status) : receipt(options);
    });
    state.openUpload(PROJECT);
    await state.submitUpload();
    assert.equal(state.formError, error);
    assert.equal(state.draftTarget, null);
    assert.equal(state.draftFile, file);
    assert.equal(state.draftTitle, '  Guide  ');
    assert.equal(stale, 1);
    await state.submitUpload();
    assert.equal(ids.length, 1);
    state.setUploadTarget(PROJECT);
    await state.submitUpload();
    assert.notEqual(ids[0], ids[1]);
    assert.equal(stale, 1);
  });
}

test('a 404 without a project code remains service_unavailable and keeps the target', async (t) => {
  let stale = 0;
  const state = owner(t, {
    onprojectsstale() {
      stale++;
    },
  });
  t.mock.method(globalThis, 'fetch', async () => json({}, 404));
  state.openUpload(PROJECT);
  await state.submitUpload();
  assert.equal(state.formError, 'service_unavailable');
  assert.deepEqual(state.draftTarget, PROJECT);
  assert.equal(stale, 0);
});

for (const [library, visible] of [
  [{ type: 'all' }, true],
  [{ type: 'company' }, false],
  [{ type: 'project', projectId: 'p-one' }, true],
  [{ type: 'project', projectId: 'another-project' }, false],
]) {
  test(`project receipts and stale list responses respect ${JSON.stringify(library)}`, async (t) => {
    const state = owner(t, { library });
    let release;
    t.mock.method(globalThis, 'fetch', (_url, options) =>
      options.method === 'POST'
        ? Promise.resolve(receipt(options))
        : new Promise((resolve) => {
            release = () => resolve(json({ items: [], next_cursor: null }));
          }),
    );
    const listing = state.reload();
    state.openUpload(PROJECT);
    await state.submitUpload();
    assert.deepEqual(state.receiptNotice, {
      title: 'Guide',
      hiddenByFilter: !visible,
      library: PROJECT,
    });
    assert.equal(state.items.length, visible ? 1 : 0);
    if (visible) assert.deepEqual(state.items[0].library, PROJECT);
    release();
    await listing;
    assert.equal(state.items.length, visible ? 1 : 0);
    if (visible) assert.deepEqual(state.items[0].library, PROJECT);
  });
}

test('discard and dispose clear the selected upload target', (t) => {
  const state = owner(t);
  state.openUpload(PROJECT);
  state.discardUpload();
  assert.equal(state.draftTarget, null);
  state.openUpload(COMPANY);
  state.dispose();
  assert.equal(state.draftTarget, null);
});

const keys = [
  'scopeProject',
  'target',
  'targetPlaceholder',
  'errors.target_unavailable',
  'errors.target_archived',
];
for (const locale of ['en-US', 'vi-VN', 'ru-RU']) {
  test(`${locale} provides all five upload target translations`, async () => {
    const catalog = JSON.parse(
      await readFile(
        new URL(`../src/lib/i18n/locales/${locale}/translation.json`, import.meta.url),
        'utf8',
      ),
    );
    for (const key of keys) {
      assert.equal(typeof catalog[`documents.upload.${key}`], 'string', key);
      assert.ok(catalog[`documents.upload.${key}`].trim(), key);
    }
  });
}

test('upload target components render selection scope and access controls', async (t) => {
  const server = await createServer({
    root: fileURLToPath(new URL('../', import.meta.url)),
    cacheDir: fileURLToPath(new URL('../dist/.f025-upload-target-cache', import.meta.url)),
    configFile: false,
    plugins: [svelte()],
    server: { middlewareMode: true, hmr: false, ws: false },
    appType: 'custom',
  });
  try {
    const { render } = await server.ssrLoadModule('svelte/server');
    const { default: Panel } = await server.ssrLoadModule(
      '/src/lib/features/documents/DocumentUploadPanel.svelte',
    );
    const { default: View } = await server.ssrLoadModule(
      '/src/lib/features/documents/DocumentsView.svelte',
    );
    const { createDocumentsState: createState } = await server.ssrLoadModule(
      '/src/lib/features/documents/documents-state.svelte.ts',
    );
    const { initI18n, setLocale, i18n } = await server.ssrLoadModule('/src/lib/i18n/index.ts');
    await initI18n();
    await setLocale('en-US');
    let current;
    i18n.subscribe((value) => {
      current = value;
    })();
    const make = (t, library = { type: 'all' }) => {
      const state = createState({ csrfToken: 'csrf', onexpired() {}, library });
      state.loaded = true;
      t.after(() => state.dispose());
      return state;
    };
    const picker = (html) =>
      html.match(/<select\b[^>]*id="upload-target"[^>]*>[\s\S]*?<\/select>/)?.[0];

    await t.test(
      'All offers an empty option and each supplied target and disables submit without a target',
      (t) => {
        const documents = make(t);
        const html = render(Panel, { props: { documents, targets: [COMPANY, PROJECT] } }).body;
        assert.match(html, /<label\b[^>]*for="upload-target"/);
        assert.ok(html.includes(current.t('documents.upload.target')));
        assert.deepEqual(
          [...picker(html).matchAll(/<option\b[^>]*value="([^"]*)"/g)].map((match) => match[1]),
          ['', 'company', 'project:p-one'],
        );
        assert.ok(html.includes(current.t('documents.upload.targetPlaceholder')));
        assert.match(html, /<button\b[^>]*type="submit"[^>]*\sdisabled/);
        documents.setUploadTarget(PROJECT);
        const selected = render(Panel, { props: { documents, targets: [COMPANY, PROJECT] } }).body;
        assert.ok(picker(selected));
        assert.doesNotMatch(selected, /<button\b[^>]*type="submit"[^>]*\sdisabled/);
      },
    );

    await t.test('a fixed project shows its localized scope and no picker', (t) => {
      const documents = make(t, { type: 'project', projectId: 'p-one' });
      documents.openUpload(PROJECT);
      const html = render(Panel, { props: { documents, targets: [COMPANY, PROJECT] } }).body;
      assert.equal(picker(html), undefined);
      assert.ok(html.includes(current.t('documents.upload.scopeProject', { name: 'Project One' })));
      documents.setUploadTarget(null);
      assert.ok(picker(render(Panel, { props: { documents, targets: [COMPANY, PROJECT] } }).body));
    });

    for (const [name, library, overrides, visible] of [
      ['all', { type: 'all' }, {}, true],
      ['company', { type: 'company' }, {}, true],
      ['open project', { type: 'project', projectId: 'p-one' }, {}, true],
      ['archived project', { type: 'project', projectId: 'p-old' }, {}, false],
      ['unknown project', { type: 'project', projectId: 'missing' }, {}, false],
      ['non-admin', { type: 'all' }, { canAdmin: false }, false],
      [
        'locked library',
        { type: 'project', projectId: 'p-one' },
        { lockedLibrary: { type: 'project', projectId: 'p-one' } },
        false,
      ],
      ['upload locked', { type: 'all' }, { uploadLocked: true }, false],
    ]) {
      await t.test(`DocumentsView upload visibility: ${name}`, (t) => {
        const documents = make(t, library);
        documents.uploadLocked = overrides.uploadLocked ?? false;
        const html = render(View, {
          props: { documents, projects: [PROJECT.project, ARCHIVED], canAdmin: true, ...overrides },
        }).body;
        assert.equal(html.includes(current.t('documents.addDocument')), visible);
        assert.equal(/<dialog\b[^>]*class="[^"]*\bdocument-upload-dialog\b/.test(html), visible);
      });
    }

    await t.test(
      'the renamed dialog offers company and open projects while excluding archived projects',
      (t) => {
        const documents = make(t);
        documents.openUpload(null);
        const html = render(View, {
          props: { documents, canAdmin: true, projects: [PROJECT.project, ARCHIVED] },
        }).body;
        assert.match(html, /<dialog\b[^>]*class="[^"]*\bdocument-upload-dialog\b/);
        const select = picker(html);
        assert.ok(select);
        assert.match(select, /value="company"/);
        assert.match(select, /value="project:p-one"/);
        assert.doesNotMatch(select, /p-old|Old Project/);
      },
    );
  } finally {
    await server.close();
  }
});
