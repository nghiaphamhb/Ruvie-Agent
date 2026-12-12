import assert from 'node:assert/strict';
import test from 'node:test';
import { fileURLToPath } from 'node:url';
import { createServer } from 'vite';
import { svelte } from '@sveltejs/vite-plugin-svelte';
import { loadState, json } from './state-loader.mjs';
import {
  getProjectOverview,
  isProjectMember,
  isProjectOverview,
  listProjectMembers,
  ProjectsApiError,
} from '../src/lib/features/projects/projects-api.ts';
import { listLibraryDocuments } from '../src/lib/features/documents/documents-api.ts';

// FE024-004: project overview/members API, project page state and the page itself.

const overview = (overrides = {}) => ({
  id: 'p1',
  code: 'alpha',
  name: 'Alpha project',
  archived: false,
  description: 'Shared files of the Alpha team.',
  member_count: 2,
  documents: { pending: 1, running: 0, ready: 3, failed: 1 },
  ...overrides,
});
const members = [
  { id: 'u1', display_name: 'An', email: 'an@example.test' },
  { id: 'u2', display_name: 'Binh', email: 'binh@example.test' },
];
const latestDocument = {
  document_id: 'd1',
  title: 'Alpha guide',
  original_filename: 'guide.pdf',
  mime_type: 'application/pdf',
  size_bytes: 10,
  status: 'ready',
  uploaded_at: '2026-12-06T09:00:00Z',
  uploader: null,
  error_code: null,
  library: {
    type: 'project',
    project: { id: 'p1', code: 'alpha', name: 'Alpha project', archived: false },
  },
};

async function withFetch(handler, run) {
  const original = globalThis.fetch;
  const calls = [];
  globalThis.fetch = async (url, options = {}) => {
    calls.push({ url: String(url), options });
    return handler(String(url), options);
  };
  try {
    await run(calls);
  } finally {
    globalThis.fetch = original;
  }
}

test('overview and member validators accept only the documented shapes', () => {
  assert.equal(isProjectOverview(overview()), true);
  assert.equal(isProjectOverview(overview({ description: '' })), true);
  for (const bad of [
    overview({ description: null }),
    overview({ member_count: -1 }),
    overview({ member_count: 1.5 }),
    overview({ documents: { pending: 0, running: 0, ready: 0 } }),
    overview({ documents: null }),
    overview({ archived: 'no' }),
    { ...overview(), code: '' },
  ]) {
    assert.equal(isProjectOverview(bad), false, JSON.stringify(bad));
  }
  assert.equal(isProjectMember({ id: 'u1', display_name: 'An' }), true);
  assert.equal(isProjectMember(members[0]), true);
  assert.equal(isProjectMember({ id: '', display_name: 'An' }), false);
  assert.equal(isProjectMember({ id: 'u1', display_name: 'An', email: null }), false);
});

test('project API reads overview and members without caching and keeps the status', async () => {
  await withFetch(
    (url) => {
      if (url === '/projects/p1') return json(overview());
      if (url === '/projects/p1/members') return json({ items: members });
      if (url === '/projects/a%2Fb') return json({ detail: { code: 'project_not_found' } }, 404);
      if (url === '/projects/other') return json(overview());
      return json({}, 500);
    },
    async (calls) => {
      assert.deepEqual(await getProjectOverview('p1'), overview());
      assert.deepEqual(await listProjectMembers('p1'), members);
      for (const call of calls) {
        assert.equal(call.options.cache, 'no-store');
        assert.equal(call.options.credentials, 'same-origin');
      }
      // The id is path-encoded; a 404 keeps its status for the caller.
      await assert.rejects(
        getProjectOverview('a/b'),
        (error) => error instanceof ProjectsApiError && error.status === 404,
      );
      // An answer about another project is not accepted.
      await assert.rejects(getProjectOverview('other'), ProjectsApiError);
    },
  );
});

