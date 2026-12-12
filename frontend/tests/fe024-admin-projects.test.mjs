import assert from 'node:assert/strict';
import test from 'node:test';
import { fileURLToPath } from 'node:url';
import { createServer } from 'vite';
import { svelte } from '@sveltejs/vite-plugin-svelte';
import { loadState, json } from './state-loader.mjs';
import {
  AdminProjectsApiError,
  archiveProject,
  createProject,
  isAdminProject,
  listAdminProjects,
  purgeProject,
  restoreProject,
  updateProject,
} from '../src/lib/features/projects/admin-projects-api.ts';

// FE024-005a: Admin → Projects API, state, table and dialogs.

const project = (overrides = {}) => ({
  id: 'p1',
  code: 'alpha',
  name: 'Alpha project',
  description: '',
  archived_at: null,
  member_count: 2,
  document_count: 3,
  created_at: '2026-12-01T08:00:00Z',
  ...overrides,
});
const archived = (overrides = {}) =>
  project({
    id: 'p2',
    code: 'old',
    name: 'Old project',
    description: 'Retired work',
    archived_at: '2026-12-05T08:00:00Z',
    ...overrides,
  });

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

test('admin project validator accepts only the documented shape', () => {
  assert.equal(isAdminProject(project()), true);
  assert.equal(isAdminProject(archived()), true);
  for (const bad of [
    project({ id: '' }),
    project({ code: ' ' }),
    project({ name: '' }),
    project({ description: null }),
    project({ archived_at: 'not-a-date' }),
    project({ member_count: -1 }),
    project({ document_count: 1.5 }),
    project({ created_at: null }),
  ]) {
    assert.equal(isAdminProject(bad), false, JSON.stringify(bad));
  }
});

test('admin project API sends the documented requests', async () => {
  await withFetch(
    (url, options) => {
      if (url.startsWith('/admin/projects?')) return json({ items: [project()], next_cursor: 'n' });
      if (options.method === 'POST' && url === '/admin/projects') return json(project(), 201);
      if (url.endsWith('/purge')) return new Response(null, { status: 202 });
      return json(project());
    },
    async (calls) => {
      const page = await listAdminProjects({ query: ' Al ', state: 'archived', cursor: 'c1' });
      assert.deepEqual(page, { items: [project()], next_cursor: 'n' });
      const params = new URL(calls[0].url, 'https://app.test').searchParams;
      assert.equal(params.get('query'), 'Al');
      assert.equal(params.get('state'), 'archived');
      assert.equal(params.get('cursor'), 'c1');
      assert.equal(params.get('limit'), '20');
      assert.equal(calls[0].options.cache, 'no-store');
      assert.equal(calls[0].options.method, undefined);

      await createProject({ code: 'alpha', name: 'Alpha', description: '' }, 'csrf');
      await updateProject('a/b', { name: 'New', description: 'D' }, 'csrf');
      await archiveProject('p1', 'csrf');
      await restoreProject('p1', 'csrf');
      await purgeProject('p1', 'alpha', 'csrf');
      const writes = calls.slice(1);
      assert.deepEqual(
        writes.map((call) => [call.options.method, call.url]),
        [
          ['POST', '/admin/projects'],
          ['PATCH', '/admin/projects/a%2Fb'],
          ['POST', '/admin/projects/p1/archive'],
          ['POST', '/admin/projects/p1/restore'],
          ['POST', '/admin/projects/p1/purge'],
        ],
      );
      for (const call of writes) {
        assert.equal(call.options.headers['X-CSRF-Token'], 'csrf');
        assert.equal(call.options.credentials, 'same-origin');
      }
      assert.deepEqual(JSON.parse(writes[0].options.body), {
        code: 'alpha',
        name: 'Alpha',
        description: '',
      });
      assert.deepEqual(JSON.parse(writes[1].options.body), { name: 'New', description: 'D' });
      assert.equal(writes[2].options.body, undefined);
      assert.deepEqual(JSON.parse(writes[4].options.body), { confirm_code: 'alpha' });
    },
  );
});

