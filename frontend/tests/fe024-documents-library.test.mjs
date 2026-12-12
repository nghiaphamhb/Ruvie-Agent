import assert from 'node:assert/strict';
import test from 'node:test';
import { fileURLToPath } from 'node:url';
import { createServer } from 'vite';
import { svelte } from '@sveltejs/vite-plugin-svelte';

// FE024-002: library tree, Library column and filter, and the locked library view.

const projects = [
  { id: 'p-alpha', code: 'alpha', name: 'Alpha project', archived: false },
  { id: 'p-old', code: 'old', name: 'Old project', archived: true },
];
const row = (id, library) => ({
  document_id: id,
  title: `Guide ${id}`,
  original_filename: 'guide.txt',
  mime_type: 'text/plain',
  size_bytes: 10,
  status: 'ready',
  uploaded_at: '2026-12-06T09:00:00Z',
  uploader: null,
  error_code: null,
  library,
});
const companyRow = row('c1', { type: 'company', project: null });
const projectRow = row('a1', { type: 'project', project: { ...projects[1], id: 'p-old' } });

function owner(library, items = [companyRow, projectRow]) {
  return {
    items,
    loaded: true,
    loading: false,
    loadingMore: false,
    error: null,
    query: '',
    status: undefined,
    library,
    nextCursor: null,
    uploadLocked: false,
    draftTarget: null,
    receiptNotice: null,
    processingTimedOut: false,
    statusAnnouncement: null,
    reload() {
      assert.fail('SSR must not trigger a request');
    },
    setLibrary() {},
    setQuery() {},
    setStatus() {},
    loadMore() {},
  };
}

// A header filter menu is a hidden popover inside its header; leave it out of the name.
const headers = (html) =>
  [...html.matchAll(/<th\b[^>]*scope="col"[^>]*>([\s\S]*?)<\/th>/g)].map((match) =>
    match[1]
      .replace(/<div[^>]*role="menu"[\s\S]*?<\/div>/g, '')
      .replace(/<[^>]*>/g, '')
      .trim(),
  );
// Options of the header filter menu named `label`, as [value text, checked].
const menuOptions = (html, label) => {
  const menu = html.match(
    new RegExp(`<div[^>]*role="menu"[^>]*aria-label="${label}"[^>]*>([\\s\\S]*?)<\\/div>`),
  );
  assert.ok(menu, `menu ${label}`);
  return [
    ...menu[1].matchAll(/<button[^>]*aria-checked="(true|false)"[^>]*>([\s\S]*?)<\/button>/g),
  ].map((match) => [
    match[2]
      .replace(/<[^>]*>/g, '')
      .replace('✓', '')
      .trim(),
    match[1] === 'true',
  ]);
};

