import assert from 'node:assert/strict';
import test from 'node:test';
import { fileURLToPath } from 'node:url';
import { createServer } from 'vite';
import { svelte } from '@sveltejs/vite-plugin-svelte';
import { loadState, json } from './state-loader.mjs';

// FE024-008: filtered conversation lists (History view, project tab), project label, filter menu.

const item = (id, project = null) => ({
  id,
  title: `Title ${id}`,
  version: 1,
  created_at: '2026-12-10T08:00:00Z',
  updated_at: '2026-12-10T08:00:00Z',
  project,
});
const page = (items, next = null) => json({ items, next_cursor: next });

/** Run `body` with a fake fetch that answers each call with the next queued response. */
async function withFetch(responses, body) {
  const original = globalThis.fetch;
  const calls = [];
  globalThis.fetch = async (url, init = {}) => {
    calls.push({ url, init });
    const next = responses.shift();
    assert.ok(next, `unexpected request ${url}`);
    return typeof next === 'function' ? next(url, init) : next;
  };
  try {
    await body(calls);
  } finally {
    globalThis.fetch = original;
  }
}

async function listState(overrides = {}) {
  const { createConversationListState } = await loadState(
    '../src/lib/features/chat/conversation-list-state.svelte.ts',
  );
  const log = [];
  const state = createConversationListState({
    csrfToken: 'csrf',
    onexpired: () => log.push('expired'),
    actions: {
      conversationId: 'open-1',
      async rename(id, title, version) {
        log.push(['rename', id, title, version]);
        return true;
      },
      async remove(id) {
        log.push(['remove', id]);
        return true;
      },
    },
    ...overrides,
  });
  return { state, log };
}

test('a project list sends project_id and pages with the cursor', async () => {
  const { state } = await listState({ projectId: 'p 1' });
  await withFetch(
    [page([item('a'), item('b')], 'next'), page([item('b'), item('c')])],
    async (calls) => {
      await state.loadList();
      assert.equal(calls[0].url, '/conversations?project_id=p%201');
      assert.equal(calls[0].init.method, 'GET');
      assert.equal(state.listCursor, 'next');
      await state.loadList(true);
      assert.equal(calls[1].url, '/conversations?project_id=p%201&cursor=next');
      assert.deepEqual(
        state.conversations.map((entry) => entry.id),
        ['a', 'b', 'c'],
      );
      assert.equal(state.listCursor, null);
      assert.equal(state.conversationId, 'open-1');
    },
  );
});

test('setProject clears the list and reloads with the new filter', async () => {
  const { state } = await listState();
  await withFetch([page([item('a')]), page([item('p')]), page([item('a')])], async (calls) => {
    await state.loadList();
    assert.equal(calls[0].url, '/conversations');
    const pending = state.setProject('p1');
    assert.deepEqual(state.conversations, []);
    assert.equal(state.projectId, 'p1');
    await pending;
    assert.equal(calls[1].url, '/conversations?project_id=p1');
    assert.deepEqual(
      state.conversations.map((entry) => entry.id),
      ['p'],
    );
    await state.setProject(null);
    assert.equal(calls[2].url, '/conversations');
  });
});

test('only the newest response is shown when the filter changes quickly', async () => {
  const { state } = await listState();
  let releaseOld;
  const old = new Promise((resolve) => {
    releaseOld = resolve;
  });
  await withFetch([() => old, page([item('new')])], async () => {
    const first = state.setProject('p1');
    const second = state.setProject('p2');
    await second;
    releaseOld(page([item('old')]));
    await first;
    assert.deepEqual(
      state.conversations.map((entry) => entry.id),
      ['new'],
    );
    assert.equal(state.listLoading, false);
  });
});

test('a failed load shows an error; 401 also ends the session', async () => {
  const { state, log } = await listState();
  await withFetch(
    [json({ detail: { code: 'history_unavailable' } }, 503), json({ detail: {} }, 401)],
    async () => {
      await state.loadList();
      assert.equal(state.listError, true);
      assert.deepEqual(log, []);
      await state.loadList();
      assert.deepEqual(log, ['expired']);
    },
  );
});

test('rename and delete go through the chat owner, then the list updates', async () => {
  const { state, log } = await listState({ projectId: 'p1' });
  await withFetch([page([item('a'), item('b')]), page([item('a'), item('b')])], async (calls) => {
    await state.loadList();
    assert.equal(await state.rename('a', 'New', 1), true);
    assert.deepEqual(log[0], ['rename', 'a', 'New', 1]);
    assert.equal(calls[1].url, '/conversations?project_id=p1');
    assert.equal(await state.remove('b'), true);
    assert.deepEqual(log[1], ['remove', 'b']);
    assert.deepEqual(
      state.conversations.map((entry) => entry.id),
      ['a'],
    );
  });
});

