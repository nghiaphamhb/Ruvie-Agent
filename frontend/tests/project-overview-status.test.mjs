// Project overview: counts carry a hint, status dots and a failed alert; latest documents is a
// table with column headers, coloured statuses and a safe error code for failed rows.
import assert from 'node:assert/strict';
import test from 'node:test';
import { readFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import { createServer } from 'vite';
import { svelte } from '@sveltejs/vite-plugin-svelte';

const LIBRARY = {
  type: 'project',
  project: { id: 'p1', code: 'demo', name: 'Demo project', archived: false },
};
const doc = (id, title, status, error_code = null) => ({
  document_id: id,
  title,
  original_filename: `${id}.pdf`,
  mime_type: 'application/pdf',
  size_bytes: 10,
  status,
  uploaded_at: '2026-12-11T09:00:00Z',
  uploader: null,
  error_code,
  library: LIBRARY,
});

function documentsOwner() {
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
    draftTarget: null,
    receiptNotice: null,
    processingTimedOut: false,
    statusAnnouncement: null,
    reload() {},
    setLibrary() {},
    setQuery() {},
    setStatus() {},
    loadMore() {},
  };
}

function pageState(counts, latest) {
  return {
    projectId: 'p1',
    overview: {
      id: 'p1',
      code: 'demo',
      name: 'Demo project',
      archived: false,
      description: '',
      member_count: 0,
      documents: counts,
    },
    members: [],
    latest,
    loading: false,
    loaded: true,
    error: null,
    reload() {
      assert.fail('SSR must not trigger a request');
    },
    dispose() {},
  };
}

const tag = (html, pattern) => html.match(pattern)?.[0] ?? '';

test('project overview makes document statuses unambiguous', async (t) => {
  const server = await createServer({
    root: fileURLToPath(new URL('../', import.meta.url)),
    cacheDir: fileURLToPath(new URL('../dist/.project-overview-status-cache', import.meta.url)),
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
    const { initI18n, setLocale, i18n } = await server.ssrLoadModule('/src/lib/i18n/index.ts');
    await initI18n();
    const show = (counts, latest) =>
      render(Page, {
        props: {
          documents: documentsOwner(),
          onback() {},
          onunavailable() {},
          page: pageState(counts, latest),
        },
      }).body;

    for (const locale of ['vi-VN', 'en-US', 'ru-RU']) {
      await t.test(locale, async (t) => {
        await setLocale(locale);
        let current;
        i18n.subscribe((value) => {
          current = value;
        })();
        const text = (key, options) => current.t(key, options);
        const html = show({ ready: 4, running: 0, pending: 0, failed: 1 }, [
          doc('lab4', 'Lab4', 'failed', 'provider_unavailable'),
          doc('lab3', 'Lab3', 'ready'),
          doc('bad', 'Bad code', 'failed', 'Not <safe>'),
        ]);

        await t.test('counts carry a hint and a status dot per card', () => {
          const hint = text('projectPage.documentCountsHint');
          assert.ok(hint && hint !== 'projectPage.documentCountsHint', 'hint key is translated');
          assert.match(html, new RegExp(`<p class="section-hint[^"]*">${hint}</p>`));
          const counts = tag(html, /<ul class="counts[^"]*">[\s\S]*?<\/ul>/);
          for (const status of ['ready', 'running', 'pending', 'failed']) {
            const card = tag(counts, new RegExp(`<li[^>]*data-status="${status}"[\\s\\S]*?</li>`));
            assert.match(card, /<span class="dot[^"]*" aria-hidden="true"><\/span>/);
            assert.ok(card.includes(text(`upload.status.${status}`)));
          }
        });

        await t.test('only a failed count above zero is marked as an alert', () => {
          const alerted = [...html.matchAll(/<li\b[^>]*data-status="(\w+)"[^>]*>/g)]
            .filter((m) => /class="[^"]*\balert\b/.test(m[0]))
            .map((m) => m[1]);
          assert.deepEqual(alerted, ['failed']);
          const calm = show({ ready: 2, running: 1, pending: 0, failed: 0 }, []);
          assert.doesNotMatch(calm, /class="[^"]*\balert\b/);
        });

        await t.test('latest documents is a table with translated column headers', () => {
          const table = tag(
            html,
            /<div class="latest[^"]*">[\s\S]*?<table\b[^>]*>[\s\S]*?<\/table>/,
          );
          assert.ok(table, 'latest documents renders as a table');
          const headers = [...table.matchAll(/<th scope="col"[^>]*>([\s\S]*?)<\/th>/g)].map((m) =>
            m[1].replace(/<[^>]*>/g, '').trim(),
          );
          assert.deepEqual(headers, [
            text('documents.columns.title'),
            text('documents.columns.status'),
            text('documents.columns.uploadedAt'),
            text('documents.columns.uploader'),
          ]);
          assert.equal([...table.matchAll(/<tbody\b[^>]*>|<tr\b[^>]*>/g)].length, 1 + 1 + 3);
        });

        await t.test('rows show a status dot and only a safe failed error code', () => {
          const rows = [...html.matchAll(/<tr\b[^>]*>[\s\S]*?<\/tr>/g)].map((m) => m[0]).slice(1);
          const [lab4, lab3, bad] = rows;
          assert.match(lab4, /data-status="failed"/);
          assert.match(lab4, /<span class="dot[^"]*" aria-hidden="true">/);
          assert.ok(lab4.includes(text('upload.status.failed')));
          assert.ok(lab4.includes(text('upload.errorCode', { code: 'provider_unavailable' })));
          assert.match(lab3, /data-status="ready"/);
          assert.doesNotMatch(lab3, /error-code/);
          assert.doesNotMatch(bad, /error-code/, 'unsafe codes are never shown');
          assert.doesNotMatch(bad, /Not &lt;safe>|Not <safe>/);
        });

        await t.test('an empty project still shows the empty message, not a table', () => {
          const empty = show({ ready: 0, running: 0, pending: 0, failed: 0 }, []);
          assert.doesNotMatch(empty, /<table\b/);
          assert.ok(empty.includes(text('projectPage.noDocuments')));
        });
      });
    }
  } finally {
    await server.close();
  }
});

test('overview card borders match their status dots and follow the radius rule', async () => {
  const source = await readFile(
    new URL('../src/lib/features/projects/ProjectPage.svelte', import.meta.url),
    'utf8',
  );
  const style = source.slice(source.indexOf('<style>'));
  for (const variable of [
    '--status-pending',
    '--status-running',
    '--status-ready',
    '--status-failed',
  ])
    assert.ok(style.includes(`${variable}:`), `${variable} is declared for the project page`);
  for (const status of ['pending', 'running', 'ready', 'failed'])
    assert.match(
      style,
      new RegExp(
        `\\.counts li\\[data-status='${status}'\\]\\s*\\{[^}]*border-color:\\s*var\\(--status-${status}\\)`,
      ),
      `${status} card border matches its dot`,
    );
  assert.match(style, /\.counts li\s*\{[^}]*border-radius:\s*4px/);
});
