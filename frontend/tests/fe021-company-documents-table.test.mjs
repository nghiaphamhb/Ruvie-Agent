import assert from 'node:assert/strict';
import test from 'node:test';
import { fileURLToPath } from 'node:url';
import { createServer } from 'vite';
import { svelte } from '@sveltejs/vite-plugin-svelte';

function buttonsWithText(html, text) {
  return [...html.matchAll(/<button\b[^>]*>([\s\S]*?)<\/button>/g)].filter(
    (match) => match[1].replace(/<[^>]*>/g, '').trim() === text,
  );
}

test('documents table renders localized columns, metadata and list states', async (t) => {
  const server = await createServer({
    root: fileURLToPath(new URL('../', import.meta.url)),
    cacheDir: fileURLToPath(new URL('../dist/.documents-table-test-cache', import.meta.url)),
    configFile: false,
    plugins: [svelte()],
    server: { middlewareMode: true, hmr: false },
    appType: 'custom',
  });
  try {
    const { default: Table } = await server.ssrLoadModule(
      '/src/lib/features/documents/DocumentsTable.svelte',
    );
    const { render } = await server.ssrLoadModule('svelte/server');
    const { default: View } = await server.ssrLoadModule(
      '/src/lib/features/documents/DocumentsView.svelte',
    );
    const { createDocumentsState } = await server.ssrLoadModule(
      '/src/lib/features/documents/documents-state.svelte.ts',
    );
    const { initI18n, setLocale, i18n } = await server.ssrLoadModule('/src/lib/i18n/index.ts');
    await initI18n();
    const row = {
      document_id: 'doc-1',
      title: '<script>unsafe</script>' + 'Long title '.repeat(30),
      original_filename: 'guide.pdf',
      mime_type: 'application/pdf',
      size_bytes: 10,
      status: 'ready',
      uploaded_at: '2026-12-06T09:00:00Z',
      uploader: null,
      error_code: null,
      library: { type: 'company', project: null },
    };
    const base = {
      items: [row],
      loaded: true,
      loading: false,
      loadingMore: false,
      error: null,
      filtered: false,
      hasMore: true,
      onretry() {},
      onloadmore() {},
    };
    const html = (overrides = {}) => render(Table, { props: { ...base, ...overrides } }).body;
    for (const [locale, caption] of [
      ['vi-VN', 'Kho tài liệu'],
      ['en-US', 'Document library'],
      ['ru-RU', 'Библиотека документов'],
    ]) {
      await t.test(locale, async (t) => {
        await setLocale(locale);
        let current;
        const unsubscribe = i18n.subscribe((value) => {
          current = value;
        });
        unsubscribe();
        const output = html();
        assert.ok(output.includes(caption));
        const tableCaption = output.match(/<caption\b[^>]*>[\s\S]*?<\/caption>/)?.[0];
        assert.ok(tableCaption);
        assert.match(tableCaption, /class="[^"]*\bsr-only\b/);
        assert.ok(tableCaption.includes(caption));
        const owner = {
          ...base,
          query: 'VPN',
          status: 'ready',
          library: { type: 'company' },
          draftTarget: null,
          nextCursor: 'next',
          reload() {
            assert.fail('SSR must not trigger a request');
          },
          setQuery() {},
          setStatus() {},
          loadMore() {},
        };
        const view = render(View, { props: { documents: owner } }).body;
        assert.match(view, /id="documents-heading"[^>]*data-view-heading/);
        assert.ok(view.includes(caption));
        // A chosen library is the title; the page name moves to a line above it.
        const heading = (output) =>
          output
            .match(/<h1\b[^>]*id="documents-heading"[^>]*>([\s\S]*?)<\/h1>/)?.[1]
            .replace(/<!--[\s\S]*?-->/g, '')
            .trim();
        assert.equal(heading(view), current.t('documents.libraries.company'));
        assert.match(view, new RegExp(`class="eyebrow[^"]*"[^>]*>${caption}<`));
        const allView = render(View, {
          props: { documents: { ...owner, library: { type: 'all' } } },
        }).body;
        assert.equal(heading(allView), caption);
        assert.doesNotMatch(allView, /class="eyebrow[ "]/);
        assert.ok(view.includes(current.t('documents.searchLabel')));
        assert.ok(view.includes(current.t('documents.allStatuses')));
        assert.ok(view.includes(current.t('documents.clearFilters')));
        assert.match(view, /type="search"[^>]*value="VPN"/);
        const searchInput = view.match(/<input\b[^>]*\btype="search"[^>]*>/)?.[0];
        assert.ok(searchInput?.includes(`placeholder="${current.t('documents.searchLabel')}"`));
        const hiddenLabels = [
          ...view.matchAll(/<span\b[^>]*class="[^"]*\bsr-only\b[^"]*"[^>]*>([^<]*)<\/span>/g),
        ].map((match) => match[1]);
        assert.ok(hiddenLabels.includes(current.t('documents.searchLabel')));
        // The status filter is a menu in the Status column header, named by that column.
        assert.match(
          view,
          new RegExp(`role="menu"[^>]*aria-label="${current.t('documents.columns.status')}"`),
        );
        assert.doesNotMatch(view, /<select\b/);
        const reload = [...view.matchAll(/<button\b[^>]*>([\s\S]*?)<\/button>/g)].find((match) =>
          match[0].includes(`aria-label="${current.t('common.reload')}"`),
        );
        assert.ok(reload, 'Reload must have its translated accessible name');
        assert.ok(reload[0].includes(`title="${current.t('common.reload')}"`));
        assert.equal(reload[1].replace(/<[^>]*>/g, '').trim(), '');
        assert.match(reload[1], /<svg\b[^>]*aria-hidden="true"/);
        // The chosen status is checked in the Status header menu.
        assert.match(
          view,
          new RegExp(
            `role="menuitemradio" aria-checked="true"[^>]*>${current.t('upload.status.ready')}<`,
          ),
        );
        assert.match(view, /<table/);
        const emptyView = render(View, {
          props: {
            documents: { ...owner, items: [], query: '', status: undefined, nextCursor: null },
          },
        }).body;
        assert.ok(emptyView.includes(current.t('documents.empty')));
        assert.equal(buttonsWithText(emptyView, current.t('documents.clearFilters')).length, 0);
        for (const filters of [
          { query: 'VPN', status: undefined },
          { query: '', status: 'ready' },
        ]) {
          const filtered = render(View, { props: { documents: { ...owner, ...filters } } }).body;
          const clear = buttonsWithText(filtered, current.t('documents.clearFilters'));
          assert.equal(clear.length, 1);
          assert.match(clear[0][0], /class="[^"]*\btext-button\b/);
          assert.match(clear[0][1], /<svg\b[^>]*aria-hidden="true"/);
          assert.doesNotMatch(clear[0][0].split('>')[0], /\sdisabled(?:\s|=|$)/);
        }
        const filteredView = render(View, {
          props: { documents: { ...owner, items: [] } },
        }).body;
        assert.ok(filteredView.includes(current.t('documents.noResults')));
        let previous = -1;
        // The format is a badge in the Title cell, not a column of its own.
        for (const field of ['title', 'status', 'uploadedAt', 'uploader']) {
          const index = output.indexOf(current.t(`documents.columns.${field}`));
          assert.ok(index > previous, field);
          previous = index;
        }
        assert.equal((output.match(/scope="col"/g) ?? []).length, 4);
        assert.ok(!output.includes(`>${current.t('documents.columns.format')}<`));
        assert.ok(output.includes(current.t('documents.uploaderUnavailable')));
        assert.ok(output.includes(current.t('upload.status.ready')));
        const cells = [...output.matchAll(/<td\b[^>]*>([\s\S]*?)<\/td>/g)];
        assert.match(cells[0][1], /<svg\b[^>]*aria-hidden="true"/);
        assert.ok(cells[0][1].includes('Long title '.repeat(30)));
        assert.match(cells[0][1], /<span\b[^>]*class="[^"]*\bformat\b[^"]*"[^>]*>PDF<\/span>/);
        // A long title is cut with an ellipsis; its tooltip keeps the full escaped title.
        assert.match(cells[0][1], /class="[^"]*\btitle-text\b[^"]*"[^>]*title="&lt;script>unsafe/);
        assert.match(cells[1][1], /<span\b[^>]*class="[^"]*\bdot\b[^"]*"[^>]*aria-hidden="true"/);
        assert.ok(cells[1][1].includes(current.t('upload.status.ready')));
        assert.match(cells[3][1], /<span\b[^>]*class="[^"]*\bmissing\b/);
        assert.ok(cells[3][1].includes(current.t('documents.uploaderUnavailable')));
        const date = new Intl.DateTimeFormat(locale, {
          year: 'numeric',
          month: '2-digit',
          day: '2-digit',
        }).format(new Date(row.uploaded_at));
        assert.ok(output.includes(date));
        assert.match(output, /datetime="2026-12-06T09:00:00Z"/);
        assert.match(output, /PDF/);
        assert.doesNotMatch(output, /<script>unsafe/);
        assert.ok(output.includes('Long title '.repeat(30)));
        assert.ok(html({ items: [] }).includes(current.t('documents.empty')));
        assert.ok(html({ items: [], filtered: true }).includes(current.t('documents.noResults')));
        const loading = html({ items: [], loaded: false, loading: true });
        assert.match(loading, /aria-busy="true"/);
        assert.ok(loading.includes(current.t('documents.loading')));
        assert.ok(!loading.includes(current.t('documents.empty')));
        const failed = html({ items: [], loaded: false, error: 'load_failed' });
        assert.match(failed, /role="alert"/);
        const errorStrip = failed.match(/<div\b[^>]*role="alert"[^>]*>[\s\S]*?<\/div>/)?.[0];
        assert.ok(errorStrip);
        assert.match(errorStrip, /<svg\b[^>]*aria-hidden="true"/);
        assert.ok(errorStrip.includes(current.t('documents.listError')));
        const retry = buttonsWithText(errorStrip, current.t('common.retry'));
        assert.equal(retry.length, 1);
        assert.match(retry[0][0], /class="[^"]*\btext-button\b/);
        assert.ok(!failed.includes(current.t('documents.empty')));
        const refreshFailed = html({ error: 'load_failed' });
        assert.match(refreshFailed, /<table/);
        assert.match(refreshFailed, /role="alert"/);
        assert.match(html({ loadingMore: true }), /<button[^>]*disabled/);
        const loadMore = buttonsWithText(output, current.t('documents.loadMore'));
        assert.equal(loadMore.length, 1);
        assert.match(loadMore[0][0], /class="[^"]*\btext-button\b/);
        assert.match(loadMore[0][1], /<svg\b[^>]*aria-hidden="true"/);
        assert.ok(!html({ hasMore: false }).includes(current.t('documents.loadMore')));
        // Rows scroll inside one frame; the footer below it counts the rows and loads more.
        assert.match(
          output,
          /<\/div>\s*(?:<!--[^>]*-->\s*)*<\/div>\s*(?:<!--[^>]*-->\s*)*<div class="footer/,
          'the footer follows the closed scroll area and frame',
        );
        assert.equal((output.match(/class="frame[ "]/g) ?? []).length, 1);
        assert.match(
          output,
          /class="frame[^"]*"[^>]*>\s*<div class="scroll[^"]*"[^>]*>\s*(?:<!--[^>]*-->\s*)*<table/,
        );
        const footer = output.match(/<div class="footer[^"]*"[^>]*>[\s\S]*?<\/div>/)?.[0];
        assert.ok(footer);
        assert.ok(footer.includes(current.t('documents.shownCount', { count: 1 })));
        assert.ok(footer.includes(current.t('documents.loadMore')));
        const many = html({ items: [row, { ...row, document_id: 'doc-2' }], hasMore: false });
        assert.ok(many.includes(current.t('documents.shownCount', { count: 2 })));
        assert.doesNotMatch(html({ items: [] }), /class="footer[ "]/);
        assert.doesNotMatch(
          html({ items: [], loaded: false, error: 'load_failed' }),
          /class="frame[ "]/,
        );
        assert.ok(
          html({ items: [{ ...row, uploader: { id: 'admin', display_name: 'Admin' } }] }).includes(
            'Admin',
          ),
        );
        assert.ok(
          html({ items: [{ ...row, uploader: { id: 'admin', display_name: '   ' } }] }).includes(
            current.t('documents.uploaderUnavailable'),
          ),
        );

        const createOwner = (t, items, query = '') => {
          const documents = createDocumentsState({ onexpired() {} });
          t.after(() => documents.dispose());
          Object.assign(documents, { loaded: true, items, query });
          return documents;
        };
        const addButtons = (output) => buttonsWithText(output, current.t('documents.addDocument'));

        await t.test('live region is always mounted and announces escaped terminal titles', (t) => {
          const documents = createOwner(t, []);
          const region = () => {
            const output = render(View, { props: { documents } }).body;
            const regions = [
              ...output.matchAll(
                /<p\b[^>]*class="[^"]*\bsr-only\b[^"]*"[^>]*role="status"[^>]*>([\s\S]*?)<\/p>/g,
              ),
            ];
            assert.equal(regions.length, 1);
            return regions[0][1].replace(/<!--[\s\S]*?-->/g, '').trim();
          };
          assert.equal(region(), '');
          for (const status of ['ready', 'failed']) {
            const title = '<img src=x>& guide';
            documents.statusAnnouncement = { title, status };
            const expected = current
              .t(`documents.processing.${status}`, { title })
              .replaceAll('&', '&amp;')
              .replaceAll('<', '&lt;');
            assert.equal(region(), expected);
            assert.doesNotMatch(region(), /<img/);
          }
        });

        await t.test('upload access check hides all upload UI only for a locked admin', (t) => {
          const documents = createOwner(t, []);
          documents.uploadLocked = true;
          for (const canAdmin of [true, false]) {
            const output = render(View, { props: { documents, canAdmin } }).body;
            assert.equal(addButtons(output).length, 0);
            assert.doesNotMatch(output, /<dialog\b/);
            assert.ok(!output.includes(current.t('documents.emptyAdminHint')));
            assert.equal(output.includes(current.t('documents.upload.accessCheck')), canAdmin);
            assert.ok(output.includes(current.t('documents.empty')));
          }
        });

        await t.test('receipt and processing notices expose the appropriate actions', (t) => {
          const documents = createOwner(t, []);
          for (const hiddenByFilter of [false, true]) {
            documents.receiptNotice = {
              title: 'Accepted guide',
              hiddenByFilter,
              library: { type: 'company', project: null },
            };
            const notice = render(View, { props: { documents } }).body;
            assert.ok(notice.includes('Accepted guide'));
            assert.ok(notice.includes(`aria-label="${current.t('notifications.close')}"`));
            assert.equal(
              buttonsWithText(notice, current.t('documents.clearFilters')).length,
              hiddenByFilter ? 1 : 0,
            );
          }
          documents.processingTimedOut = true;
          const output = render(View, { props: { documents } }).body;
          assert.ok(output.includes(current.t('documents.processing.timedOut')));
          assert.equal(
            buttonsWithText(output, current.t('documents.processing.refresh')).length,
            1,
          );
        });

        await t.test('only failed rows expose short lowercase machine error codes', () => {
          for (const code of [
            'parse_failed',
            'a'.repeat(64),
            'UPPER',
            'has space',
            '<img src=x>',
            'a'.repeat(65),
            '',
            null,
          ]) {
            for (const status of ['pending', 'running', 'ready', 'failed']) {
              const output = html({ items: [{ ...row, status, error_code: code }] });
              const safe =
                status === 'failed' && (code === 'parse_failed' || code === 'a'.repeat(64));
              assert.equal(/class="[^"]*\berror-code\b/.test(output), safe, `${status}: ${code}`);
              if (safe) assert.ok(output.includes(current.t('upload.errorCode', { code })));
              assert.doesNotMatch(output, /<img src=x>/);
            }
          }
        });

        await t.test(
          'reader and omitted role expose no upload controls for an empty library',
          (t) => {
            const documents = createOwner(t, []);
            for (const roleProps of [{ canAdmin: false }, {}]) {
              const output = render(View, { props: { documents, ...roleProps } }).body;
              assert.equal(addButtons(output).length, 0);
              assert.ok(!output.includes('Add document'));
              assert.ok(!output.includes('Thêm tài liệu'));
              assert.doesNotMatch(output, /<dialog\b/);
              assert.doesNotMatch(output, /<input\b[^>]*\btype="file"/);
              assert.ok(!output.includes(current.t('documents.emptyAdminHint')));
              assert.ok(output.includes(current.t('documents.scopeNote')));
            }
          },
        );

        await t.test('admin with documents has one header add button and a dialog', (t) => {
          const documents = createOwner(t, [row]);
          const output = render(View, { props: { documents, canAdmin: true } }).body;
          const header = output.match(/<header\b[^>]*>[\s\S]*?<\/header>/)?.[0];
          assert.ok(header);
          assert.equal(addButtons(header).length, 1);
          assert.match(addButtons(header)[0][1], /<svg\b[^>]*aria-hidden="true"/);
          assert.equal(addButtons(output).length, 1);
          assert.match(output, /<dialog\b/);
          assert.match(output, /<dialog\b[^>]*class="[^"]*\bdocument-upload-dialog\b/);
          assert.ok(!output.includes(current.t('documents.emptyAdminHint')));
        });

        await t.test(
          'admin with a truly empty library sees the hint and only the header add button',
          (t) => {
            const documents = createOwner(t, []);
            const output = render(View, { props: { documents, canAdmin: true } }).body;
            assert.ok(output.includes(current.t('documents.empty')));
            const hint = output.match(/<p\b[^>]*class="[^"]*\bempty-hint\b[^>]*>([\s\S]*?)<\/p>/);
            assert.ok(hint);
            assert.equal(
              hint[1].trim(),
              current.t('documents.emptyAdminHint').replaceAll('&', '&amp;'),
            );
            assert.equal(addButtons(output).length, 1);
            const header = output.match(/<header\b[^>]*>[\s\S]*?<\/header>/)?.[0];
            assert.equal(addButtons(header).length, 1);
          },
        );

        await t.test('admin with a filtered empty result sees no empty-library hint', (t) => {
          const documents = createOwner(t, [], 'missing');
          const output = render(View, { props: { documents, canAdmin: true } }).body;
          assert.ok(output.includes(current.t('documents.noResults')));
          assert.ok(!output.includes(current.t('documents.emptyAdminHint')));
          assert.equal(addButtons(output).length, 1);
        });
      });
    }
  } finally {
    await server.close();
  }
});