test('admin project API keeps only allowlisted error codes', async () => {
  await withFetch(
    (url) => {
      if (url.includes('taken')) return json({ detail: { code: 'project_code_taken' } }, 409);
      if (url.includes('secret'))
        return json({ detail: { code: 'sql_error: SELECT * FROM users' } }, 500);
      if (url.includes('broken')) return json({ items: [project({ id: '' })], next_cursor: null });
      return new Response('not json', { status: 502 });
    },
    async () => {
      await assert.rejects(
        archiveProject('taken', 'csrf'),
        (error) =>
          error instanceof AdminProjectsApiError &&
          error.code === 'project_code_taken' &&
          error.status === 409,
      );
      await assert.rejects(
        archiveProject('secret', 'csrf'),
        (error) => error.code === 'unknown' && error.status === 500,
      );
      await assert.rejects(
        archiveProject('other', 'csrf'),
        (error) => error.code === 'unknown' && error.status === 502,
      );
      await assert.rejects(
        listAdminProjects({ query: 'broken' }),
        (error) => error instanceof AdminProjectsApiError && error.code === 'unknown',
      );
    },
  );
});

test('admin projects state lists, filters and applies lifecycle actions', async () => {
  const mod = await loadState('../src/lib/features/projects/admin-projects-state.svelte.ts');
  assert.ok(mod, 'Admin → Projects must have a state owner');
  const pages = {
    first: { items: [project(), archived()], next_cursor: 'c1' },
    second: {
      items: [archived(), project({ id: 'p3', code: 'gamma', name: 'Gamma' })],
      next_cursor: null,
    },
  };
  await withFetch(
    (url, options) => {
      const path = url.split('?')[0];
      if (path === '/admin/projects' && !options.method)
        return json(url.includes('cursor=c1') ? pages.second : pages.first);
      if (path.endsWith('/archive')) return json(project({ archived_at: '2026-12-09T00:00:00Z' }));
      if (path.endsWith('/restore')) return json(archived({ archived_at: null }));
      if (path.endsWith('/purge')) return new Response(null, { status: 202 });
      if (options.method === 'PATCH') return json(project({ name: 'Renamed' }));
      return json({}, 500);
    },
    async (calls) => {
      let changed = 0;
      const state = mod.createAdminProjectsState({
        csrfToken: 'csrf',
        onexpired: () => assert.fail('no 401'),
        onforbidden: () => assert.fail('no 403'),
        onchanged: () => changed++,
      });
      await state.reload();
      assert.equal(state.loaded, true);
      assert.deepEqual(
        state.items.map((item) => item.id),
        ['p1', 'p2'],
      );
      await state.loadMore();
      assert.deepEqual(
        state.items.map((item) => item.id),
        ['p1', 'p2', 'p3'],
        'a repeated row from the next page is not duplicated',
      );
      assert.equal(state.nextCursor, null);

      assert.equal((await state.update('p1', { name: 'Renamed', description: '' })).ok, true);
      assert.equal(state.items[0].name, 'Renamed');
      assert.equal((await state.restore('p2')).ok, true);
      assert.equal(state.items.find((item) => item.id === 'p2').archived_at, null);
      assert.equal((await state.purge('p3', 'gamma')).ok, true);
      assert.equal(
        state.items.some((item) => item.id === 'p3'),
        false,
      );
      assert.equal(changed, 3);

      // With the Active filter an archived project leaves the table.
      state.setFilter('active');
      await new Promise((resolve) => setTimeout(resolve, 0));
      const filtered = calls.filter((call) => call.url.includes('state=active'));
      assert.equal(filtered.length, 1);
      await new Promise((resolve) => setTimeout(resolve, 0));
      assert.equal((await state.archive('p1')).ok, true);
      assert.equal(
        state.items.some((item) => item.id === 'p1'),
        false,
      );
      assert.equal(changed, 4);
    },
  );
});

