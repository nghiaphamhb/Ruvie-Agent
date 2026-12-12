import assert from 'node:assert/strict';
import test from 'node:test';
import { fileURLToPath } from 'node:url';
import { createServer } from 'vite';
import { svelte } from '@sveltejs/vite-plugin-svelte';

// Projects list page: cards with code, description, member and document counts.

const project = (overrides = {}) => ({
  id: 'p1',
  code: 'ALPHA',
  name: 'Alpha project',
  archived: false,
  description: 'Shared files of the Alpha team.',
  member_count: 2,
  document_count: 5,
  ...overrides,
});

test('projects list renders card details in every locale', async (t) => {
  const server = await createServer({
    root: fileURLToPath(new URL('../', import.meta.url)),
    cacheDir: fileURLToPath(new URL('../dist/.projects-list-test-cache', import.meta.url)),
    configFile: false,
    plugins: [svelte()],
    server: { middlewareMode: true, hmr: false },
    appType: 'custom',
  });
  try {
    const { render } = await server.ssrLoadModule('svelte/server');
    const { default: View } = await server.ssrLoadModule(
      '/src/lib/features/projects/ProjectsView.svelte',
    );
    const { initI18n, setLocale, i18n } = await server.ssrLoadModule('/src/lib/i18n/index.ts');
    await initI18n();
    const base = { loading: false, error: null, onreload() {}, onselect() {} };
    const projects = [
      project(),
      project({ id: 'p2', code: 'OLD', name: 'Old work', archived: true, description: '' }),
      project({ id: 'p3', code: 'ONE', name: 'Solo', member_count: 1, document_count: 1 }),
    ];

    for (const locale of ['vi-VN', 'en-US', 'ru-RU']) {
      await t.test(locale, async (t) => {
        await setLocale(locale);
        let current;
        i18n.subscribe((value) => {
          current = value;
        })();
        const text = (key, options) => current.t(key, options);
        const escape = (value) => value.replace(/'/g, '&#39;').replace(/"/g, '&quot;');

        await t.test('cards show code, description, counts and archive badge', () => {
          const html = render(View, { props: { ...base, projects } }).body;
          assert.equal((html.match(/class="project-card/g) ?? []).length, 3);
          assert.ok(html.includes(escape(text('projects.list.count', { count: 3 }))));
          for (const value of ['ALPHA', 'OLD', 'ONE', 'Shared files of the Alpha team.']) {
            assert.ok(html.includes(value), value);
          }
          for (const [key, count] of [
            ['projects.list.members', 2],
            ['projects.list.documents', 5],
            ['projects.list.members', 1],
            ['projects.list.documents', 1],
          ]) {
            assert.ok(html.includes(escape(text(key, { count }))), `${key} ${count}`);
          }
          assert.ok(html.includes(text('projects.list.archived')));
          assert.ok(html.includes(text('projects.list.noDescription')));
          assert.match(html, /class="project-card[^"]*archived/);
          assert.match(html, /aria-hidden="true"[^>]*>AP</);
          assert.ok(html.includes(`aria-label="${escape(text('common.reload'))}"`));
          assert.ok(html.includes(`placeholder="${escape(text('projects.list.search'))}"`));
        });

        await t.test('empty, loading and error states show no cards or search', () => {
          for (const props of [
            { projects: [] },
            { projects: [], loading: true },
            { projects: [], error: { key: 'upload.errors.projects' } },
          ]) {
            const html = render(View, { props: { ...base, ...props } }).body;
            assert.doesNotMatch(html, /class="project-card/);
            assert.doesNotMatch(html, /type="search"/);
          }
        });
      });
    }
  } finally {
    await server.close();
  }
});
