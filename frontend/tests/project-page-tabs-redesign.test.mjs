import assert from 'node:assert/strict';
import test from 'node:test';
import { readFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import { createServer } from 'vite';
import { svelte } from '@sveltejs/vite-plugin-svelte';

const locales = ['en-US', 'ru-RU', 'vi-VN'];
const plain = (html) => html.replace(/<[^>]*>/g, '').trim();
const escape = (text) =>
  String(text)
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;');
const rowsOf = (html) =>
  [
    ...(html.match(/<tbody\b[^>]*>[\s\S]*?<\/tbody>/)?.[0] ?? '').matchAll(
      /<tr\b[^>]*>[\s\S]*?<\/tr>/g,
    ),
  ].map(([row]) => row);
const members = [
  {
    id: 'u1',
    display_name: 'Élan',
    email: 'elan@example.test',
    is_active: true,
    added_at: '2026-12-01T10:00:00Z',
  },
  {
    id: 'u2',
    display_name: 'Binh',
    email: 'binh@example.test',
    is_active: false,
    added_at: '2026-12-02T10:00:00Z',
  },
];
const library = {
  type: 'project',
  project: { id: 'p1', code: 'alpha', name: 'Alpha', archived: false },
};
const document = (id, mime_type, uploader) => ({
  document_id: id,
  title: `Guide ${id}`,
  original_filename: id,
  mime_type,
  size_bytes: 10,
  status: 'ready',
  uploaded_at: '2026-12-01T10:00:00Z',
  uploader,
  error_code: null,
  library,
});
const items = [
  document('pdf', 'application/pdf', { id: 'u1', display_name: 'Élan' }),
  document('txt', 'text/plain', null),
];
const page = (overrides = {}) => ({
  projectId: 'p1',
  overview: {
    ...library.project,
    description: '',
    member_count: 2,
    documents: { ready: 2, pending: 0, running: 0, failed: 0 },
  },
  members,
  latest: items,
  loaded: true,
  loading: false,
  error: null,
  reload() {
    assert.fail('SSR must not fetch');
  },
  dispose() {},
  ...overrides,
});
const admin = {
  members,
  loaded: true,
  loading: false,
  error: null,
  busy: null,
  reload() {
    assert.fail('SSR must not fetch');
  },
  search() {},
  add() {},
  remove() {},
};

test('project page tab redesign preserves document, conversation and member contracts', async (t) => {
  const server = await createServer({
    root: fileURLToPath(new URL('../', import.meta.url)),
    cacheDir: fileURLToPath(new URL('../dist/.project-tabs-redesign-cache', import.meta.url)),
    configFile: false,
    plugins: [svelte()],
    server: { middlewareMode: true, hmr: false, ws: false },
    appType: 'custom',
  });
  try {
    const { render } = await server.ssrLoadModule('svelte/server');
    const { default: Page } = await server.ssrLoadModule(
      '/src/lib/features/projects/ProjectPage.svelte',
    );
    const { default: Table } = await server.ssrLoadModule(
      '/src/lib/features/documents/DocumentsTable.svelte',
    );
    const { initI18n, setLocale, i18n } = await server.ssrLoadModule('/src/lib/i18n/index.ts');
    await initI18n();
    const show = (props = {}) =>
      render(Page, {
        props: {
          page: page(),
          documents: { error: null },
          currentUserId: 'u2',
          onback() {},
          onunavailable() {},
          ...props,
        },
      }).body;
    for (const locale of locales) {
      await t.test(locale, async (t) => {
        await setLocale(locale);
        let current;
        i18n.subscribe((value) => {
          current = value;
        })();
        const text = (key, options) => current.t(key, options);
        await t.test(
          'overview uses a compact document preview with formats, uploaders and an all-documents action',
          () => {
            const html = show();
            assert.match(
              html,
              /<div class="latest[^"]*">[\s\S]*?<div class="frame[^"]*\bcompact\b[^"]*">/,
            );
            assert.doesNotMatch(html, /class="footer\b/);
            assert.ok(!html.includes(escape(text('documents.shownCount', { count: 2 }))));
            for (const format of ['PDF', 'TXT'])
              assert.match(html, new RegExp(`<span class="format[^"]*">${format}</span>`));
            const rows = rowsOf(html);
            assert.equal(rows.length, 2);
            assert.ok(rows[0].includes('Élan'));
            assert.ok(rows[1].includes(escape(text('documents.uploaderUnavailable'))));
            const action = html.match(
              /<button class="secondary all-documents[^"]*"[^>]*>[\s\S]*?<\/button>/,
            )?.[0];
            assert.ok(action);
            assert.equal(plain(action), escape(text('projectPage.allDocuments')));
            const empty = show({ page: page({ latest: [] }) });
            assert.doesNotMatch(empty, /all-documents|<table\b/);
            assert.ok(empty.includes(escape(text('projectPage.noDocuments'))));
          },
        );
        await t.test(
          'DocumentsTable keeps its footer by default and hides it only for compact previews',
          () => {
            const props = {
              items,
              loaded: true,
              loading: false,
              loadingMore: false,
              error: null,
              filtered: false,
              hasMore: false,
              onretry() {},
              onloadmore() {},
            };
            const full = render(Table, { props }).body;
            assert.match(full, /<div class="footer\b/);
            assert.ok(full.includes(escape(text('documents.shownCount', { count: 2 }))));
            const compact = render(Table, { props: { ...props, compact: true } }).body;
            assert.match(compact, /class="frame[^"]*\bcompact\b/);
            assert.doesNotMatch(compact, /class="footer\b/);
            assert.ok(!compact.includes(escape(text('documents.shownCount', { count: 2 }))));
          },
        );
        await t.test(
          'conversation table has accessible headers, icon titles and compact dates with full tooltips',
          () => {
            const now = new Date();
            const thisYear = new Date(
              now.getFullYear(),
              0,
              now.getMonth() === 0 && now.getDate() === 1 ? 2 : 1,
              12,
              20,
            );
            const older = new Date(now.getFullYear() - 1, 5, 15, 12, 20);
            const dates = [now, thisYear, older];
            const conversations = {
              conversations: dates.map((date, index) => ({
                id: `c${index}`,
                title: `Chat ${index}`,
                version: 1,
                updated_at: date.toISOString(),
              })),
              listLoading: false,
              listError: false,
              listCursor: null,
              loadList() {
                assert.fail('SSR must not fetch');
              },
            };
            const html = show({ initialTab: 'conversations', conversations });
            const table = html.match(
              /<div class="conversation-table[^"]*">[\s\S]*?<table\b[^>]*>[\s\S]*?<\/table>/,
            )?.[0];
            assert.ok(table);
            assert.match(table, /<caption class="visually-hidden\b/);
            assert.ok(table.includes(escape(text('projectPage.tabs.conversations'))));
            assert.deepEqual(
              [...table.matchAll(/<th\b[^>]*scope="col"[^>]*>([^<]*)<\/th>/g)].map((m) =>
                plain(m[1]),
              ),
              [text('history.columns.title'), text('history.columns.updated')].map(escape),
            );
            const rows = rowsOf(table);
            assert.equal(rows.length, 3);
            assert.equal([...table.matchAll(/<span class="conversation-title\b/g)].length, 3);
            const full = new Intl.DateTimeFormat(locale, {
              year: 'numeric',
              month: '2-digit',
              day: '2-digit',
              hour: '2-digit',
              minute: '2-digit',
            });
            const short = new Intl.DateTimeFormat(locale, {
              month: 'short',
              day: 'numeric',
              hour: '2-digit',
              minute: '2-digit',
            });
            const clock = new Intl.DateTimeFormat(locale, { hour: '2-digit', minute: '2-digit' });
            rows.forEach((row, index) => {
              assert.match(
                row,
                new RegExp(
                  `<button class="conversation-link[^"]*"[^>]*title="Chat ${index}"[^>]*>[\\s\\S]*?<svg\\b[\\s\\S]*?<span class="conversation-title[^"]*">Chat ${index}</span>`,
                ),
              );
              const time = row.match(
                /<td class="updated[^"]*">\s*<time datetime="([^"]*)" title="([^"]*)">([\s\S]*?)<\/time>/,
              );
              assert.ok(time);
              assert.equal(time[1], dates[index].toISOString());
              assert.equal(time[2], escape(full.format(dates[index])));
              if (index === 0 && now.toDateString() !== new Date().toDateString()) return; // A midnight rollover must not make this assertion flaky.
              const expected =
                index === 0
                  ? text('projectPage.conversations.today', { time: clock.format(now) })
                  : index === 1
                    ? short.format(thisYear)
                    : full.format(older);
              assert.equal(plain(time[3]), escape(expected));
              if (index === 1) assert.ok(!time[3].includes(String(now.getFullYear())));
              if (index === 2) assert.ok(time[3].includes(String(older.getFullYear())));
            });
          },
        );
        const checkSelf = (rows) => {
          assert.doesNotMatch(rows[0], /class="you\b/);
          assert.equal([...rows.join('').matchAll(/class="you\b/g)].length, 1);
          const mark = rows[1].match(/<span class="you[^"]*">([\s\S]*?)<\/span>/);
          assert.ok(mark);
          assert.equal(mark[1], ` (${escape(text('admin.you'))})`);
        };
        await t.test(
          'admin members show avatars, self marker, account state, count and named icon-only actions',
          () => {
            const html = show({ initialTab: 'members', canAdmin: true, membersAdmin: admin });
            assert.match(html, /<div class="members-frame[^"]*">\s*<table class="members admin\b/);
            const rows = rowsOf(html);
            assert.equal(rows.length, 2);
            checkSelf(rows);
            rows.forEach((row, index) => {
              assert.match(row, /class="user-cell\b/);
              assert.match(
                row,
                new RegExp(
                  `<span class="avatar[^"]*" aria-hidden="true">${index === 0 ? 'É' : 'B'}</span>`,
                ),
              );
              assert.ok(row.includes(`<span class="user-email`));
              assert.ok(row.includes(members[index].email));
              const button = row.match(
                /<button class="icon-action danger[^"]*"[^>]*>[\s\S]*?<\/button>/,
              )?.[0];
              assert.ok(button);
              assert.ok(
                button.includes(
                  `aria-label="${escape(text('adminProjects.members.removeNamed', { name: members[index].display_name }))}"`,
                ),
              );
              assert.ok(button.includes(`title="${escape(text('adminProjects.members.remove'))}"`));
              assert.match(button, /<svg\b/);
              assert.equal(plain(button), '');
            });
            assert.match(rows[0], /class="with-icon account[^"]*\bactive\b/);
            assert.doesNotMatch(rows[0].match(/<tr[^>]*>/)[0], /inactive/);
            assert.match(rows[1], /<tr class="[^"]*\binactive\b/);
            assert.match(rows[1], /class="with-icon account\b/);
            assert.doesNotMatch(rows[1], /class="with-icon account[^"]*\bactive\b/);
            assert.ok(html.includes(escape(text('projectPage.members.count', { count: 2 }))));
            assert.match(html, /class="muted member-count\b/);
          },
        );
        await t.test(
          'read-only members hide all emails from regular users and mark only the current user',
          () => {
            const reader = show({ initialTab: 'members' });
            for (const member of members) assert.ok(!reader.includes(member.email));
            assert.doesNotMatch(reader, /@example\.test|class="user-email\b/);
            assert.doesNotMatch(reader, /icon-action danger|class="add\b/);
            checkSelf(rowsOf(reader));
            assert.equal([...reader.matchAll(/<th\b[^>]*scope="col"/g)].length, 1);
            const adminView = show({ initialTab: 'members', canAdmin: true });
            for (const member of members)
              assert.match(
                adminView,
                new RegExp(
                  `<span class="user-email[^"]*">${member.email.replaceAll('.', '\\.')}<\\/span>`,
                ),
              );
            checkSelf(rowsOf(adminView));
          },
        );
        await t.test(
          'new translations exist explicitly in each locale, including required plural forms',
          async () => {
            const catalog = JSON.parse(
              await readFile(
                new URL(`../src/lib/i18n/locales/${locale}/translation.json`, import.meta.url),
                'utf8',
              ),
            );
            const forms =
              locale === 'ru-RU'
                ? ['one', 'few', 'many', 'other']
                : locale === 'en-US'
                  ? ['one', 'other']
                  : ['other'];
            for (const key of [
              'projectPage.allDocuments',
              'projectPage.conversations.today',
              ...forms.map((form) => `projectPage.members.count_${form}`),
            ]) {
              assert.equal(typeof catalog[key], 'string', key);
              assert.ok(catalog[key].trim(), key);
            }
            assert.match(catalog['projectPage.conversations.today'], /{{time}}/);
            if (locale === 'ru-RU')
              for (const [count, expected] of [
                [1, '1 участник'],
                [3, '3 участника'],
                [5, '5 участников'],
              ])
                assert.equal(text('projectPage.members.count', { count }), expected);
          },
        );
      });
    }
  } finally {
    await server.close();
  }
});
