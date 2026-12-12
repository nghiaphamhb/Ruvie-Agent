import assert from 'node:assert/strict';
import test from 'node:test';
import { fileURLToPath } from 'node:url';
import { createServer } from 'vite';
import { svelte } from '@sveltejs/vite-plugin-svelte';

function titleInput(html) {
  const input = html
    .match(/<input\b(?:[^">]|"[^"]*")*>/g)
    ?.find((tag) => /\bid="upload-title"/.test(tag));
  assert.ok(input, 'The title input must be rendered');
  return input;
}

test('upload panel renders localized drafts and accessible validation errors', async (t) => {
  const server = await createServer({
    root: fileURLToPath(new URL('../', import.meta.url)),
    cacheDir: fileURLToPath(new URL('../dist/.documents-upload-panel-test-cache', import.meta.url)),
    configFile: false,
    plugins: [svelte()],
    server: { middlewareMode: true, hmr: false, ws: false },
    appType: 'custom',
  });
  try {
    const { default: Panel } = await server.ssrLoadModule(
      '/src/lib/features/documents/DocumentUploadPanel.svelte',
    );
    const { createDocumentsState, UPLOAD_ACCEPT } = await server.ssrLoadModule(
      '/src/lib/features/documents/documents-state.svelte.ts',
    );
    const { default: UploadDialog } = await server.ssrLoadModule(
      '/src/lib/features/documents/DocumentUploadDialog.svelte',
    );
    const { render } = await server.ssrLoadModule('svelte/server');
    const { initI18n, setLocale, i18n } = await server.ssrLoadModule('/src/lib/i18n/index.ts');
    await initI18n();

    await t.test('sending locks the form, footer and dialog close control', async (t) => {
      await setLocale('en-US');
      const documents = createDocumentsState({ csrfToken: 'csrf', onexpired() {} });
      t.after(() => documents.dispose());
      documents.library = { type: 'company' };
      documents.openUpload({ type: 'company', project: null });
      t.mock.method(
        globalThis,
        'fetch',
        (_url, { signal }) =>
          new Promise((_resolve, reject) => {
            signal.addEventListener('abort', () =>
              reject(new DOMException('Aborted', 'AbortError')),
            );
          }),
      );
      documents.openUpload({ type: 'company', project: null });
      documents.selectFiles([new File(['guide'], 'guide.txt', { type: 'text/plain' })]);
      void documents.submitUpload();
      const html = render(Panel, {
        props: { documents, targets: [{ type: 'company', project: null }] },
      }).body;
      assert.match(html, /<form\b[^>]*aria-busy="true"/);
      assert.match(html, /<fieldset\b[^>]*\sdisabled/);
      const footer = html.match(/<footer\b[^>]*>[\s\S]*?<\/footer>/)[0];
      assert.equal((footer.match(/<button\b[^>]*\sdisabled/g) ?? []).length, 2);
      assert.ok(footer.includes('Uploading…'));
      const dialog = render(UploadDialog, {
        props: { documents, targets: [{ type: 'company', project: null }] },
      }).body;
      const header = dialog.match(/<header\b[^>]*>[\s\S]*?<\/header>/)[0];
      assert.match(header, /<button\b[^>]*\sdisabled/);
    });

    for (const [status, code] of [
      [null, null],
      [403, 'upload_failed'],
      [404, 'service_unavailable'],
      [422, 'validation_error'],
    ]) {
      await t.test(`panel renders the translated ${code ?? 'unknown'} notice`, async (t) => {
        await setLocale('en-US');
        let current;
        const off = i18n.subscribe((value) => {
          current = value;
        });
        off();
        const documents = createDocumentsState({ csrfToken: 'csrf', onexpired() {} });
        t.after(() => documents.dispose());
        documents.library = { type: 'company' };
        documents.openUpload({ type: 'company', project: null });
        documents.selectFiles([new File(['guide'], 'guide.txt', { type: 'text/plain' })]);
        t.mock.method(globalThis, 'fetch', async () => {
          if (status === null) throw new TypeError('offline');
          return Response.json({}, { status });
        });
        await documents.submitUpload();
        const html = render(Panel, {
          props: { documents, targets: [{ type: 'company', project: null }] },
        }).body;
        const message = current.t(
          code ? 'documents.upload.errors.' + code : 'documents.upload.unknown',
        );
        assert.ok(html.includes(message.replaceAll('&', '&amp;').replaceAll('<', '&lt;')));
        assert.match(html, /role="alert"/);
      });
    }

    await t.test('vi-VN empty draft renders a single drop button without a file row', async (t) => {
      const documents = createDocumentsState({ onexpired() {} });
      t.after(() => documents.dispose());
      documents.library = { type: 'company' };
      documents.openUpload({ type: 'company', project: null });
      await setLocale('vi-VN');
      const html = render(Panel, {
        props: { documents, targets: [{ type: 'company', project: null }] },
      }).body;
      for (const text of [
        'Phạm vi',
        'Kho công ty - người dùng trong công ty có thể đọc',
        'Kéo một file vào đây hoặc chọn file',
        'Tên tài liệu',
        'Tải lên kho',
      ]) {
        assert.ok(html.includes(text), text);
      }
      const fileInputs = html.match(/<input\b[^>]*\btype="file"[^>]*>/g) ?? [];
      assert.equal(fileInputs.length, 1);
      assert.equal(fileInputs[0].match(/\baccept="([^"]*)"/)?.[1], UPLOAD_ACCEPT);
      assert.doesNotMatch(fileInputs[0], /\smultiple(?:\s|=|\/?>)/);
      const dropButtons = [
        ...html.matchAll(/<button\b[^>]*class="[^"]*\bdrop\b[^"]*"[^>]*>[\s\S]*?<\/button>/g),
      ];
      assert.equal(dropButtons.length, 1);
      const drop = dropButtons[0][0];
      assert.match(drop, /\sdata-dialog-initial-focus(?:\s|=|>)/);
      assert.match(drop, /aria-label="Kéo một file vào đây hoặc chọn file"/);
      assert.match(drop, /aria-describedby="upload-file-help"/);
      assert.match(drop, /<small\b[^>]*id="upload-file-help"[^>]*>[^<]+<\/small>/);
      assert.match(html, /<\/button>\s*<input\b[^>]*type="file"/);
      assert.doesNotMatch(html, /role="group"/);
      assert.doesNotMatch(html, /<button\b[^>]*>\s*Chọn file\s*<\/button>/);
      const scope = html.match(/<p\b[^>]*class="[^"]*\bscope\b[^>]*>[\s\S]*?<\/p>/)?.[0];
      assert.ok(scope);
      assert.match(scope, /<svg\b[^>]*aria-hidden="true"/);
      assert.match(scope, /<span\b[^>]*class="[^"]*\bsr-only\b[^"]*"[^>]*>Phạm vi:\s*<\/span>/);
      const footer = html.match(/<footer\b[^>]*>[\s\S]*?<\/footer>/)?.[0];
      assert.ok(footer);
      assert.match(footer, /<button\b[^>]*class="[^"]*\btext-button\b[^>]*>\s*Hủy\s*<\/button>/);
      const submit = footer.match(/<button\b[^>]*type="submit"[^>]*>[\s\S]*?<\/button>/)?.[0];
      assert.ok(submit?.includes('Tải lên kho'));
      assert.match(submit, /<svg\b[^>]*aria-hidden="true"/);
      assert.match(html, /<form\b[^>]*\snovalidate(?:\s|=|>)/);
      assert.doesNotMatch(html, /class="[^"]*\bfile-row\b/);
      assert.ok(!html.includes('Bỏ file'));
      assert.doesNotMatch(html, /\brole="alert"/);
      for (const text of ['Project', 'Phần mềm', 'Phiên bản']) {
        assert.ok(!html.includes(text), `The upload form must not mention ${text}`);
      }
    });

    await t.test('en-US selected file escapes its name and suggested title', async (t) => {
      const documents = createDocumentsState({ onexpired() {} });
      t.after(() => documents.dispose());
      documents.library = { type: 'company' };
      documents.openUpload({ type: 'company', project: null });
      await setLocale('en-US');
      const file = new File(['pdf'], '<img src=x onerror=alert(1)>.pdf', {
        type: 'application/pdf',
      });
      documents.selectFiles([file]);
      const html = render(Panel, {
        props: { documents, targets: [{ type: 'company', project: null }] },
      }).body;
      assert.match(html, /&lt;img src=x onerror=alert\(1\)(?:>|&gt;)\.pdf/);
      const fileRow = html.match(
        /<div\b[^>]*class="[^"]*\bfile-row\b[^>]*>[\s\S]*?<\/button>\s*<\/div>/,
      )?.[0];
      assert.ok(fileRow);
      assert.match(fileRow, /<small\b[^>]*>3 B<\/small>/);
      const remove = fileRow.match(
        /<button\b[^>]*aria-label="Remove file"[^>]*>[\s\S]*?<\/button>/,
      )?.[0];
      assert.ok(remove);
      assert.match(remove, /title="Remove file"/);
      assert.match(remove, /<svg\b[^>]*aria-hidden="true"/);
      assert.equal(remove.replace(/<[^>]*>/g, '').trim(), '');
      assert.match(titleInput(html), /\bvalue="&lt;img src=x onerror=alert\(1\)(?:>|&gt;)"/);
      assert.doesNotMatch(html, /<img src=x/);
    });

    await t.test(
      'ru-RU multiple-file error describes the drop button and keeps the file',
      async (t) => {
        const documents = createDocumentsState({ onexpired() {} });
        t.after(() => documents.dispose());
        documents.library = { type: 'company' };
        documents.openUpload({ type: 'company', project: null });
        await setLocale('ru-RU');
        const fileA = new File(['guide'], 'previous-guide.pdf', { type: 'application/pdf' });
        const fileB = new File(['other'], 'other.pdf', { type: 'application/pdf' });
        documents.selectFiles([fileA]);
        documents.selectFiles([fileA, fileB]);
        const html = render(Panel, {
          props: { documents, targets: [{ type: 'company', project: null }] },
        }).body;
        const error = html.match(
          /<([a-z][\w-]*)\b[^>]*\bid="upload-file-error"[^>]*>[\s\S]*?<\/\1>/,
        )?.[0];
        assert.ok(error, 'The file error element must be rendered');
        assert.match(error, /\brole="alert"/);
        assert.ok(error.includes('Можно выбрать только один файл. Предыдущий файл сохранён.'));
        const drop = html.match(/<button\b[^>]*class="[^"]*\bdrop\b[^>]*>/)?.[0];
        assert.ok(drop, 'The drop button must be rendered');
        assert.match(drop, /aria-label="Перетащите сюда один файл или выберите файл"/);
        assert.match(drop, /\baria-describedby="upload-file-help upload-file-error"/);
        assert.ok(html.includes('previous-guide.pdf'));
      },
    );

    await t.test(
      'vi-VN empty draft validation renders both errors and title associations',
      async (t) => {
        const documents = createDocumentsState({ onexpired() {} });
        t.after(() => documents.dispose());
        documents.library = { type: 'company' };
        documents.openUpload({ type: 'company', project: null });
        await setLocale('vi-VN');
        documents.validateDraft();
        const html = render(Panel, {
          props: { documents, targets: [{ type: 'company', project: null }] },
        }).body;
        assert.ok(html.includes('Hãy chọn một file.'));
        assert.ok(html.includes('Hãy nhập tên tài liệu.'));
        const input = titleInput(html);
        assert.match(input, /\baria-invalid="true"/);
        assert.match(input, /\baria-describedby="upload-title-error"/);
      },
    );

    await t.test('an unvalidated title is valid and has no error description', async (t) => {
      const documents = createDocumentsState({ onexpired() {} });
      t.after(() => documents.dispose());
      documents.library = { type: 'company' };
      documents.openUpload({ type: 'company', project: null });
      await setLocale('vi-VN');
      const html = render(Panel, {
        props: { documents, targets: [{ type: 'company', project: null }] },
      }).body;
      const input = titleInput(html);
      assert.match(input, /\baria-invalid="false"/);
      assert.doesNotMatch(input, /\saria-describedby(?:\s|=|\/?>)/);
    });

    await t.test(
      'Cancel is rendered and closing upload keeps the selected file and edited title',
      async (t) => {
        const documents = createDocumentsState({ onexpired() {} });
        t.after(() => documents.dispose());
        documents.library = { type: 'company' };
        documents.openUpload({ type: 'company', project: null });
        await setLocale('en-US');
        const file = new File(['guide'], 'guide.txt', { type: 'text/plain' });
        documents.openUpload({ type: 'company', project: null });
        documents.selectFiles([file]);
        documents.setTitle('My retained guide');
        const html = render(Panel, {
          props: { documents, targets: [{ type: 'company', project: null }] },
        }).body;
        assert.match(html, /<footer\b[^>]*>[\s\S]*?<button\b[^>]*>\s*Cancel\s*<\/button>/);
        documents.closeUpload();
        assert.equal(documents.uploadOpen, false);
        assert.equal(documents.draftFile, file);
        assert.equal(documents.draftTitle, 'My retained guide');
        const closed = render(Panel, {
          props: { documents, targets: [{ type: 'company', project: null }] },
        }).body;
        assert.ok(closed.includes('guide.txt'));
        assert.match(titleInput(closed), /value="My retained guide"/);
      },
    );
  } finally {
    await server.close();
  }
});