test('documents library renders the tree, Library column and locked view', async (t) => {
  const server = await createServer({
    root: fileURLToPath(new URL('../', import.meta.url)),
    cacheDir: fileURLToPath(new URL('../dist/.documents-library-test-cache', import.meta.url)),
    configFile: false,
    plugins: [svelte()],
    server: { middlewareMode: true, hmr: false },
    appType: 'custom',
  });
  try {
    const { render } = await server.ssrLoadModule('svelte/server');
    const { default: View } = await server.ssrLoadModule(
      '/src/lib/features/documents/DocumentsView.svelte',
    );
    const { default: Tree } = await server.ssrLoadModule(
      '/src/lib/features/documents/LibraryTree.svelte',
    );
    const { default: Table } = await server.ssrLoadModule(
      '/src/lib/features/documents/DocumentsTable.svelte',
    );
    const { initI18n, setLocale, i18n } = await server.ssrLoadModule('/src/lib/i18n/index.ts');
    await initI18n();

    for (const locale of ['vi-VN', 'en-US', 'ru-RU']) {
      await t.test(locale, async (t) => {
        await setLocale(locale);
        let current;
        i18n.subscribe((value) => {
          current = value;
        })();
        const text = (key, values) => current.t(key, values);

        await t.test('tree lists All, Company and projects with archive labels', () => {
          const html = render(Tree, {
            props: { projects, selection: { type: 'all' }, onselect() {} },
          }).body;
          assert.match(html, /<nav\b[^>]*aria-label="[^"]+"/);
          for (const label of [
            text('documents.libraries.all'),
            text('documents.libraries.company'),
            text('documents.libraries.projects'),
            'Alpha project',
            'Old project',
          ]) {
            assert.ok(html.includes(label), label);
          }
          assert.equal(html.split(text('documents.libraries.archived')).length - 1, 1);
          const current = [
            ...html.matchAll(/<button\b[^>]*aria-current="page"[^>]*>([\s\S]*?)<\/button>/g),
          ];
          assert.equal(current.length, 1);
          assert.ok(current[0][1].includes(text('documents.libraries.all')));
          // Eight projects or fewer: no project search box.
          assert.doesNotMatch(html, /type="search"/);
        });

        await t.test('tree marks the chosen project and searches long lists', () => {
          const many = Array.from({ length: 9 }, (_, index) => ({
            id: `p${index}`,
            code: `c${index}`,
            name: `Project ${index}`,
            archived: false,
          }));
          const html = render(Tree, {
            props: {
              projects: many,
              selection: { type: 'project', projectId: 'p3' },
              onselect() {},
            },
          }).body;
          const current = [
            ...html.matchAll(/<button\b[^>]*aria-current="page"[^>]*>([\s\S]*?)<\/button>/g),
          ];
          assert.equal(current.length, 1);
          assert.ok(current[0][1].includes('Project 3'));
          assert.match(html, /type="search"/);
          assert.ok(html.includes(text('documents.libraries.searchProjects')));
        });

        await t.test('tree without projects hides the group; a load error offers retry', () => {
          const empty = render(Tree, {
            props: { projects: [], selection: { type: 'company' }, onselect() {} },
          }).body;
          assert.ok(!empty.includes(text('documents.libraries.projects')));
          const failed = render(Tree, {
            props: {
              projects: [],
              selection: { type: 'all' },
              onselect() {},
              projectsError: true,
              onretryprojects() {},
            },
          }).body;
          assert.match(failed, /role="alert"/);
          assert.ok(failed.includes(text('documents.libraries.projectsError')));
          assert.ok(failed.includes(text('common.retry')));
        });

        await t.test('the Library column follows Title and names each library', () => {
          const base = {
            items: [companyRow, projectRow],
            loaded: true,
            loading: false,
            loadingMore: false,
            error: null,
            filtered: false,
            hasMore: false,
            onretry() {},
            onloadmore() {},
          };
          const withLibrary = render(Table, { props: { ...base, showLibrary: true } }).body;
          assert.deepEqual(headers(withLibrary), [
            text('documents.columns.title'),
            text('documents.columns.library'),
            text('documents.columns.status'),
            text('documents.columns.uploadedAt'),
            text('documents.columns.uploader'),
          ]);
          assert.ok(withLibrary.includes(text('documents.libraries.company')));
          assert.ok(withLibrary.includes('Old project'));
          assert.ok(withLibrary.includes(text('documents.libraries.archived')));
          const without = render(Table, { props: base }).body;
          assert.equal(headers(without).length, 4);
          assert.ok(!headers(without).includes(text('documents.columns.library')));
          // project_unavailable is handled by the view, not shown as a list error.
          const unavailable = render(Table, {
            props: { ...base, error: 'project_unavailable' },
          }).body;
          assert.doesNotMatch(unavailable, /role="alert"/);
        });

        await t.test('All shows the tree and the Library and Status header filters', () => {
          const html = render(View, {
            props: { documents: owner({ type: 'all' }), projects, canAdmin: true },
          }).body;
          assert.match(html, /<nav\b/);
          // Filters live in the column headers, never in a standalone select.
          const table = html.match(/<table\b[\s\S]*?<\/table>/)?.[0];
          assert.ok(table);
          assert.doesNotMatch(table, /<select\b/);
          assert.ok(headers(html).includes(text('documents.columns.library')));
          assert.ok(headers(html).includes(text('documents.columns.status')));
          assert.equal(html.match(/class="column-filter[ "]/g).length, 2);
          assert.deepEqual(menuOptions(html, text('documents.columns.library')), [
            [text('documents.libraries.all'), true],
            [text('documents.libraries.company'), false],
            ['Alpha project', false],
            [text('documents.libraries.archivedProject', { name: 'Old project' }), false],
          ]);
          assert.deepEqual(menuOptions(html, text('documents.columns.status')), [
            [text('documents.allStatuses'), true],
            [text('upload.status.pending'), false],
            [text('upload.status.running'), false],
            [text('upload.status.ready'), false],
            [text('upload.status.failed'), false],
          ]);
          assert.ok(html.includes(text('documents.addDocument')));
        });

        await t.test('a chosen status shows in its header and is checked', () => {
          const documents = { ...owner({ type: 'all' }), status: 'ready' };
          const html = render(View, { props: { documents, projects } }).body;
          assert.ok(headers(html).includes(text('upload.status.ready')));
          assert.ok(
            menuOptions(html, text('documents.columns.status')).some(
              ([label, checked]) => label === text('upload.status.ready') && checked,
            ),
          );
        });

        await t.test('a header filter with no match keeps the header to change it back', () => {
          const documents = { ...owner({ type: 'all' }, []), status: 'failed' };
          const html = render(View, { props: { documents, projects } }).body;
          assert.equal(html.match(/class="column-filter[ "]/g).length, 2);
          assert.ok(html.includes(text('documents.noResults')));
          // Without a filter an empty library shows no header row.
          const empty = render(View, {
            props: { documents: owner({ type: 'all' }, []), projects },
          }).body;
          assert.doesNotMatch(empty, /<table\b/);
          assert.ok(empty.includes(text('documents.empty')));
        });

        await t.test(
          'an open project library keeps its header filter and offers admin upload',
          () => {
            const html = render(View, {
              props: {
                documents: owner({ type: 'project', projectId: 'p-alpha' }, [projectRow]),
                projects,
                canAdmin: true,
              },
            }).body;
            // The header names the chosen library, so the filter can be changed in place.
            assert.ok(headers(html).includes('Alpha project'));
            assert.ok(
              menuOptions(html, text('documents.columns.library')).some(
                ([label, checked]) => label === 'Alpha project' && checked,
              ),
            );
            assert.ok(html.includes(text('documents.addDocument')));
            assert.match(html, /<dialog\b/);
          },
        );

        await t.test('a locked library has no tree, filter, column or upload', () => {
          const locked = { type: 'project', projectId: 'p-alpha' };
          const html = render(View, {
            props: {
              documents: owner(locked, [projectRow]),
              projects,
              canAdmin: true,
              lockedLibrary: locked,
            },
          }).body;
          assert.doesNotMatch(html, /<nav\b/);
          assert.ok(!headers(html).includes(text('documents.columns.library')));
          // Only the Status header filter remains.
          assert.equal(html.match(/class="column-filter[ "]/g).length, 1);
          assert.doesNotMatch(
            html,
            new RegExp(`aria-label="${text('documents.columns.library')}"`),
          );
          assert.ok(!html.includes(text('documents.addDocument')));
          assert.match(html, /class="documents-layout[^"]*\blocked\b/);
          // The project page keeps its own heading; the library name is not repeated.
          assert.doesNotMatch(html, /<h1\b/);
          assert.doesNotMatch(html, /class="eyebrow[ "]/);
        });
      });
    }
  } finally {
    await server.close();
  }
});