test('dispose stops requests and ignores late responses', async () => {
  const { state } = await listState();
  let release;
  const late = new Promise((resolve) => {
    release = resolve;
  });
  await withFetch([() => late], async (calls) => {
    const pending = state.loadList();
    state.dispose();
    release(page([item('late')]));
    await pending;
    assert.deepEqual(state.conversations, []);
    await state.loadList();
    await state.setProject('p1');
    assert.equal(calls.length, 1);
  });
});

test('History list shows project labels and the project filter in each locale', async (t) => {
  const server = await createServer({
    root: fileURLToPath(new URL('../', import.meta.url)),
    cacheDir: fileURLToPath(new URL('../dist/.conversation-list-test-cache', import.meta.url)),
    configFile: false,
    plugins: [svelte()],
    server: { middlewareMode: true, hmr: false },
    appType: 'custom',
  });
  try {
    const { render } = await server.ssrLoadModule('svelte/server');
    const { default: List } = await server.ssrLoadModule(
      '/src/lib/features/chat/ConversationList.svelte',
    );
    const { default: Filter } = await server.ssrLoadModule(
      '/src/lib/features/chat/ProjectFilterMenu.svelte',
    );
    const { initI18n, setLocale, i18n } = await server.ssrLoadModule('/src/lib/i18n/index.ts');
    await initI18n();
    const owner = {
      conversations: [
        item('general'),
        item('alpha', { id: 'p1', name: 'Alpha', archived: false }),
        item('old', { id: 'p2', name: 'Beta', archived: true }),
      ],
      listLoading: false,
      listError: false,
      listCursor: null,
      conversationId: null,
      loadList() {},
      rename() {},
      remove() {},
    };
    const projects = [
      { id: 'p1', name: 'Alpha', archived: false, code: 'ALP' },
      { id: 'p2', name: 'Beta', archived: true },
    ];
    const labels = (html) =>
      [...html.matchAll(/class="project-name[^"]*">([^<]*)</g)].map((match) => match[1]);

    for (const locale of ['vi-VN', 'en-US', 'ru-RU']) {
      await t.test(locale, async () => {
        await setLocale(locale);
        let current;
        i18n.subscribe((value) => {
          current = value;
        })();
        const text = (key, options) => current.t(key, options);
        for (const key of [
          'history.filter.label',
          'history.filter.all',
          'history.filter.menu',
          'history.projectArchived',
          'projectPage.tabs.conversations',
          'workspace.conversationMenu',
        ])
          assert.notEqual(text(key), key, `${locale} has ${key}`);

        // The sidebar list has no labels; the History view labels project rows only.
        assert.deepEqual(labels(render(List, { props: { state: owner, onselect() {} } }).body), []);
        const history = render(List, {
          props: { state: owner, onselect() {}, showProject: true },
        }).body;
        assert.deepEqual(labels(history), ['Alpha', 'Beta']);
        // Column headings and one Updated cell per row; a general row shows a dash.
        assert.match(history, /class="history-head[^"]*" aria-hidden="true"/);
        assert.ok(history.includes(text('history.columns.project')));
        assert.equal([...history.matchAll(/<time class="updated[^"]*" datetime=/g)].length, 3);
        assert.equal([...history.matchAll(/class="no-project[^"]*"/g)].length, 1);
        assert.doesNotMatch(
          render(List, { props: { state: owner, onselect() {} } }).body,
          /history-head|<time/,
        );
        assert.match(history, /class="project-label[^"]*archived/);
        assert.ok(history.includes(text('history.projectArchived', { name: 'Beta' })));

        const all = render(Filter, { props: { projects, selected: null, onchange() {} } }).body;
        assert.ok(all.includes(text('history.filter.label', { name: text('history.filter.all') })));
        assert.match(all, /aria-haspopup="menu"/);
        assert.match(all, /role="menu"/);
        assert.ok(all.includes(text('history.filter.prefix')));
        const options = [...all.matchAll(/role="menuitemradio" aria-checked="(true|false)"/g)];
        assert.deepEqual(
          options.map((match) => match[1]),
          ['true', 'false', 'false'],
        );
        assert.ok(all.includes('· ALP'));
        const alpha = render(Filter, { props: { projects, selected: 'p1', onchange() {} } }).body;
        assert.ok(alpha.includes(text('history.filter.label', { name: 'Alpha' })));
        assert.deepEqual(
          [...alpha.matchAll(/aria-checked="(true|false)"/g)].map((match) => match[1]),
          ['false', 'true', 'false'],
        );
      });
    }
  } finally {
    await server.close();
  }
});