test('library listing sends a bounded limit', async () => {
  await withFetch(
    () => json({ items: [], next_cursor: null }),
    async (calls) => {
      await listLibraryDocuments({ type: 'project', projectId: 'p1' }, { limit: 5 });
      await listLibraryDocuments({ type: 'all' }, { limit: 99 });
      await listLibraryDocuments({ type: 'all' });
      const limits = calls.map((call) => new URL(call.url, 'https://app.test').searchParams);
      assert.equal(limits[0].get('limit'), '5');
      assert.equal(limits[0].get('project_id'), 'p1');
      assert.equal(limits[1].get('limit'), '20');
      assert.equal(limits[2].get('limit'), '20');
    },
  );
});

test('project page state loads together and routes 401 and 404 once', async () => {
  const mod = await loadState('../src/lib/features/projects/project-page-state.svelte.ts');
  assert.ok(mod, 'The project page must have a state owner');

  const routes = (overrides = {}) => ({
    '/projects/p1': () => json(overview()),
    '/projects/p1/members': () => json({ items: members }),
    '/documents': () => json({ items: [latestDocument], next_cursor: null }),
    ...overrides,
  });
  const serve = (table) => (url) => table[url.split('?')[0]]();
  const create = () => {
    const events = { expired: 0, unavailable: 0 };
    const page = mod.createProjectPageState({
      projectId: 'p1',
      onexpired: () => events.expired++,
      onunavailable: () => events.unavailable++,
    });
    return { page, events };
  };

  await withFetch(serve(routes()), async (calls) => {
    const { page, events } = create();
    await page.reload();
    assert.equal(page.loaded, true);
    assert.equal(page.error, null);
    assert.equal(page.overview.name, 'Alpha project');
    assert.equal(page.members.length, 2);
    assert.equal(page.latest[0].title, 'Alpha guide');
    assert.deepEqual(events, { expired: 0, unavailable: 0 });
    const documentsCall = calls.find((call) => call.url.startsWith('/documents'));
    assert.equal(new URL(documentsCall.url, 'https://app.test').searchParams.get('limit'), '5');
  });

  await withFetch(
    serve(routes({ '/projects/p1': () => json({ detail: { code: 'project_not_found' } }, 404) })),
    async () => {
      const { page, events } = create();
      await page.reload();
      assert.deepEqual(events, { expired: 0, unavailable: 1 });
      await page.reload();
      assert.equal(events.unavailable, 1, 'a disposed page sends no more requests');
    },
  );

  await withFetch(
    serve(routes({ '/documents': () => json({ detail: { code: 'project_not_found' } }, 404) })),
    async () => {
      const { page, events } = create();
      await page.reload();
      assert.deepEqual(events, { expired: 0, unavailable: 1 });
    },
  );

  await withFetch(serve(routes({ '/projects/p1/members': () => json({}, 401) })), async () => {
    const { page, events } = create();
    await page.reload();
    assert.deepEqual(events, { expired: 1, unavailable: 0 });
  });

  await withFetch(
    serve(routes({ '/projects/p1': () => json({ detail: 'private' }, 500) })),
    async () => {
      const { page, events } = create();
      await page.reload();
      assert.equal(page.error, 'load_failed');
      assert.equal(page.loaded, false);
      assert.deepEqual(events, { expired: 0, unavailable: 0 });
    },
  );
});

test('project page state ignores an answer that arrives after disposal', async () => {
  const mod = await loadState('../src/lib/features/projects/project-page-state.svelte.ts');
  let release;
  await withFetch(
    (url, options) =>
      new Promise((resolve, reject) => {
        options.signal?.addEventListener('abort', () =>
          reject(new DOMException('Aborted', 'AbortError')),
        );
        if (url === '/projects/p1') release = () => resolve(json(overview()));
        else if (url === '/projects/p1/members') resolve(json({ items: members }));
        else resolve(json({ items: [], next_cursor: null }));
      }),
    async () => {
      let unavailable = 0;
      const page = mod.createProjectPageState({
        projectId: 'p1',
        onexpired: () => assert.fail('no 401 here'),
        onunavailable: () => unavailable++,
      });
      const pending = page.reload();
      page.dispose();
      release?.();
      await pending;
      assert.equal(page.overview, null);
      assert.equal(unavailable, 0);
    },
  );
});

