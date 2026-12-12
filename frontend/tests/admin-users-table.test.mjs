import assert from 'node:assert/strict';
import test from 'node:test';
import { fileURLToPath } from 'node:url';
import { createServer } from 'vite';
import { svelte } from '@sveltejs/vite-plugin-svelte';

// Admin → Users table: framed table, avatar with email under the name, "you" on the
// actor's row, role and status icons, and green "Online" text without a dot.

const account = (overrides = {}) => ({
  id: 'u1',
  email: 'nghia@example.test',
  display_name: 'nghia',
  system_role: 'user',
  is_active: true,
  created_at: '2026-10-05T08:00:00Z',
  ...overrides,
});

function adminState(users, presence = {}) {
  const noop = () => {};
  return {
    users,
    presence,
    presenceStale: false,
    presenceUpdatedAt: Date.parse('2026-12-12T10:00:00Z'),
    total: users.length,
    listLoading: false,
    listError: null,
    formOpen: false,
    busy: false,
    error: null,
    uncertain: false,
    sentEmail: '',
    created: null,
    lookupDone: false,
    found: null,
    fieldErrors: {},
    activityBusy: false,
    activityError: null,
    activityUncertainIds: [],
    editBusy: false,
    editError: null,
    loadUsers: async () => {},
    open: noop,
    close: noop,
    create: noop,
    lookup: noop,
    saveUser: noop,
    changeActivity: noop,
    invalidateActivity: noop,
  };
}

test('users table shows avatars, emails, role and status icons in each locale', async (t) => {
  const server = await createServer({
    root: fileURLToPath(new URL('../', import.meta.url)),
    cacheDir: fileURLToPath(new URL('../dist/.admin-users-table-test-cache', import.meta.url)),
    configFile: false,
    plugins: [svelte()],
    server: { middlewareMode: true, hmr: false },
    appType: 'custom',
  });
  try {
    const { render } = await server.ssrLoadModule('svelte/server');
    const { default: Panel } = await server.ssrLoadModule(
      '/src/lib/features/accounts/AccountsPanel.svelte',
    );
    const { initI18n, setLocale, i18n } = await server.ssrLoadModule('/src/lib/i18n/index.ts');
    await initI18n();
    const users = [
      account({
        id: 'admin',
        email: 'chief@example.test',
        display_name: 'Chief',
        system_role: 'admin',
      }),
      account(),
      account({ id: 'u5', email: 'locked@example.test', display_name: 'élan', is_active: false }),
    ];
    const presence = {
      admin: { is_online: true, last_active_at: '2026-12-12T10:00:00Z' },
      u1: { is_online: false, last_active_at: '2026-12-12T08:00:00Z' },
    };

    for (const locale of ['vi-VN', 'en-US', 'ru-RU']) {
      await t.test(locale, async () => {
        await setLocale(locale);
        let current;
        i18n.subscribe((value) => {
          current = value;
        })();
        const text = (key) => current.t(key);
        assert.notEqual(text('admin.you'), 'admin.you', `${locale} has admin.you`);
        const html = render(Panel, {
          props: { state: adminState(users, presence), actorUserId: 'admin', active: false },
        }).body;

        // Framed table; the email column is gone because the email sits under the name.
        assert.match(html, /class="table-scroll[^"]*"/);
        assert.doesNotMatch(html, new RegExp(`<th scope="col"[^>]*>${text('auth.email')}<`));
        assert.equal([...html.matchAll(/<th scope="col"/g)].length, 6);
        // Avatar initial, name and email in one cell; "you" only on the actor's row.
        assert.deepEqual(
          [...html.matchAll(/class="avatar[^"]*" aria-hidden="true">([^<]*)</g)].map((m) => m[1]),
          ['C', 'N', 'É'],
        );
        assert.deepEqual(
          [...html.matchAll(/class="user-email[^"]*">([^<]*)</g)].map((m) => m[1]),
          ['chief@example.test', 'nghia@example.test', 'locked@example.test'],
        );
        assert.equal([...html.matchAll(/class="you[^"]*"/g)].length, 1);
        assert.ok(html.includes(` (${text('admin.you')})`));
        // Role icons: one administrator shield, users get the person icon.
        assert.equal([...html.matchAll(/class="with-icon[^"]*admin-role/g)].length, 1);
        // Status icons and colours: two active, one locked; no presence dots remain.
        assert.equal([...html.matchAll(/class="with-icon status[^"]*active/g)].length, 2);
        assert.equal([...html.matchAll(/class="with-icon status[^"]*locked/g)].length, 1);
        assert.ok(html.includes(text('admin.locked')));
        // "Online" is marked for green text; the other rows show plain relative time.
        assert.equal([...html.matchAll(/class="presence[^"]*online/g)].length, 1);
        assert.ok(html.includes(text('admin.online')));
      });
    }
  } finally {
    await server.close();
  }
});