test('admin projects state routes failures without changing rows', async () => {
  const mod = await loadState('../src/lib/features/projects/admin-projects-state.svelte.ts');
  const make = (handler) => {
    const events = { expired: 0, forbidden: 0, changed: 0 };
    return withFetch(handler, async () => {
      const state = mod.createAdminProjectsState({
        csrfToken: 'csrf',
        onexpired: () => events.expired++,
        onforbidden: () => events.forbidden++,
        onchanged: () => events.changed++,
      });
      state.items = [project(), archived()];
      state.loaded = true;
      events.state = state;
    }).then(() => events);
  };

  let events = await make(() => json({ detail: { code: 'project_name_taken' } }, 409));
  let state = events.state;
  await withFetch(
    () => json({ detail: { code: 'project_name_taken' } }, 409),
    async () => {
      assert.deepEqual(await state.update('p1', { name: 'Taken', description: '' }), {
        ok: false,
        code: 'project_name_taken',
      });
    },
  );
  assert.equal(state.items[0].name, 'Alpha project');
  assert.equal(events.changed, 0);

  await withFetch(
    () => json({ detail: { code: 'project_not_found' } }, 404),
    async () => {
      const result = await state.archive('p2');
      assert.equal(result.code, 'project_not_found');
    },
  );
  assert.deepEqual(
    state.items.map((item) => item.id),
    ['p1'],
    'a project that is gone is removed from the table',
  );

  await withFetch(
    () => json({ detail: { code: 'admin_required' } }, 403),
    async () => {
      assert.equal((await state.archive('p1')).code, 'admin_required');
    },
  );
  assert.equal(events.forbidden, 1);

  await withFetch(
    () => json({ detail: { code: 'authentication_required' } }, 401),
    async () => {
      await state.archive('p1');
    },
  );
  assert.equal(events.expired, 1);

  // A second write waits for the first: only one request is in flight.
  events = await make(() => json(project()));
  state = events.state;
  let release;
  await withFetch(
    () =>
      new Promise((resolve) => {
        release = () => resolve(json(project({ archived_at: '2026-12-09T00:00:00Z' })));
      }),
    async (calls) => {
      const first = state.archive('p1');
      assert.equal(state.busy, 'p1');
      assert.equal((await state.restore('p2')).ok, false);
      release();
      assert.equal((await first).ok, true);
      assert.equal(calls.length, 1);
      assert.equal(state.busy, null);
    },
  );
});