function owner() {
  return {
    items: [],
    loaded: true,
    loading: false,
    loadingMore: false,
    error: null,
    query: '',
    status: undefined,
    library: { type: 'project', projectId: 'p1' },
    nextCursor: null,
    uploadLocked: false,
    draftTarget: latestDocument.library,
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

function pageState(overrides = {}) {
  return {
    projectId: 'p1',
    overview: overview(),
    members,
    latest: [latestDocument],
    loading: false,
    loaded: true,
    error: null,
    reload() {
      assert.fail('SSR must not trigger a request');
    },
    dispose() {},
    ...overrides,
  };
}

test('project page renders tabs, overview, members and the locked library', async (t) => {
  const server = await createServer({
    root: fileURLToPath(new URL('../', import.meta.url)),
    cacheDir: fileURLToPath(new URL('../dist/.project-page-test-cache', import.meta.url)),
    configFile: false,
    plugins: [svelte()],
    server: { middlewareMode: true, hmr: false },
    appType: 'custom',
  });
  try {
    const { render } = await server.ssrLoadModule('svelte/server');
    const { default: Page } = await server.ssrLoadModule(
      '/src/lib/features/projects/ProjectPage.svelte',
    );
    const { initI18n, setLocale, i18n } = await server.ssrLoadModule('/src/lib/i18n/index.ts');
    await initI18n();
    const base = { documents: owner(), onback() {}, onunavailable() {} };

    for (const locale of ['vi-VN', 'en-US', 'ru-RU']) {
      await t.test(locale, async (t) => {
        await setLocale(locale);
        let current;
        i18n.subscribe((value) => {
          current = value;
        })();
        const text = (key) => current.t(key);

        await t.test('overview shows the facts, counts and latest documents', () => {
          const html = render(Page, { props: { ...base, page: pageState() } }).body;
          assert.match(html, /<h1\b[^>]*data-view-heading[^>]*>\s*Alpha project\s*<\/h1>/);
          assert.match(html, /role="tablist"/);
          const tabs = [...html.matchAll(/<button\b[^>]*role="tab"[^>]*>([^<]*)<\/button>/g)];
          assert.deepEqual(
            tabs.map((match) => match[1].trim()),
            ['overview', 'documents', 'members'].map((tab) => text(`projectPage.tabs.${tab}`)),
          );
          const selected = tabs.filter((match) => /aria-selected="true"/.test(match[0]));
          assert.equal(selected.length, 1);
          assert.ok(selected[0][1].includes(text('projectPage.tabs.overview')));
          assert.match(html, /role="tabpanel"[^>]*aria-labelledby="project-tab-overview"/);
          for (const value of [
            'alpha',
            'Shared files of the Alpha team.',
            'Alpha guide',
            text('projectPage.latestDocuments'),
            text('upload.status.failed'),
          ]) {
            assert.ok(html.includes(value), value);
          }
          assert.ok(!html.includes(text('documents.libraries.archived')));
        });

        await t.test('overview offers a new chat in the project, off when archived', () => {
          const label = text('projectPage.newChat');
          const button = (html) =>
            html.match(new RegExp(`<button class="primary new-chat[^"]*"[^>]*>[\\s\\S]*?${label}`));
          assert.equal(button(render(Page, { props: { ...base, page: pageState() } }).body), null);
          const props = { ...base, onnewchat() {} };
          const open = button(render(Page, { props: { ...props, page: pageState() } }).body);
          assert.ok(open, 'shown on Overview');
          assert.doesNotMatch(open[0], /disabled/);
          const archived = button(
            render(Page, {
              props: { ...props, page: pageState({ overview: overview({ archived: true }) }) },
            }).body,
          );
          assert.match(archived[0], /disabled/);
          const other = render(Page, {
            props: { ...props, page: pageState(), initialTab: 'members' },
          }).body;
          assert.equal(button(other), null, 'only on Overview');
        });

        await t.test('empty description, empty latest list and archive badge', () => {
          const html = render(Page, {
            props: {
              ...base,
              page: pageState({
                overview: overview({ description: '  ', archived: true }),
                latest: [],
              }),
            },
          }).body;
          assert.ok(html.includes(text('projectPage.noDescription')));
          assert.ok(html.includes(text('projectPage.noDocuments')));
          assert.ok(html.includes(text('documents.libraries.archived')));
        });

        await t.test('members hide email from a member and show it to an admin', () => {
          const member = render(Page, {
            props: { ...base, page: pageState(), initialTab: 'members' },
          }).body;
          assert.ok(member.includes('An') && member.includes('Binh'));
          assert.ok(!member.includes('an@example.test'));
          assert.ok(!member.includes(`>${text('projectPage.members.email')}<`));
          const admin = render(Page, {
            props: { ...base, page: pageState(), initialTab: 'members', canAdmin: true },
          }).body;
          assert.ok(admin.includes('an@example.test'));
          assert.match(admin, /<span class="user-email[^"]*">an@example.test<\/span>/);
          assert.match(admin, /<span class="user-email[^"]*">binh@example.test<\/span>/);
          const empty = render(Page, {
            props: { ...base, page: pageState({ members: [] }), initialTab: 'members' },
          }).body;
          assert.ok(empty.includes(text('projectPage.members.empty')));
        });

        await t.test('documents tab keeps the project library layout locked', () => {
          const html = render(Page, {
            props: { ...base, page: pageState(), initialTab: 'documents', canAdmin: true },
          }).body;
          assert.match(html, /<h2 id="documents-heading"[^>]*>/);
          assert.equal(html.match(/<h1\b/g).length, 1);
          assert.doesNotMatch(html, /<nav\b/);
          assert.doesNotMatch(html, /<select\b/);
          assert.doesNotMatch(
            html,
            new RegExp(`aria-label="${text('documents.columns.library')}"`),
          );
        });

        for (const [name, canAdmin, page, visible] of [
          ['admin with open overview', true, pageState(), true],
          [
            'admin with archived overview',
            true,
            pageState({ overview: overview({ archived: true }) }),
            false,
          ],
          ['non-admin', false, pageState(), false],
          [
            'overview not loaded',
            true,
            pageState({ overview: null, loaded: false, loading: true }),
            false,
          ],
        ]) {
          await t.test(`documents tab upload visibility: ${name}`, () => {
            const html = render(Page, {
              props: { ...base, page, initialTab: 'documents', canAdmin },
            }).body;
            assert.equal(html.includes(text('documents.addDocument')), visible);
            assert.equal(/<dialog\b/.test(html), visible);
          });
        }

        // FE024-008: the "My conversations" tab.
        await t.test('my conversations tab lists, pages and reports states', () => {
          const conversations = (overrides = {}) => ({
            conversations: [
              { id: 'c1', title: 'Pump checklist', version: 1, updated_at: '2026-12-10T08:00:00Z' },
            ],
            listLoading: false,
            listError: false,
            listCursor: null,
            conversationId: null,
            projectId: 'p1',
            loadList() {
              assert.fail('SSR must not trigger a request');
            },
            ...overrides,
          });
          const tabsOf = (html) =>
            [...html.matchAll(/<button\b[^>]*role="tab"[^>]*>([^<]*)<\/button>/g)].map((match) =>
              match[1].trim(),
            );
          const withTab = render(Page, {
            props: { ...base, page: pageState(), conversations: conversations() },
          }).body;
          assert.deepEqual(
            tabsOf(withTab),
            ['overview', 'documents', 'conversations', 'members'].map((tab) =>
              text(`projectPage.tabs.${tab}`),
            ),
          );
          const open = (overrides) =>
            render(Page, {
              props: {
                ...base,
                page: pageState(),
                conversations: conversations(overrides),
                initialTab: 'conversations',
              },
            }).body;
          const listed = open();
          assert.match(listed, /aria-labelledby="project-tab-conversations"/);
          assert.match(
            listed,
            /<button class="conversation-link[^"]*"[^>]*title="Pump checklist"[^>]*>[\s\S]*?<svg\b[\s\S]*?<span class="conversation-title[^"]*">Pump checklist<\/span>[\s\S]*?<\/button>/,
          );
          assert.match(listed, /<td class="updated[^"]*">\s*<time datetime="2026-12-10T08:00:00Z"/);
          // Toolbar count ("N+" while more pages exist) and the column headings.
          assert.ok(listed.includes(current.t('history.count', { count: 1 })));
          assert.ok(listed.includes(text('projectPage.conversations.order')));
          const headers = [...listed.matchAll(/<th\b[^>]*scope="col"[^>]*>([^<]*)<\/th>/g)].map(
            (match) => match[1].trim(),
          );
          assert.deepEqual(headers, [
            text('history.columns.title'),
            text('history.columns.updated'),
          ]);
          assert.ok(listed.includes(text('history.columns.updated')));
          assert.ok(!listed.includes(text('projectPage.conversations.more')));
          const paged = open({ listCursor: 'next' });
          assert.ok(paged.includes(text('projectPage.conversations.more')));
          assert.ok(paged.includes(current.t('history.countMore', { count: 1 })));
          // The tab offers "New chat in project" only when the page can start one.
          const secondary = (html) =>
            html.match(/<button class="secondary[^"]*"[^>]*>[\s\S]*?<\/button>/)?.[0] ?? null;
          assert.equal(secondary(listed), null);
          const withChat = (overrides, page = pageState()) =>
            render(Page, {
              props: {
                ...base,
                page,
                conversations: conversations(overrides),
                initialTab: 'conversations',
                onnewchat() {},
              },
            }).body;
          const button = secondary(withChat());
          assert.ok(button.includes(text('projectPage.newChat')));
          assert.doesNotMatch(button, /disabled/);
          assert.match(
            secondary(withChat({}, pageState({ overview: overview({ archived: true }) }))),
            /disabled/,
          );
          const empty = withChat({ conversations: [] });
          const escape = (value) => value.replaceAll('&', '&amp;').replaceAll('<', '&lt;');
          assert.match(empty, /class="conversation-empty[^"]*"/);
          assert.ok(empty.includes(escape(text('projectPage.conversations.emptyTitle'))));
          assert.ok(empty.includes(escape(text('projectPage.conversations.empty'))));
          assert.ok(secondary(empty).includes(text('projectPage.newChat')));
          assert.doesNotMatch(empty, /conversation-head/);
          const failed = open({ conversations: [], listError: true });
          assert.match(failed, /role="alert"/);
          assert.ok(failed.includes(text('projectPage.conversations.loadFailed')));
          assert.ok(failed.includes(text('common.retry')));
          const loading = open({ conversations: [], listLoading: true });
          assert.match(loading, /role="status"/);
          assert.ok(loading.includes(text('projectPage.conversations.loading')));
        });

        await t.test('loading and failure states replace the tabs', () => {
          const loading = render(Page, {
            props: {
              ...base,
              page: pageState({ overview: null, loaded: false, loading: true }),
            },
          }).body;
          assert.match(loading, /role="status"/);
          assert.doesNotMatch(loading, /role="tablist"/);
          const failed = render(Page, {
            props: {
              ...base,
              page: pageState({ overview: null, loaded: false, error: 'load_failed' }),
            },
          }).body;
          assert.match(failed, /role="alert"/);
          assert.ok(failed.includes(text('projectPage.loadFailed')));
          assert.ok(failed.includes(text('common.retry')));
        });
      });
    }
  } finally {
    await server.close();
  }
});
