import assert from 'node:assert/strict';
import test from 'node:test';
import { fileURLToPath } from 'node:url';
import { createServer } from 'vite';
import { svelte } from '@sveltejs/vite-plugin-svelte';
import { loadState, json } from './state-loader.mjs';

const LIBRARY = { type: 'project', projectId: 'p1' };
const TARGET = {
  type: 'project',
  project: { id: 'p1', code: 'alpha', name: 'Alpha project', archived: false },
};
const OTHER = { id: 'p2', code: 'beta', name: 'Other project', archived: false };
const document = {
  document_id: 'accepted',
  title: 'Project guide',
  original_filename: 'guide.txt',
  mime_type: 'text/plain',
  size_bytes: 5,
  status: 'ready',
  uploaded_at: '2026-12-11T09:00:00Z',
  uploader: null,
  error_code: null,
};
const { createDocumentsState } = await loadState(
  '../src/lib/features/documents/documents-state.svelte.ts',
);

function owner(t, options = {}) {
  const state = createDocumentsState({
    csrfToken: 'project-csrf',
    onexpired() {},
    library: LIBRARY,
    ...options,
  });
  t.after(() => state.dispose());
  state.openUpload(TARGET);
  state.selectFiles([new File(['guide'], 'guide.txt', { type: 'text/plain' })]);
  state.setTitle('Project guide');
  return state;
}

test('a project-page owner uploads to its project and inserts the receipt in its library', async (t) => {
  const state = owner(t);
  const fetchMock = t.mock.method(globalThis, 'fetch', async (url, options) => {
    assert.equal(url, '/admin/documents/projects/p1');
    assert.equal(options.method, 'POST');
    assert.equal(new Headers(options.headers).get('X-CSRF-Token'), 'project-csrf');
    return json({ request_id: options.body.get('request_id'), document }, 202);
  });
  await state.submitUpload();
  assert.equal(fetchMock.mock.callCount(), 1);
  assert.deepEqual(state.items, [{ ...document, library: TARGET }]);
  assert.deepEqual(state.receiptNotice, {
    title: 'Project guide',
    hiddenByFilter: false,
    library: TARGET,
  });
});

test('an archived project upload refreshes project metadata exactly once', async (t) => {
  let stale = 0;
  const state = owner(t, {
    onprojectsstale() {
      stale++;
    },
  });
  const file = state.draftFile;
  const fetchMock = t.mock.method(globalThis, 'fetch', async () =>
    json({ detail: { code: 'project_archived' } }, 409),
  );
  await state.submitUpload();
  assert.equal(stale, 1);
  assert.equal(state.formError, 'target_archived');
  assert.equal(state.draftTarget, null);
  assert.equal(state.draftFile, file);
  assert.equal(state.draftTitle, 'Project guide');
  await state.submitUpload();
  assert.equal(stale, 1);
  assert.equal(fetchMock.mock.callCount(), 1);
});

test('locked project upload renders only the supplied project target', async (t) => {
  const server = await createServer({
    root: fileURLToPath(new URL('../', import.meta.url)),
    cacheDir: fileURLToPath(new URL('../dist/.f025-project-page-upload-cache', import.meta.url)),
    configFile: false,
    plugins: [svelte()],
    server: { middlewareMode: true, hmr: false, ws: false },
    appType: 'custom',
  });
  try {
    const { render } = await server.ssrLoadModule('svelte/server');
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
    const make = (t) => {
      const state = createState({ csrfToken: 'csrf', onexpired() {}, library: LIBRARY });
      state.loaded = true;
      t.after(() => state.dispose());
      return state;
    };
    const html = (documents, lockedTarget = TARGET) =>
      render(View, {
        props: {
          documents,
          canAdmin: true,
          lockedLibrary: LIBRARY,
          lockedTarget,
          projects: [TARGET.project, OTHER],
        },
      }).body;

    await t.test(
      'an open locked project offers upload and a fixed project scope without a picker',
      (t) => {
        const documents = make(t);
        documents.openUpload(TARGET);
        const output = html(documents);
        assert.ok(output.includes(current.t('documents.addDocument')));
        assert.match(output, /<dialog\b[^>]*class="[^"]*\bdocument-upload-dialog\b/);
        assert.doesNotMatch(output, /<select\b/);
        assert.ok(
          output.includes(current.t('documents.upload.scopeProject', { name: 'Alpha project' })),
        );
        assert.doesNotMatch(output, /<nav\b/);
        assert.ok(!output.includes(`aria-label="${current.t('documents.columns.library')}"`));
      },
    );

    await t.test(
      'clearing the draft target offers only the locked project and an empty option',
      (t) => {
        const documents = make(t);
        documents.openUpload(TARGET);
        documents.setUploadTarget(null);
        const output = html(documents);
        const select = output.match(
          /<select\b[^>]*id="upload-target"[^>]*>[\s\S]*?<\/select>/,
        )?.[0];
        assert.ok(select);
        assert.deepEqual(
          [...select.matchAll(/<option\b[^>]*value="([^"]*)"/g)].map((match) => match[1]),
          ['', 'project:p1'],
        );
        assert.ok(select.includes('Alpha project'));
        assert.doesNotMatch(select, /company|project:p2|Other project/);
        assert.match(output, /<button\b[^>]*type="submit"[^>]*\sdisabled/);
      },
    );

    await t.test(
      'a locked library without an available target has no upload button or dialog',
      (t) => {
        const documents = make(t);
        documents.openUpload(TARGET);
        const output = html(documents, null);
        assert.ok(!output.includes(current.t('documents.addDocument')));
        assert.doesNotMatch(output, /<dialog\b[^>]*class="[^"]*\bdocument-upload-dialog\b/);
        assert.doesNotMatch(output, /<select\b/);
      },
    );
  } finally {
    await server.close();
  }
});
