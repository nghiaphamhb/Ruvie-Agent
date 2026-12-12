import assert from 'node:assert/strict';
import test from 'node:test';
import { fileURLToPath } from 'node:url';
import { createServer } from 'vite';
import { svelte } from '@sveltejs/vite-plugin-svelte';
import { documentContentUrl } from '../src/lib/features/documents/documents-api.ts';

const id = 'guide /?#%&"<Документ>';
const contentUrl =
  '/documents/guide%20%2F%3F%23%25%26%22%3C%D0%94%D0%BE%D0%BA%D1%83%D0%BC%D0%B5%D0%BD%D1%82%3E/content';

test('documentContentUrl encodes the document ID as one path segment', () => {
  assert.equal(documentContentUrl(id), contentUrl);
  assert.equal(documentContentUrl('doc-1'), '/documents/doc-1/content');
});

test('documentContentUrl adds only the requested download query', () => {
  assert.equal(documentContentUrl(id, { download: true }), `${contentUrl}?download=1`);
  assert.equal(documentContentUrl(id, { download: false }), contentUrl);
});

test('documentContentUrl handles absent and positive pages with or without download', () => {
  for (const [options, fragment] of [
    [{}, ''],
    [{ page: undefined }, ''],
    [{ page: null }, ''],
    [{ page: 1 }, '#page=1'],
    [{ page: 12 }, '#page=12'],
  ]) {
    assert.equal(documentContentUrl(id, options), `${contentUrl}${fragment}`);
    assert.equal(
      documentContentUrl(id, { ...options, download: true }),
      `${contentUrl}?download=1${fragment}`,
    );
  }
});

const decode = (value) =>
  value
    .replaceAll('&quot;', '"')
    .replaceAll('&#39;', "'")
    .replaceAll('&lt;', '<')
    .replaceAll('&gt;', '>')
    .replaceAll('&amp;', '&');
const plainText = (html) => decode(html.replace(/<[^>]*>/g, '').trim());
const attributes = (tag) =>
  Object.fromEntries(
    [...tag.matchAll(/([\w-]+)="([^"]*)"/g)].map(([, key, value]) => [key, decode(value)]),
  );
