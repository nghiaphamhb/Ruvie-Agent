import assert from 'node:assert/strict';
import test from 'node:test';
import { readFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import { createServer } from 'vite';
import { svelte } from '@sveltejs/vite-plugin-svelte';
import { isBrowserViewable } from '../src/lib/features/documents/documents-api.ts';
import { loadState } from './state-loader.mjs';

const { validateUploadFile, MAX_DOCUMENT_BYTES, UPLOAD_ACCEPT } = await loadState(
  '../src/lib/features/documents/documents-state.svelte.ts',
);
const docx = 'application/vnd.openxmlformats-officedocument.wordprocessingml.document';
const xlsx = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet';
const pptx = 'application/vnd.openxmlformats-officedocument.presentationml.presentation';
const allowed = [
  ['pdf', ['application/pdf']],
  ['txt', ['text/plain']],
  ['csv', ['text/csv', 'application/vnd.ms-excel', 'text/plain']],
  ['md', ['text/markdown', 'text/x-markdown', 'text/plain']],
  ['markdown', ['text/markdown', 'text/x-markdown', 'text/plain']],
  ['docx', [docx]],
  ['xlsx', [xlsx]],
  ['pptx', [pptx]],
];
const acceptTokens = [
  '.pdf',
  '.txt',
  '.csv',
  '.md',
  '.markdown',
  '.docx',
  '.xlsx',
  '.pptx',
  'application/pdf',
  'text/plain',
  'text/csv',
  'application/vnd.ms-excel',
  'text/markdown',
  'text/x-markdown',
  docx,
  xlsx,
  pptx,
];

function uploadFile(name, type, size = 1) {
  const file = new File(['x'], name, { type });
  // File lowercases MIME types itself; preserve the input to exercise our validator.
  Object.defineProperties(file, { type: { value: type }, size: { value: size } });
  return file;
}

test('F027 upload limit is exactly 100 MiB and accept lists only supported extensions and unique MIME types', () => {
  assert.equal(MAX_DOCUMENT_BYTES, 104_857_600);
  assert.deepEqual(UPLOAD_ACCEPT.split(','), acceptTokens);
  assert.equal(new Set(UPLOAD_ACCEPT.split(',')).size, acceptTokens.length);
});

for (const [extension, mimes] of allowed) {
  for (const mime of mimes) {
    for (const [filename, type] of [
      [`guide.${extension}`, mime],
      [`guide.v2.${extension.toUpperCase()}`, mime],
      [`guide.${extension}`, `${mime}; charset=utf-8`],
      [`guide.${extension}`, ` ${mime.toUpperCase()} ; CHARSET=UTF-8`],
    ]) {
      test(`F027 accepts ${filename} with MIME ${JSON.stringify(type)}`, () => {
        assert.equal(validateUploadFile(uploadFile(filename, type)), null);
      });
    }
  }
  test(`F027 accepts .${extension} without a browser MIME and rejects a wrong MIME`, () => {
    assert.equal(validateUploadFile(uploadFile(`guide.${extension}`, '')), null);
    assert.equal(
      validateUploadFile(uploadFile(`guide.${extension}`, 'application/octet-stream')),
      'file_type_unsupported',
    );
  });
  for (const [size, expected] of [
    [0, 'file_empty'],
    [104_857_600, null],
    [104_857_601, 'file_too_large'],
  ]) {
    test(`F027 .${extension} at ${size} bytes returns ${expected}`, () => {
      assert.equal(validateUploadFile(uploadFile(`guide.${extension}`, mimes[0], size)), expected);
    });
  }
}

for (const filename of [
  'guide.doc',
  'guide.docm',
  'guide.DOCM',
  'guide.xlsm',
  'guide.pptm',
  'guide.xls',
  'guide.ppt',
  'guide.zip',
  'guide.html',
  'guide',
  'guide.',
  'guide.pdf.exe',
  'guide.csv.docm',
  'guide.constructor',
  'guide.__proto__',
  'guide.toString',
  'constructor',
  '__proto__',
]) {
  test(`F027 rejects ${filename} before size validation, even with a supported MIME`, () => {
    for (const type of ['', 'application/pdf', docx]) {
      for (const size of [0, 1, 104_857_601]) {
        assert.equal(
          validateUploadFile(uploadFile(filename, type, size)),
          'file_type_unsupported',
          `${type}: ${size} bytes`,
        );
      }
    }
  });
}

test('F027 rejects mismatched supported extension/MIME pairs before checking size', () => {
  for (const [extension, mimes] of allowed) {
    for (const mime of acceptTokens.filter((token) => !token.startsWith('.'))) {
      if (mimes.includes(mime)) continue;
      for (const size of [0, 1, 104_857_601]) {
        assert.equal(
          validateUploadFile(uploadFile(`guide.${extension}`, mime, size)),
          'file_type_unsupported',
          `${extension}: ${mime}, ${size} bytes`,
        );
      }
    }
  }
});

for (const [mime, expected] of [
  ['application/pdf', true],
  ['text/plain', true],
  ['text/csv', true],
  ['text/markdown', true],
  ['text/x-markdown', true],
  ['text/plain; charset=utf-8', true],
  [docx, false],
  [xlsx, false],
  [pptx, false],
  ['application/vnd.ms-excel', false],
  ['application/octet-stream', false],
  ['application/pdf-other', false],
  ['image/png', false],
  ['', false],
]) {
  test(`F027 isBrowserViewable(${JSON.stringify(mime)}) is ${expected}`, () => {
    assert.equal(isBrowserViewable(mime), expected);
  });
}

const locales = ['vi-VN', 'en-US', 'ru-RU'];
const catalogs = Object.fromEntries(
  await Promise.all(
    locales.map(async (locale) => [
      locale,
      JSON.parse(
        await readFile(
          new URL(`../src/lib/i18n/locales/${locale}/translation.json`, import.meta.url),
          'utf8',
        ),
      ),
    ]),
  ),
);

for (const locale of locales) {
  test(`F027 ${locale} describes the formats, macros and 100 MiB without stale limits`, () => {
    const catalog = catalogs[locale];
    const support = catalog['documents.upload.support'];
    const tooLarge = catalog['documents.upload.errors.file_too_large'];
    const unsupported = catalog['documents.upload.errors.file_type_unsupported'];
    for (const value of [support, tooLarge, unsupported]) {
      assert.equal(typeof value, 'string');
      assert.ok(value.trim());
    }
    const limit = locale === 'ru-RU' ? /\b100 МиБ/u : /\b100 MiB\b/u;
    assert.match(support, limit);
    assert.match(tooLarge, limit);
    for (const format of ['PDF', 'TXT', 'CSV', 'Markdown', 'DOCX', 'XLSX', 'PPTX']) {
      for (const value of [support, unsupported]) assert.ok(value.includes(format), format);
    }
    assert.match(unsupported, locale === 'ru-RU' ? /макрос/u : /macro/u);
    for (const [key, value] of Object.entries(catalog)) {
      assert.doesNotMatch(value, /\b25\s*(?:MiB|МиБ)/u, key);
    }
  });
}

const decode = (value) =>
  value
    .replaceAll('&quot;', '"')
    .replaceAll('&#39;', "'")
    .replaceAll('&lt;', '<')
    .replaceAll('&gt;', '>')
    .replaceAll('&amp;', '&');
const attributes = (tag) =>
  Object.fromEntries(
    [...tag.matchAll(/([\w-]+)="([^"]*)"/g)].map(([, key, value]) => [key, decode(value)]),
  );

test('F027 renders the file picker, format badges and localized view/download title links', async (t) => {
  const server = await createServer({
    root: fileURLToPath(new URL('../', import.meta.url)),
    cacheDir: fileURLToPath(new URL('./node_modules/.cache/f027-formats', import.meta.url)),
    configFile: false,
    plugins: [svelte()],
    optimizeDeps: { noDiscovery: true, include: [] },
    server: { middlewareMode: true, hmr: false, ws: false },
    appType: 'custom',
  });
  try {
    const { render } = await server.ssrLoadModule('svelte/server');
    const { default: Table } = await server.ssrLoadModule(
      '/src/lib/features/documents/DocumentsTable.svelte',
    );
    const { default: Panel } = await server.ssrLoadModule(
      '/src/lib/features/documents/DocumentUploadPanel.svelte',
    );
    const { createDocumentsState } = await server.ssrLoadModule(
      '/src/lib/features/documents/documents-state.svelte.ts',
    );
    const { initI18n, setLocale, i18n } = await server.ssrLoadModule('/src/lib/i18n/index.ts');
    await initI18n();
    for (const locale of locales) {
      await setLocale(locale);
      let current;
      i18n.subscribe((value) => (current = value))();
      await t.test(`${locale} file picker exposes all formats and translated support`, (t) => {
        const documents = createDocumentsState({ onexpired() {} });
        t.after(() => documents.dispose());
        const html = render(Panel, {
          props: { documents, targets: [{ type: 'company', project: null }] },
        }).body;
        const inputs = html.match(/<input\b[^>]*type="file"[^>]*>/g) ?? [];
        assert.equal(inputs.length, 1);
        assert.deepEqual(attributes(inputs[0]).accept.split(','), acceptTokens);
        assert.doesNotMatch(inputs[0], /\smultiple(?:\s|=|\/?>)/);
        const help = html.match(/<small\b[^>]*id="upload-file-help"[^>]*>([^<]*)<\/small>/);
        assert.ok(help);
        assert.equal(decode(help[1]), catalogs[locale]['documents.upload.support']);
      });
      for (const [mime, badge, viewable] of [
        ['application/pdf', 'PDF', true],
        ['text/plain', 'TXT', true],
        ['text/csv', 'CSV', true],
        ['text/markdown', 'MD', true],
        [docx, 'DOCX', false],
        [xlsx, 'XLSX', false],
        [pptx, 'PPTX', false],
        ['application/x-unknown', 'application/x-unknown', false],
        ['constructor', 'constructor', false],
      ]) {
        await t.test(`${locale} ${badge} badge and title link`, () => {
          const title = '<Guide> & "formats"';
          const id = 'guide /?#';
          const content = '/documents/guide%20%2F%3F%23/content';
          const html = render(Table, {
            props: {
              items: [
                {
                  document_id: id,
                  title,
                  original_filename: 'guide',
                  mime_type: mime,
                  size_bytes: 10,
                  status: 'ready',
                  uploaded_at: '2026-12-13T09:00:00Z',
                  uploader: null,
                  error_code: null,
                  library: { type: 'company', project: null },
                },
              ],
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
          const format = html.match(/<span\b[^>]*class="format[^"]*"[^>]*>([^<]*)<\/span>/);
          assert.ok(format);
          assert.equal(decode(format[1]), badge);
          const links = [...html.matchAll(/<a\b((?:[^>"']|"[^"]*"|'[^']*')*)>([\s\S]*?)<\/a>/g)];
          assert.equal(links.length, 2);
          const titleLink = attributes(links[0][1]);
          assert.ok(titleLink.class.split(' ').includes('title-text'));
          assert.equal(decode(links[0][2]), title);
          assert.equal(titleLink.href, content + (viewable ? '' : '?download=1'));
          assert.equal(
            titleLink['aria-label'],
            current.t(`documents.actions.${viewable ? 'open' : 'download'}`, { title }),
          );
          assert.equal(titleLink.target, viewable ? '_blank' : undefined);
          if (viewable) {
            assert.equal(titleLink.rel, 'noopener noreferrer');
            assert.doesNotMatch(links[0][1], /\sdownload(?:\s|=|$)/);
          } else {
            assert.match(links[0][1], /\sdownload(?:\s|=|$)/);
          }
          const icon = attributes(links[1][1]);
          assert.ok(icon.class.split(' ').includes('icon-action'));
          assert.equal(icon.href, `${content}?download=1`);
          assert.match(links[1][1], /\sdownload(?:\s|=|$)/);
          assert.equal(icon['aria-label'], current.t('documents.actions.download', { title }));
          assert.equal(icon.title, current.t('documents.actions.downloadShort'));
          assert.doesNotMatch(html, /<Guide>/);
        });
      }
    }
  } finally {
    await server.close();
  }
});