test('admin projects UI renders the table, actions and dialogs', async (t) => {
  const server = await createServer({
    root: fileURLToPath(new URL('../', import.meta.url)),
    cacheDir: fileURLToPath(new URL('../dist/.admin-projects-test-cache', import.meta.url)),
    configFile: false,
    plugins: [svelte()],
    server: { middlewareMode: true, hmr: false },
    appType: 'custom',
  });
  try {
    const { render } = await server.ssrLoadModule('svelte/server');
    const load = async (name) =>
      (await server.ssrLoadModule(`/src/lib/features/projects/${name}.svelte`)).default;
    const Panel = await load('AdminProjectsPanel');
    const Form = await load('ProjectFormDialog');
    const Confirm = await load('ProjectConfirmDialog');
    const { initI18n, setLocale, i18n } = await server.ssrLoadModule('/src/lib/i18n/index.ts');
    await initI18n();

    const panelState = (overrides = {}) => ({
      items: [project(), archived()],
      query: '',
      filter: 'all',
      nextCursor: null,
      loaded: true,
      loading: false,
      loadingMore: false,
      error: null,
      busy: null,
      reload() {
        assert.fail('SSR must not trigger a request');
      },
      ...overrides,
    });

    for (const locale of ['vi-VN', 'en-US', 'ru-RU']) {
      await t.test(locale, async (t) => {
        await setLocale(locale);
        let current;
        i18n.subscribe((value) => {
          current = value;
        })();
        const text = (key, values) => current.t(key, values);

        await t.test('table lists projects with actions by state', () => {
          const html = render(Panel, { props: { admin: panelState(), onopen() {} } }).body;
          // The Status filter menu is a hidden popover inside its header; leave it out of the name.
          const headerText = (source) =>
            [...source.matchAll(/<th\b[^>]*scope="col"[^>]*>([\s\S]*?)<\/th>/g)].map((match) =>
              match[1]
                .replace(/<div[^>]*role="menu"[\s\S]*?<\/div>/g, '')
                .replace(/<[^>]*>/g, '')
                .trim(),
            );
          const headers = headerText(html);
          assert.deepEqual(headers, [
            text('adminProjects.columns.name'),
            text('adminProjects.columns.code'),
            text('adminProjects.columns.members'),
            text('adminProjects.columns.documents'),
            text('adminProjects.columns.status'),
            text('adminProjects.columns.createdAt'),
            text('adminProjects.columns.actions'),
          ]);
          const rows = [...html.matchAll(/<tr\b[^>]*>([\s\S]*?)<\/tr>/g)].slice(1);
          assert.equal(rows.length, 2);
          const [activeRow, archivedRow] = rows.map((match) => match[1]);
          const label = (key, name) => `aria-label="${text(key, { name })}"`;
          assert.ok(
            activeRow.includes(label('adminProjects.actions.archiveNamed', 'Alpha project')),
          );
          assert.ok(
            !activeRow.includes(label('adminProjects.actions.purgeNamed', 'Alpha project')),
          );
          assert.ok(activeRow.includes(text('adminProjects.active')));
          assert.ok(
            archivedRow.includes(label('adminProjects.actions.restoreNamed', 'Old project')),
          );
          assert.ok(archivedRow.includes(label('adminProjects.actions.purgeNamed', 'Old project')));
          assert.ok(
            !archivedRow.includes(label('adminProjects.actions.archiveNamed', 'Old project')),
          );
          assert.ok(archivedRow.includes(text('adminProjects.archived')));
          // Framed table; name cell with an initials mark and a description line below.
          assert.match(html, /class="table-wrap[^"]*"/);
          assert.deepEqual(
            [...html.matchAll(/class="mark[^"]*" aria-hidden="true">([^<]*)</g)].map((m) => m[1]),
            ['AP', 'OP'],
          );
          // Only the table rows: the dialogs have their own description elements.
          const descriptions = [
            ...(activeRow + archivedRow).matchAll(/class="description([^"]*)"[^>]*>([^<]*)</g),
          ].map((m) => [m[2].trim(), /\bnone\b/.test(m[1])]);
          assert.deepEqual(descriptions, [
            [text('projects.list.noDescription'), true],
            ['Retired work', false],
          ]);
          // The code is a badge holding only the code, so rows can be found by it.
          assert.match(activeRow, /<span class="code[^"]*">alpha<\/span>/);
          // Counts and status carry icons; the archived status is not the green one.
          assert.equal([...activeRow.matchAll(/class="with-icon/g)].length, 3);
          assert.match(activeRow, /class="with-icon status[^"]*"/);
          assert.match(archivedRow, /class="with-icon status[^"]*archived/);
          // Row actions are icon buttons without visible text; the danger one is marked.
          for (const row of [activeRow, archivedRow]) {
            for (const key of [
              'adminProjects.actions.edit',
              'adminProjects.actions.archive',
              'adminProjects.actions.restore',
              'adminProjects.actions.purge',
            ])
              assert.doesNotMatch(row, new RegExp(`>${text(key)}<`));
          }
          assert.equal([...activeRow.matchAll(/class="icon-action/g)].length, 2);
          assert.equal([...archivedRow.matchAll(/class="icon-action/g)].length, 3);
          assert.match(archivedRow, /class="icon-action restore/);
          assert.match(archivedRow, /class="icon-action danger/);
          assert.ok(html.includes(text('adminProjects.createTitle')));
          assert.ok(html.includes(text('adminProjects.search')));
          // Status filter is a column header menu, not a select.
          assert.doesNotMatch(html, /<select\b/);
          assert.match(html, /<button[^>]*class="column-filter[^"]*"[^>]*aria-haspopup="menu"/);
          const items = [
            ...html.matchAll(/role="menuitemradio"[^>]*aria-checked="(true|false)"[^>]*>([^<]*)/g),
          ].map((match) => [match[2].trim(), match[1]]);
          assert.deepEqual(items, [
            [text('adminProjects.filter.all'), 'true'],
            [text('adminProjects.filter.active'), 'false'],
            [text('adminProjects.filter.archived'), 'false'],
          ]);
          const filtered = render(Panel, {
            props: { admin: panelState({ filter: 'archived' }), onopen() {} },
          }).body;
          assert.equal(headerText(filtered)[4], text('adminProjects.filter.archived'));
        });

        await t.test('empty, no-match, error and more states', () => {
          const empty = render(Panel, {
            props: { admin: panelState({ items: [] }), onopen() {} },
          }).body;
          assert.ok(empty.includes(text('adminProjects.empty')));
          const none = render(Panel, {
            props: { admin: panelState({ items: [], query: 'zzz' }), onopen() {} },
          }).body;
          assert.ok(none.includes(text('adminProjects.noMatches')));
          // A status filter with no result keeps the table header and its filter menu.
          const noArchived = render(Panel, {
            props: { admin: panelState({ items: [], filter: 'archived' }), onopen() {} },
          }).body;
          assert.ok(noArchived.includes(text('adminProjects.noMatches')));
          assert.ok(!noArchived.includes(text('adminProjects.empty')));
          assert.match(noArchived, /class="column-filter/);
          const failed = render(Panel, {
            props: { admin: panelState({ items: [], error: 'load_failed' }), onopen() {} },
          }).body;
          assert.match(failed, /role="alert"/);
          assert.ok(failed.includes(text('adminProjects.loadFailed')));
          const more = render(Panel, {
            props: { admin: panelState({ nextCursor: 'c1' }), onopen() {} },
          }).body;
          assert.ok(more.includes(text('adminProjects.loadMore')));
        });

        await t.test('the form locks the code when editing', () => {
          const create = render(Form, {
            props: { open: false, onsubmit: async () => ({ ok: true }), onclose() {} },
          }).body;
          assert.ok(create.includes(text('adminProjects.createTitle')));
          assert.ok(create.includes(text('adminProjects.codeHelp')));
          assert.doesNotMatch(create, /readonly/);
          const edit = render(Form, {
            props: {
              open: false,
              project: project(),
              onsubmit: async () => ({ ok: true }),
              onclose() {},
            },
          }).body;
          assert.ok(edit.includes(text('adminProjects.editTitle')));
          assert.ok(edit.includes(text('adminProjects.codeLocked')));
          assert.match(edit, /<input[^>]*readonly/);
        });

        await t.test('each label holds only its field name; help is a description', () => {
          const html = render(Form, {
            props: { open: false, onsubmit: async () => ({ ok: true }), onclose() {} },
          }).body;
          const labels = Object.fromEntries(
            [...html.matchAll(/<label[^>]*for="([^"]+)"[^>]*>([\s\S]*?)<\/label>/g)].map((m) => [
              m[1],
              m[2].replace(/<[^>]*>/g, '').trim(),
            ]),
          );
          assert.deepEqual(labels, {
            'project-code': text('adminProjects.fields.code'),
            'project-name': text('adminProjects.fields.name'),
            'project-description': text('adminProjects.fields.description'),
          });
          for (const id of Object.keys(labels)) assert.match(html, new RegExp(`id="${id}"`));
          // The help text stays linked to the code input as its description.
          assert.match(
            html,
            /<input[^>]*id="project-code"[^>]*aria-describedby="project-code-help[^"]*"/,
          );
          assert.match(html, /<small id="project-code-help"/);
        });

        await t.test('purge confirmation starts disabled and asks for the code', () => {
          const html = render(Confirm, {
            props: {
              open: false,
              title: text('adminProjects.purgeTitle'),
              description: text('adminProjects.purgeDescription', { name: 'Old project' }),
              confirmLabel: text('adminProjects.actions.purge'),
              danger: true,
              requiredText: 'old',
              onconfirm: async () => ({ ok: true }),
              onclose() {},
            },
          }).body;
          assert.ok(html.includes(text('adminProjects.typeCode', { code: 'old' })));
          assert.match(html, /<button[^>]*type="submit"[^>]*disabled/);
          const archive = render(Confirm, {
            props: {
              open: false,
              title: text('adminProjects.archiveTitle'),
              description: 'x',
              confirmLabel: text('adminProjects.actions.archive'),
              onconfirm: async () => ({ ok: true }),
              onclose() {},
            },
          }).body;
          assert.doesNotMatch(archive, /<button[^>]*type="submit"[^>]*disabled/);
          assert.doesNotMatch(archive, /<input/);
          // Archive confirms with the filled primary button; purge keeps the red danger one.
          const submitClass = (source) =>
            source.match(/<button type="submit"[^>]*class="([^"]*)"/)?.[1].split(/\s+/) ?? [];
          assert.ok(submitClass(archive).includes('primary'));
          assert.ok(!submitClass(archive).includes('danger'));
          assert.ok(submitClass(html).includes('danger'));
          assert.ok(!submitClass(html).includes('primary'));
        });
      });
    }
  } finally {
    await server.close();
  }
});