const links = (html) => [...html.matchAll(/<a\b((?:[^>"']|"[^"]*"|'[^']*')*)>([\s\S]*?)<\/a>/g)];
const title = '<img src=x onerror="alert(1)"> & "Guide"';
const excerpt = '<script>alert("excerpt")</script> & text';

test('F027 document links render safely in tables and citation details', async (t) => {
  const server = await createServer({
    root: fileURLToPath(new URL('../', import.meta.url)),
    cacheDir: fileURLToPath(new URL('../dist/.f027-content-test-cache', import.meta.url)),
    configFile: false,
    plugins: [svelte()],
    server: { middlewareMode: true, hmr: false, ws: false },
    appType: 'custom',
  });
  try {
    const { render } = await server.ssrLoadModule('svelte/server');
    const { default: Table } = await server.ssrLoadModule(
      '/src/lib/features/documents/DocumentsTable.svelte',
    );
    const { default: SourceDetails } = await server.ssrLoadModule(
      '/src/lib/features/documents/citations/SourceDetails.svelte',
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
        for (const compact of [false, true]) {
          for (const showLibrary of [false, true]) {
            await t.test(
              `table compact=${compact}, library=${showLibrary}: every status has open and download links`,
              () => {
                const items = ['pending', 'running', 'ready', 'failed'].map((status, index) => ({
                  document_id: `${id}${index}`,
                  title,
                  original_filename: index % 2 ? 'guide.txt' : 'guide.pdf',
                  mime_type: index % 2 ? 'text/plain' : 'application/pdf',
                  status,
                  size_bytes: 10,
                  uploaded_at: '2026-12-12T09:00:00Z',
                  uploader: null,
                  error_code: null,
                  library: { type: 'company', project: null },
                }));
                const html = render(Table, {
                  props: {
                    items,
                    compact,
                    showLibrary,
                    loaded: true,
                    loading: false,
                    loadingMore: false,
                    error: null,
                    filtered: false,
                    hasMore: false,
                    onretry() {},
                    onloadmore() {},
                  },
                }).body;
                const headers = [...html.matchAll(/<th\b[^>]*>([\s\S]*?)<\/th>/g)];
                assert.equal(headers.length, showLibrary ? 6 : 5);
                assert.match(headers.at(-1)[1], /<span class="sr-only\b/);
                assert.equal(plainText(headers.at(-1)[1]), current.t('documents.columns.actions'));
                const widths = [...html.matchAll(/<col style="width: (\d+)%"/g)].map((m) =>
                  Number(m[1]),
                );
                assert.deepEqual(
                  widths,
                  showLibrary ? [34, 18, 16, 12, 12, 8] : [42, 20, 15, 15, 8],
                );
                const body = html.match(/<tbody\b[^>]*>([\s\S]*?)<\/tbody>/)[1];
                const rows = [...body.matchAll(/<tr\b[^>]*>([\s\S]*?)<\/tr>/g)];
                assert.equal(rows.length, items.length);
                rows.forEach((row, index) => {
                  const anchors = links(row[1]);
                  assert.equal(anchors.length, 2);
                  const open = attributes(anchors[0][1]);
                  assert.ok(open.class.split(' ').includes('title-text'));
                  assert.equal(open.href, contentUrl.replace('/content', `${index}/content`));
                  assert.equal(open.target, '_blank');
                  assert.equal(open.rel, 'noopener noreferrer');
                  assert.equal(open.title, title);
                  assert.equal(open['aria-label'], current.t('documents.actions.open', { title }));
                  assert.equal(plainText(anchors[0][2]), title);
                  const download = attributes(anchors[1][1]);
                  assert.ok(download.class.split(' ').includes('icon-action'));
                  assert.equal(download.href, `${open.href}?download=1`);
                  assert.match(anchors[1][1], /\sdownload(?:\s|=|$)/);
                  assert.equal(
                    download['aria-label'],
                    current.t('documents.actions.download', { title }),
                  );
                  assert.equal(download.title, current.t('documents.actions.downloadShort'));
                  assert.doesNotMatch(row[1], /<img\b/);
                });
              },
            );
          }
        }
        for (const page of [7, null]) {
          await t.test(`citation page=${page}: safe open and download links`, () => {
            const html = render(SourceDetails, {
              props: {
                citation: {
                  citation_id: 'doc:chunk',
                  document_id: id,
                  chunk_id: 'chunk',
                  ordinal: 0,
                  start_offset: 0,
                  end_offset: 10,
                  page_start: page,
                  page_end: page === null ? null : 9,
                  title,
                  source_hash: 'a'.repeat(64),
                },
                text: excerpt,
              },
            }).body;
            const anchors = links(html);
            assert.equal(anchors.length, 2);
            const open = attributes(anchors[0][1]);
            assert.equal(open.href, `${contentUrl}${page === null ? '' : '#page=7'}`);
            assert.equal(open.target, '_blank');
            assert.equal(open.rel, 'noopener noreferrer');
            assert.equal(plainText(anchors[0][2]), current.t('citations.openDocument'));
            assert.equal(attributes(anchors[1][1]).href, `${contentUrl}?download=1`);
            assert.match(anchors[1][1], /\sdownload(?:\s|=|$)/);
            assert.equal(plainText(anchors[1][2]), current.t('documents.actions.downloadShort'));
            assert.equal(
              plainText(html.match(/<p class="source-name[^"]*">([\s\S]*?)<\/p>/)[1]),
              title,
            );
            assert.equal(
              plainText(html.match(/<p class="excerpt[^"]*">([\s\S]*?)<\/p>/)[1]),
              excerpt,
            );
            assert.doesNotMatch(html, /<img\b|<script\b/);
          });
        }
      });
    }
  } finally {
    await server.close();
  }
});
