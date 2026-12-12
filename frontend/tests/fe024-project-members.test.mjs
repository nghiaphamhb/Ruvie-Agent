import assert from 'node:assert/strict';
import test from 'node:test';
import { fileURLToPath } from 'node:url';
import { createServer } from 'vite';
import { svelte } from '@sveltejs/vite-plugin-svelte';
import { loadState, json } from './state-loader.mjs';
import {
  addProjectMember,
  isAdminProjectMember,
  listAdminProjectMembers,
  removeProjectMember,
} from '../src/lib/features/projects/admin-projects-api.ts';

// FE024-005b: administrators add and remove project members.

const member = (overrides = {}) => ({
  id: 'u1',
  display_name: 'An',
  email: 'an@example.test',
  is_active: true,
  added_at: '2026-12-09T08:00:00Z',
  ...overrides,
});
const account = (overrides = {}) => ({
  id: 'u2',
  display_name: 'Binh',
  email: 'binh@example.test',
  system_role: 'user',
  is_active: true,
  created_at: '2026-12-01T08:00:00Z',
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

test('member validator and API follow the admin contract', async () => {
  assert.equal(isAdminProjectMember(member()), true);
  for (const bad of [
    member({ id: '' }),
    member({ email: null }),
    member({ is_active: 'yes' }),
    member({ added_at: 'x' }),
  ]) {
    assert.equal(isAdminProjectMember(bad), false, JSON.stringify(bad));
  }
  await withFetch(
    (url, options) => {
      if (options.method === 'DELETE') return new Response(null, { status: 204 });
      if (options.method === 'POST') return json(member({ id: 'u2' }), 201);
      return json({ items: [member()] });
    },
    async (calls) => {
      assert.deepEqual(await listAdminProjectMembers('p1'), [member()]);
      assert.equal((await addProjectMember('p1', 'u2', 'csrf')).id, 'u2');
      await removeProjectMember('p1', 'a/b', 'csrf');
      assert.deepEqual(
        calls.map((call) => [call.options.method, call.url]),
        [
          [undefined, '/admin/projects/p1/members'],
          ['POST', '/admin/projects/p1/members'],
          ['DELETE', '/admin/projects/p1/members/a%2Fb'],
        ],
      );
      assert.deepEqual(JSON.parse(calls[1].options.body), { user_id: 'u2' });
      for (const call of calls.slice(1)) assert.equal(call.options.headers['X-CSRF-Token'], 'csrf');
      assert.equal(calls[2].options.body, undefined);
    },
  );
});

test('member state lists, searches, adds and removes', async () => {
  const mod = await loadState('../src/lib/features/projects/project-members-admin-state.svelte.ts');
  assert.ok(mod, 'Admin members must have a state owner');
  let stored = [member()];
  await withFetch(
    (url, options) => {
      if (url.startsWith('/admin/users/list'))
        return json({ users: [account()], total: 1, page: 1, page_size: 10 });
      if (options.method === 'POST') {
        stored = [...stored, member({ id: 'u2', display_name: 'Binh' })];
        return json(stored[1], 201);
      }
      if (options.method === 'DELETE') {
        stored = stored.filter((item) => !url.endsWith('/' + item.id));
        return new Response(null, { status: 204 });
      }
      return json({ items: stored });
    },
    async (calls) => {
      let changed = 0;
      const state = mod.createProjectMembersAdminState({
        projectId: 'p1',
        csrfToken: 'csrf',
        onexpired: () => assert.fail('no 401'),
        onforbidden: () => assert.fail('no 403'),
        onunavailable: () => assert.fail('no 404'),
        onchanged: () => changed++,
      });
      await state.reload();
      assert.deepEqual(
        state.members.map((item) => item.id),
        ['u1'],
      );
      const found = await state.search(' bin ');
      assert.equal(found.ok, true);
      assert.equal(found.accounts[0].id, 'u2');
      const params = new URL(
        calls.find((call) => call.url.startsWith('/admin/users/list')).url,
        'https://app.test',
      ).searchParams;
      assert.equal(params.get('q'), 'bin');
      assert.equal(params.get('page_size'), '10');

      assert.deepEqual(await state.add('u2'), { ok: true });
      assert.deepEqual(
        state.members.map((item) => item.id),
        ['u1', 'u2'],
      );
      assert.deepEqual(await state.remove('u1'), { ok: true });
      assert.deepEqual(
        state.members.map((item) => item.id),
        ['u2'],
      );
      assert.equal(changed, 2);
      assert.equal(state.busy, null);
    },
  );
});

test('member state routes failures', async () => {
  const mod = await loadState('../src/lib/features/projects/project-members-admin-state.svelte.ts');
  const run = async (response, action) => {
    const events = { expired: 0, forbidden: 0, unavailable: 0, changed: 0 };
    let result;
    await withFetch(response, async () => {
      const state = mod.createProjectMembersAdminState({
        projectId: 'p1',
        csrfToken: 'csrf',
        onexpired: () => events.expired++,
        onforbidden: () => events.forbidden++,
        onunavailable: () => events.unavailable++,
        onchanged: () => events.changed++,
      });
      result = await action(state);
    });
    return { events, result };
  };

  let outcome = await run(
    () => json({ detail: { code: 'project_archived' } }, 409),
    (state) => state.add('u2'),
  );
  assert.deepEqual(outcome.result, { ok: false, code: 'project_archived' });
  assert.deepEqual(outcome.events, { expired: 0, forbidden: 0, unavailable: 0, changed: 0 });

  outcome = await run(
    () => json({ detail: { code: 'account_not_found' } }, 404),
    (state) => state.add('ghost'),
  );
  assert.equal(outcome.result.code, 'account_not_found');
  assert.equal(outcome.events.unavailable, 0, 'a missing account is not a missing project');

  outcome = await run(
    () => json({ detail: { code: 'project_not_found' } }, 404),
    (state) => state.remove('u1'),
  );
  assert.equal(outcome.events.unavailable, 1);

  outcome = await run(
    () => json({ detail: { code: 'admin_required' } }, 403),
    (state) => state.search('a'),
  );
  assert.deepEqual(outcome.result, { ok: false, code: 'admin_required' });
  assert.equal(outcome.events.forbidden, 1);

  outcome = await run(
    () => json({ detail: { code: 'authentication_required' } }, 401),
    (state) => state.reload().then(() => state),
  );
  assert.equal(outcome.events.expired, 1);
});

test('members tab offers add and remove only to an administrator', async (t) => {
  const server = await createServer({
    root: fileURLToPath(new URL('../', import.meta.url)),
    cacheDir: fileURLToPath(new URL('../dist/.project-members-test-cache', import.meta.url)),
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

    const overview = (archived = false) => ({
      id: 'p1',
      code: 'alpha',
      name: 'Alpha project',
      archived,
      description: '',
      member_count: 2,
      documents: { pending: 0, running: 0, ready: 0, failed: 0 },
    });
    const page = (archived = false) => ({
      projectId: 'p1',
      overview: overview(archived),
      members: [{ id: 'u1', display_name: 'An' }],
      latest: [],
      loading: false,
      loaded: true,
      error: null,
      reload() {},
      dispose() {},
    });
    const membersAdmin = {
      members: [member(), member({ id: 'u3', display_name: 'Cuong', is_active: false })],
      loaded: true,
      loading: false,
      error: null,
      busy: null,
      reload() {
        assert.fail('SSR must not trigger a request');
      },
      search: async () => ({ ok: true, accounts: [] }),
      add: async () => ({ ok: true }),
      remove: async () => ({ ok: true }),
    };
    const base = {
      documents: { error: null },
      initialTab: 'members',
      onback() {},
      onunavailable() {},
    };

    for (const locale of ['vi-VN', 'en-US', 'ru-RU']) {
      await t.test(locale, async () => {
        await setLocale(locale);
        let current;
        i18n.subscribe((value) => {
          current = value;
        })();
        const text = (key, values) => current.t(key, values);

        const admin = render(Page, {
          props: { ...base, page: page(), canAdmin: true, membersAdmin },
        }).body;
        const headers = [...admin.matchAll(/<th\b[^>]*scope="col"[^>]*>([\s\S]*?)<\/th>/g)].map(
          (match) => match[1].replace(/<[^>]*>/g, '').trim(),
        );
        assert.deepEqual(headers, [
          text('projectPage.members.name'),
          text('adminProjects.members.account'),
          text('adminProjects.members.addedAt'),
          text('adminProjects.columns.actions'),
        ]);
        assert.match(admin, /<span class="user-email[^"]*">an@example.test<\/span>/);
        const removeButtons = [
          ...admin.matchAll(/<button[^>]*class="icon-action danger[^"]*"[^>]*>[\s\S]*?<\/button>/g),
        ];
        assert.equal(removeButtons.length, membersAdmin.members.length);
        for (const [index, [button]] of removeButtons.entries()) {
          assert.ok(
            button.includes(
              `aria-label="${text('adminProjects.members.removeNamed', { name: membersAdmin.members[index].display_name })}"`,
            ),
          );
          assert.ok(button.includes(`title="${text('adminProjects.members.remove')}"`));
          assert.match(button, /<svg\b/);
          assert.equal(button.replace(/<[^>]*>/g, '').trim(), '');
        }
        assert.ok(admin.includes(text('adminProjects.members.inactive')));
        assert.ok(
          admin.includes(
            `aria-label="${text('adminProjects.members.removeNamed', { name: 'An' })}"`,
          ),
        );
        assert.match(admin, /<button[^>]*class="add[^"]*"[^>]*>/);
        assert.doesNotMatch(admin, /<button[^>]*class="add[^"]*"[^>]*disabled/);

        const archived = render(Page, {
          props: { ...base, page: page(true), canAdmin: true, membersAdmin },
        }).body;
        assert.match(archived, /<button[^>]*class="add[^"]*"[^>]*disabled/);
        assert.ok(archived.includes(text('adminProjects.members.archivedHint')));

        const reader = render(Page, { props: { ...base, page: page() } }).body;
        assert.ok(!reader.includes(text('adminProjects.members.addTitle')));
        assert.ok(!reader.includes(text('adminProjects.members.remove')));
        assert.ok(reader.includes('An'));
      });
    }
  } finally {
    await server.close();
  }
});
