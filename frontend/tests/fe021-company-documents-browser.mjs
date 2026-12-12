/** Exercise the built Documents UI with isolated HTTP fixtures. */
import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import { readFile, mkdir } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';
import path from 'node:path';

const require = createRequire(import.meta.url);
const { chromium } = require(process.env.RUVIE_PLAYWRIGHT_PATH || 'playwright');
const root = fileURLToPath(new URL('../dist/', import.meta.url));
const downloadFixtures = new Map();
const server = createServer(async (req, res) => {
  const fixture = downloadFixtures.get(req.url);
  if (fixture) {
    fixture.requests++;
    res.writeHead(200, {
      'Content-Type': fixture.mimeType,
      'Content-Disposition': `attachment; filename="${fixture.filename}"`,
    });
    return res.end('F027 Office download HTTP fixture');
  }
  const pathname = new URL(req.url, 'http://localhost').pathname;
  const target = path.resolve(root, '.' + (pathname === '/' ? '/index.html' : pathname));
  if (!target.startsWith(path.resolve(root) + path.sep)) return res.writeHead(403).end();
  try {
    res.setHeader(
      'Content-Type',
      {
        '.html': 'text/html',
        '.js': 'text/javascript',
        '.css': 'text/css',
        '.png': 'image/png',
        '.svg': 'image/svg+xml',
      }[path.extname(target)] || 'application/octet-stream',
    );
    res.end(await readFile(target));
  } catch {
    res.writeHead(404).end();
  }
});
await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
const origin = `http://127.0.0.1:${server.address().port}`;
let browser;
let checks = 0;
const errors = [];
const row = (id, title) => ({
  document_id: id,
  title,
  original_filename: 'guide.txt',
  mime_type: 'text/plain',
  size_bytes: 10,
  status: 'ready',
  uploaded_at: '2026-12-06T09:00:00Z',
  uploader: { id: 'admin', display_name: 'Library Admin' },
  error_code: null,
  library: { type: 'company', project: null },
});
try {
  browser = await chromium.launch({
    headless: true,
    executablePath: process.env.RUVIE_BROWSER_PATH || undefined,
  });
  await mkdir(new URL('../../logs/fe021/', import.meta.url), { recursive: true });
  for (const locale of ['vi-VN', 'en-US', 'ru-RU']) {
    const readerCatalog = JSON.parse(
      await readFile(
        new URL(`../src/lib/i18n/locales/${locale}/translation.json`, import.meta.url),
        'utf8',
      ),
    );
    const context = await browser.newContext({ viewport: { width: 1366, height: 768 }, locale });
    const page = await context.newPage();
    page.setDefaultTimeout(7000);
    page.on('pageerror', (error) => errors.push(error.message));
    await page.addInitScript((locale) => localStorage.setItem('ruvie.ui.locale', locale), locale);
    const requests = [];
    let mode = 'normal';
    await page.route('**/*', async (route) => {
      const url = new URL(route.request().url());
      const api = url.pathname;
      if (!/^\/(auth|admin|projects|documents|models|llm|conversations)(\/|$)/.test(api))
        return route.continue();
      const json = (data, status = 200) =>
        route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(data) });
      if (api === '/auth/setup') return json({ requires_initial_admin: false });
      if (api === '/auth/session')
        return json({
          user: { id: 'reader', system_role: 'user', display_name: 'Reader' },
          csrf_token: 'csrf',
        });
      if (api === '/auth/presence') return json({});
      if (api === '/projects') return json({ items: [] });
      if (api === '/conversations') return json({ items: [], next_cursor: null });
      if (api === '/models')
        return json({
          models: [{ id: 'one', name: 'Model' }],
          selected_model_id: 'one',
          selection_required: false,
        });
      if (api === '/llm/connection')
        return json({ configured: false, configuration_version: 1, selected_model_id: 'one' });
      if (api === '/documents') {
        requests.push({
          query: url.searchParams.get('query'),
          status: url.searchParams.get('status'),
          cursor: url.searchParams.get('cursor'),
        });
        if (mode === 'error') return json({ detail: { code: 'PRIVATE' } }, 503);
        if (mode === 'expired') return json({ detail: { code: 'authentication_required' } }, 401);
        if (mode === 'empty' || url.searchParams.get('query') === 'nothing')
          return json({ items: [], next_cursor: null });
        if (url.searchParams.get('cursor'))
          return json({
            items: [
              row('one', 'Updated guide'),
              { ...row('two', 'VPN second guide'), uploader: null },
            ],
            next_cursor: null,
          });
        return json({ items: [row('one', 'VPN guide')], next_cursor: 'page-2' });
      }
      return json({}, 404);
    });
    await page.goto(`${origin}/?view=documents`);
    const section = page.locator('section[aria-labelledby="documents-heading"]');
    await page
      .getByRole('heading', { name: readerCatalog['documents.tableCaption'], exact: true })
      .waitFor();
    await section.locator('tbody tr').waitFor();
    // FE024: Documents opens on "All", which adds the Library column after the title.
    assert.equal(await section.locator('th').count(), 6);
    assert.equal(await section.locator('td').nth(4).textContent(), 'Library Admin');
    assert.equal(await section.locator('th').last().locator('.sr-only').count(), 1);
    const titleLink = section.locator('a.title-text');
    assert.equal(await titleLink.getAttribute('href'), '/documents/one/content');
    assert.equal(await titleLink.getAttribute('target'), '_blank');
    assert.equal(await titleLink.getAttribute('rel'), 'noopener noreferrer');
    const downloadLink = section.locator('a.icon-action');
    assert.equal(await downloadLink.getAttribute('href'), '/documents/one/content?download=1');
    assert.notEqual(await downloadLink.getAttribute('download'), null);
    await context.route('**/documents/one/content', (route) =>
      route.fulfill({ contentType: 'text/plain', body: 'Fixture document content' }),
    );
    const [opened] = await Promise.all([context.waitForEvent('page'), titleLink.click()]);
    await opened.waitForURL(`${origin}/documents/one/content`);
    assert.equal(await opened.locator('body').textContent(), 'Fixture document content');
    await opened.close();
    checks++;
    assert.equal(await page.locator('.upload-form').count(), 0);
    const reload = section.getByRole('button', {
      name: readerCatalog['common.reload'],
      exact: true,
    });
    const clearFilters = section.getByRole('button', {
      name: readerCatalog['documents.clearFilters'],
      exact: true,
    });
    assert.equal(await clearFilters.count(), 0);
    assert.equal(
      await section
        .getByRole('button', { name: readerCatalog['documents.addDocument'], exact: true })
        .count(),
      0,
    );
    assert.equal(await section.locator('input[type="file"]').count(), 0);
    assert.equal(await section.locator('dialog[open]').count(), 0);
    assert.equal(await section.locator('button.icon-action.delete').count(), 0);
    // URL restoration intentionally does not move focus in WorkspacePage.
    await page.locator('#documents-heading').focus();
    assert.equal(
      await page
        .locator('#documents-heading')
        .evaluate((element) => element === document.activeElement),
      true,
    );
    checks++;

    const search = section.getByRole('searchbox');
    assert.equal(await search.getAttribute('placeholder'), readerCatalog['documents.searchLabel']);
    await search.fill('VPN');
    assert.equal(await clearFilters.count(), 1);
    assert.equal(await clearFilters.isEnabled(), true);
    await section.locator('tbody tr').waitFor();
    assert.equal(await section.locator('select').count(), 0);
    await section
      .getByRole('button', { name: readerCatalog['documents.columns.status'], exact: true })
      .click();
    await page
      .getByRole('menuitemradio', { name: readerCatalog['upload.status.ready'], exact: true })
      .click();
    await section
      .getByRole('button', { name: readerCatalog['upload.status.ready'], exact: true })
      .waitFor();
    await section.locator('tbody tr').waitFor();
    assert.deepEqual(requests.at(-1), { query: 'VPN', status: 'ready', cursor: null });
    await section.locator('.footer button').click();
    await section.getByText('VPN second guide', { exact: true }).waitFor();
    assert.equal(await section.locator('tbody tr').count(), 2);
    assert.deepEqual(requests.at(-1), { query: 'VPN', status: 'ready', cursor: 'page-2' });
    assert.equal(await section.locator('.footer button').count(), 0);
    checks++;

    await page.locator('.sidebar-brand').click();
    const before = requests.length;
    await page
      .getByRole('navigation')
      .getByRole('button', {
        name: readerCatalog['nav.documents'],
        exact: true,
      })
      .click();
    await section.locator('tbody tr').first().waitFor();
    assert.equal(await search.inputValue(), 'VPN');
    assert.equal(
      await section
        .getByRole('button', { name: readerCatalog['upload.status.ready'], exact: true })
        .count(),
      1,
    );
    assert.equal(await section.locator('tbody tr').count(), 2);
    assert.equal(requests.length, before);
    checks++;

    mode = 'error';
    await reload.click();
    await section.getByRole('alert').waitFor();
    assert.equal(await section.locator('tbody tr').count(), 2);
    assert.ok(!(await section.textContent()).includes('PRIVATE'));
    if (locale === 'en-US') {
      await page.screenshot({
        path: fileURLToPath(new URL('../../logs/fe021/documents-list-error.png', import.meta.url)),
        fullPage: true,
      });
    }
    mode = 'normal';
    await section.getByRole('alert').getByRole('button').click();
    await section.getByText('VPN guide', { exact: true }).waitFor();
    assert.equal(await section.getByRole('alert').count(), 0);
    checks++;

    await search.fill('nothing');
    await section.locator('.empty').waitFor();
    assert.equal(
      await section
        .getByRole('button', { name: readerCatalog['upload.status.ready'], exact: true })
        .count(),
      1,
    );
    await clearFilters.click();
    await section.locator('tbody tr').waitFor();
    assert.equal(await search.inputValue(), '');
    assert.equal(
      await section
        .getByRole('button', { name: readerCatalog['documents.columns.status'], exact: true })
        .count(),
      1,
    );
    assert.deepEqual(requests.at(-1), { query: null, status: null, cursor: null });
    assert.equal(await clearFilters.count(), 0);
    checks++;

    for (const colorScheme of ['light', 'dark']) {
      for (const viewport of [
        { width: 1024, height: 768 },
        { width: 1366, height: 768 },
      ]) {
        await page.emulateMedia({ colorScheme, reducedMotion: 'reduce' });
        await page.setViewportSize(viewport);
        await page.evaluate(() => document.fonts.ready);
        assert.ok(
          await section.evaluate((element) => element.scrollWidth <= element.clientWidth + 1),
        );
        assert.ok(
          await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1),
        );
        if (locale === 'en-US' && viewport.width === 1366) {
          await page.screenshot({
            path: fileURLToPath(
              new URL(`../../logs/fe021/documents-list-${colorScheme}.png`, import.meta.url),
            ),
            fullPage: true,
          });
        }
        checks++;
      }
    }
    await mkdir(new URL('../../logs/fe021/', import.meta.url), { recursive: true });
    await page.screenshot({
      path: fileURLToPath(new URL(`../../logs/fe021/documents-${locale}.png`, import.meta.url)),
      fullPage: true,
    });
    mode = 'empty';
    await reload.click();
    await section.locator('.empty').waitFor();
    assert.equal(await section.getByRole('alert').count(), 0);
    mode = 'expired';
    await reload.click();
    await page.locator('.workspace-shell').waitFor({ state: 'detached' });
    checks++;
    await context.close();
  }

  console.log(`Documents reader browser: ${checks} checks passed, 0 failed, 0 skipped`);
  let deleteChecks = 0;
  for (const locale of ['vi-VN', 'en-US', 'ru-RU']) {
    const catalog = JSON.parse(
      await readFile(
        new URL(`../src/lib/i18n/locales/${locale}/translation.json`, import.meta.url),
        'utf8',
      ),
    );
    for (const colorScheme of ['light', 'dark']) {
      const context = await browser.newContext({
        viewport: { width: 1366, height: 768 },
        locale,
        colorScheme,
        reducedMotion: 'reduce',
      });
      try {
        const page = await context.newPage();
        page.setDefaultTimeout(7000);
        page.on('pageerror', (error) => errors.push(error.message));
        await page.addInitScript(
          (locale) => localStorage.setItem('ruvie.ui.locale', locale),
          locale,
        );
        let items = [row('delete /?#', 'Delete guide')];
        let result = 'held';
        let releaseDelete;
        const deletes = [];
        await page.route('**/*', async (route) => {
          const request = route.request();
          const api = new URL(request.url()).pathname;
          if (!/^\/(auth|admin|projects|documents|models|llm|conversations)(\/|$)/.test(api))
            return route.continue();
          const json = (data, status = 200) =>
            route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(data) });
          if (api === '/auth/setup') return json({ requires_initial_admin: false });
          if (api === '/auth/session')
            return json({
              user: { id: 'delete-admin', system_role: 'admin', display_name: 'Admin' },
              csrf_token: 'csrf',
            });
          if (api === '/auth/presence') return json({});
          if (api === '/projects') return json({ items: [] });
          if (api === '/conversations') return json({ items: [], next_cursor: null });
          if (api === '/models')
            return json({
              models: [{ id: 'one', name: 'Model' }],
              selected_model_id: 'one',
              selection_required: false,
            });
          if (api === '/llm/connection')
            return json({ configured: false, configuration_version: 1, selected_model_id: 'one' });
          if (api === '/documents') return json({ items, next_cursor: null });
          if (request.method() === 'DELETE') {
            deletes.push(request);
            assert.equal(api, '/admin/documents/delete%20%2F%3F%23');
            assert.equal(request.headers()['x-csrf-token'], 'csrf');
            if (result === 'failure') return json({ detail: { code: 'PRIVATE SQL' } }, 500);
            if (result === 'csrf') return json({ detail: { code: 'csrf_invalid' } }, 403);
            if (result === 'admin') return json({ detail: { code: 'admin_required' } }, 403);
            if (result === 'gone') {
              items = [];
              return json({ detail: { code: 'document_not_found' } }, 404);
            }
            return new Promise((resolve) => {
              releaseDelete = async () => {
                items = [];
                await route.fulfill({ status: 204 });
                resolve();
              };
            });
          }
          return json({}, 404);
        });
        const section = page.locator('section[aria-labelledby="documents-heading"]');
        const dialog = page.locator('dialog.document-delete-dialog[open]');
        const start = async () => {
          await page.goto(`${origin}/?view=documents`);
          await section.locator('button.icon-action.delete').click();
          await dialog.waitFor();
          assert.equal(await dialog.getAttribute('aria-label'), catalog['documents.delete.title']);
          assert.equal(
            (await dialog.locator('.description').textContent()).trim(),
            catalog['documents.delete.description'].replace('{{title}}', 'Delete guide'),
          );
          assert.equal(
            (await dialog.locator('.warning').textContent()).trim(),
            catalog['documents.delete.citationWarning'],
          );
        };
        await start();
        await dialog.getByRole('button', { name: catalog['admin.cancel'], exact: true }).click();
        await dialog.waitFor({ state: 'hidden' });
        assert.equal(deletes.length, 0);
        assert.equal(await section.locator('tbody tr').count(), 1);
        deleteChecks++;

        await section.locator('button.icon-action.delete').click();
        const confirm = dialog.getByRole('button', {
          name: catalog['documents.delete.confirm'],
          exact: true,
        });
        assert.equal(
          await dialog.evaluate((element) => getComputedStyle(element).borderRadius),
          '4px',
        );
        assert.equal(
          await confirm.evaluate((element) => getComputedStyle(element).borderRadius),
          '8px',
        );
        assert.equal(
          await confirm.evaluate((element) => getComputedStyle(element).backgroundColor),
          'rgb(185, 28, 28)',
        );
        await Promise.all([
          page.waitForRequest((request) => request.method() === 'DELETE'),
          confirm.click(),
        ]);
        for (const button of await dialog.locator('button').all())
          assert.equal(await button.isDisabled(), true);
        await page.keyboard.press('Escape');
        assert.equal(await dialog.isVisible(), true);
        await releaseDelete();
        await dialog.waitFor({ state: 'hidden' });
        await section.locator('.empty').waitFor();
        await page
          .getByText(catalog['documents.delete.deleted'].replace('{{title}}', 'Delete guide'), {
            exact: true,
          })
          .waitFor();
        assert.equal(deletes.length, 1);
        assert.equal(await section.locator('tbody tr').count(), 0);
        deleteChecks++;

        for (const [mode, code] of [
          ['failure', 'delete_failed'],
          ['csrf', 'session_check'],
        ]) {
          items = [row('delete /?#', 'Delete guide')];
          result = mode;
          await start();
          await confirm.click();
          await dialog.getByRole('alert').waitFor();
          assert.equal(
            (await dialog.getByRole('alert').textContent()).trim(),
            catalog[`documents.delete.errors.${code}`],
          );
          assert.equal(await confirm.isEnabled(), true);
          assert.equal(await section.locator('tbody tr').count(), 1);
          assert.ok(!(await dialog.textContent()).includes('PRIVATE'));
          deleteChecks++;
        }
        result = 'gone';
        await confirm.click();
        await dialog.waitFor({ state: 'hidden' });
        await section.locator('.empty').waitFor();
        await page
          .getByText(catalog['documents.delete.gone'].replace('{{title}}', 'Delete guide'), {
            exact: true,
          })
          .waitFor();
        deleteChecks++;

        items = [row('delete /?#', 'Delete guide')];
        result = 'admin';
        await start();
        await confirm.click();
        await dialog.waitFor({ state: 'hidden' });
        assert.equal(await section.locator('tbody tr').count(), 1);
        deleteChecks++;
        console.log(`PASS delete dialog: ${locale} ${colorScheme}`);
      } finally {
        await context.close();
      }
    }
  }
  console.log(`Documents delete browser: ${deleteChecks} checks passed, 0 failed, 0 skipped`);
  assert.deepEqual(errors, [], 'Reader and delete scenarios must have no page errors');

  const adminFailures = [];
  let adminChecks = 0;
  let formatChecks = 0;
  for (const locale of ['vi-VN', 'en-US', 'ru-RU']) {
    const catalog = JSON.parse(
      await readFile(
        new URL(`../src/lib/i18n/locales/${locale}/translation.json`, import.meta.url),
        'utf8',
      ),
    );
    for (const colorScheme of ['light', 'dark']) {
      for (const viewport of [
        { width: 1024, height: 768 },
        { width: 1366, height: 768 },
      ]) {
        const scenario = `${locale} ${colorScheme} ${viewport.width}x${viewport.height}`;
        const context = await browser.newContext({
          viewport,
          locale,
          colorScheme,
          reducedMotion: 'reduce',
        });
        try {
          const page = await context.newPage();
          page.setDefaultTimeout(7000);
          page.on('pageerror', (error) => errors.push(`${scenario}: ${error.message}`));
          await page.addInitScript(
            (locale) => localStorage.setItem('ruvie.ui.locale', locale),
            locale,
          );
          const requests = [];
          let emptyLibrary = false;
          let uploadMode = 'held';
          let releaseUpload;
          let uploadNumber = 0;
          let statusRound = 0;
          const uploaded = [];
          const trackingPlans = new Map();
          const statusRequests = [];
          let sessionRole = 'admin';
          let holdSession = false;
          let releaseSession;
          await page.route('**/*', async (route) => {
            const request = route.request();
            const url = new URL(request.url());
            const api = url.pathname;
            if (!/^\/(auth|admin|projects|documents|models|llm|conversations)(\/|$)/.test(api))
              return route.continue();
            requests.push({ method: request.method(), url: request.url() });
            const json = (data, status = 200) =>
              route.fulfill({
                status,
                contentType: 'application/json',
                body: JSON.stringify(data),
              });
            if (api === '/admin/documents/company' && request.method() === 'POST') {
              uploadNumber++;
              if (uploadMode === 'admin_required' || uploadMode === 'csrf_invalid')
                return json({ detail: { code: uploadMode } }, 403);
              if (uploadMode === 'network') return route.abort('failed');
              assert.equal(request.headers()['x-csrf-token'], 'csrf');
              const body = request.postDataBuffer().toString('utf8');
              const requestId = body.match(/name="request_id"\r\n\r\n([^\r]+)/)?.[1];
              assert.ok(requestId, 'Multipart request_id must be present');
              const acceptedTitle = body.match(/name="title"\r\n\r\n([^\r]+)/)?.[1];
              assert.ok(acceptedTitle, 'Multipart title must be present');
              const acceptedFile = body.match(
                /name="file"; filename="([^"]+)"\r\nContent-Type: ([^\r]+)\r\n\r\n/,
              );
              assert.ok(acceptedFile, 'Multipart file name and MIME type must be present');
              const accepted = {
                ...row(`uploaded-${uploadNumber}`, acceptedTitle),
                original_filename: acceptedFile[1],
                mime_type: acceptedFile[2],
                status: 'pending',
              };
              downloadFixtures.set(`/documents/${accepted.document_id}/content?download=1`, {
                filename: acceptedFile[1],
                mimeType: acceptedFile[2],
                requests: 0,
              });
              const send = async () => {
                uploaded.push(accepted);
                await json({ request_id: requestId, document: accepted }, 202);
              };
              if (uploadMode === 'held')
                return new Promise((resolve) => {
                  releaseUpload = async () => {
                    await send();
                    resolve();
                  };
                });
              return send();
            }
            if (/^\/documents\/uploaded-\d+\/content$/.test(api)) {
              assert.equal(url.searchParams.get('download'), '1');
              return route.continue();
            }
            if (/^\/documents\/uploaded-\d+\/status$/.test(api)) {
              const document = uploaded.find((item) => item.document_id === api.split('/')[2]);
              const plan = trackingPlans.get(document.document_id);
              document.status = plan
                ? !plan.enabled
                  ? 'pending'
                  : ++plan.round === 1
                    ? 'running'
                    : (plan.terminal ?? 'ready')
                : ++statusRound === 1
                  ? 'running'
                  : 'ready';
              statusRequests.push({
                id: document.document_id,
                status: document.status,
                documentsMounted: (await page.locator('#documents-heading').count()) > 0,
              });
              return json({
                document_id: document.document_id,
                status: document.status,
                error_code: null,
              });
            }
            if (api === '/auth/setup') return json({ requires_initial_admin: false });
            if (api === '/auth/session') {
              const session = () =>
                json({
                  user: {
                    id: 'upload-admin',
                    system_role: sessionRole,
                    display_name: 'Upload Admin',
                  },
                  csrf_token: 'csrf',
                });
              if (holdSession)
                return new Promise((resolve) => {
                  releaseSession = async () => {
                    await session();
                    resolve();
                  };
                });
              return session();
            }
            if (api === '/auth/presence') return json({});
            if (api === '/projects') return json({ items: [] });
            if (api === '/conversations') return json({ items: [], next_cursor: null });
            if (api === '/models')
              return json({
                models: [{ id: 'one', name: 'Model' }],
                selected_model_id: 'one',
                selection_required: false,
              });
            if (api === '/llm/connection')
              return json({
                configured: false,
                configuration_version: 1,
                selected_model_id: 'one',
              });
            if (api === '/documents' && request.method() === 'GET')
              return json({
                items: url.searchParams.get('query')
                  ? []
                  : [...uploaded, ...(emptyLibrary ? [] : [row('one', 'VPN guide')])],
                next_cursor: null,
              });
            return json({}, 404);
          });

          const tokens = [
            'fe021-private-guide.txt',
            'fe021-private-guide',
            'fe021-private-replacement.txt',
            'fe021-private-replacement',
            'FE021 private edited title',
            'empty-private.txt',
            'unsupported-private.docm',
            'drop-private-a.txt',
            'drop-private-b.txt',
          ];
          const assertDraftIsPrivate = async () => {
            const snapshot = await page.evaluate(() => ({
              local: Object.entries(localStorage),
              session: Object.entries(sessionStorage),
              url: decodeURIComponent(location.href),
            }));
            for (const token of tokens) {
              for (const storage of ['local', 'session']) {
                for (const [key, value] of snapshot[storage]) {
                  assert.ok(!key.includes(token), `${scenario}: ${storage} key contains ${token}`);
                  assert.ok(
                    !value.includes(token),
                    `${scenario}: ${storage} value contains ${token}`,
                  );
                }
              }
              assert.ok(!snapshot.url.includes(token), `${scenario}: URL contains ${token}`);
            }
          };
          const assertNoOverflow = async () => {
            assert.equal(
              await page.evaluate(
                () => document.documentElement.scrollWidth <= document.documentElement.clientWidth,
              ),
              true,
              `${scenario}: page must not overflow horizontally`,
            );
          };

          await page.goto(`${origin}/?view=documents`);
          const section = page.locator('section[aria-labelledby="documents-heading"]');
          const assertControlSizes = async () => {
            const controls = await section
              .locator('button:visible,input:visible')
              .evaluateAll((elements) =>
                elements.map((element) => {
                  const rect = element.getBoundingClientRect();
                  return {
                    name:
                      element.getAttribute('aria-label') ||
                      element.textContent.trim() ||
                      element.id,
                    width: rect.width,
                    height: rect.height,
                  };
                }),
              );
            assert.ok(controls.length > 0);
            for (const control of controls) {
              assert.ok(
                control.width >= 43.99 && control.height >= 43.99,
                `${scenario}: button/input must be at least 44x44: ${JSON.stringify(control)}`,
              );
            }
          };
          await section.locator('tbody tr').waitFor();
          assert.equal(
            await page.locator('.workspace-shell').getAttribute('data-theme'),
            colorScheme,
          );
          assert.equal(
            await page.evaluate(() => matchMedia('(prefers-reduced-motion: reduce)').matches),
            true,
          );
          await assertNoOverflow();
          await assertControlSizes();
          const add = section.getByRole('button', {
            name: catalog['documents.addDocument'],
            exact: true,
          });
          assert.equal(await add.count(), 1);
          const dialog = section.locator('dialog.document-upload-dialog');
          const openCompanyUpload = async () => {
            await add.click();
            const target = dialog.locator('#upload-target');
            if (await target.count()) await target.selectOption('company');
          };
          const drop = dialog.getByRole('button', {
            name: catalog['documents.upload.drop'],
            exact: true,
          });
          const cancel = dialog.getByRole('button', {
            name: catalog['documents.upload.cancel'],
            exact: true,
          });
          const close = dialog.locator('header button');
          const submit = dialog.getByRole('button', {
            name: catalog['documents.upload.submit'],
            exact: true,
          });
          await openCompanyUpload();
          await dialog.waitFor({ state: 'visible' });
          await page.waitForFunction(() =>
            document.activeElement?.hasAttribute('data-dialog-initial-focus'),
          );
          assert.equal(await drop.evaluate((element) => element === document.activeElement), true);
          assert.equal(
            await dialog.evaluate((element) => getComputedStyle(element).borderRadius),
            '4px',
          );
          if (viewport.width === 1366) {
            const box = await dialog.boundingBox();
            assert.ok(
              box && box.width <= 500,
              `${scenario}: dialog width must be at most 500px, got ${box?.width}`,
            );
          }
          await assertControlSizes();
          adminChecks++;
          const controls = await dialog.locator('button,input:not([type="file"])').count();
          for (const key of ['Tab', 'Shift+Tab']) {
            for (let index = 0; index <= controls; index++) {
              await page.keyboard.press(key);
              assert.equal(
                await dialog.evaluate((element) => element.contains(document.activeElement)),
                true,
                `${scenario}: ${key} must stay in the dialog`,
              );
            }
          }
          await submit.focus();
          await page.keyboard.press('Tab');
          assert.equal(await close.evaluate((element) => element === document.activeElement), true);
          await close.focus();
          await page.keyboard.press('Shift+Tab');
          assert.equal(
            await submit.evaluate((element) => element === document.activeElement),
            true,
          );
          await page.keyboard.press('Escape');
          await dialog.waitFor({ state: 'hidden' });
          assert.equal(await add.evaluate((element) => element === document.activeElement), true);
          await openCompanyUpload();
          await dialog.waitFor({ state: 'visible' });
          const bounds = await dialog.boundingBox();
          assert.ok(
            bounds && bounds.x > 2 && bounds.y > 2,
            `${scenario}: backdrop must be reachable`,
          );
          await page.mouse.click(1, 1);
          await dialog.waitFor({ state: 'hidden' });
          assert.equal(await add.evaluate((element) => element === document.activeElement), true);
          adminChecks++;

          await openCompanyUpload();
          await dialog.waitFor({ state: 'visible' });
          const input = dialog.locator('input[type="file"]');
          const title = dialog.locator('#upload-title');
          const file = {
            name: 'fe021-private-guide.txt',
            mimeType: 'text/plain',
            buffer: Buffer.from('Private guide'),
          };
          const [picker] = await Promise.all([page.waitForEvent('filechooser'), drop.click()]);
          await picker.setFiles(file);
          await dialog.locator('.file-row').waitFor();
          assert.equal(await dialog.locator('.file-row strong').textContent(), file.name);
          assert.equal(await title.inputValue(), 'fe021-private-guide');
          await close.click();
          await dialog.waitFor({ state: 'hidden' });
          await openCompanyUpload();
          await dialog.waitFor({ state: 'visible' });
          assert.equal(await dialog.locator('.file-row strong').textContent(), file.name);
          assert.equal(await title.inputValue(), 'fe021-private-guide');
          await cancel.click();
          await dialog.waitFor({ state: 'hidden' });
          await openCompanyUpload();
          await dialog.waitFor({ state: 'visible' });
          assert.equal(await dialog.locator('.file-row strong').textContent(), file.name);
          assert.equal(await title.inputValue(), 'fe021-private-guide');
          await assertControlSizes();
          await assertDraftIsPrivate();
          await assertNoOverflow();
          if (locale === 'en-US' && viewport.width === 1366) {
            await page.screenshot({
              path: fileURLToPath(
                new URL(
                  `../../logs/fe021/upload-dialog-selected-${colorScheme}.png`,
                  import.meta.url,
                ),
              ),
              fullPage: true,
            });
          }
          adminChecks++;

          if (locale === 'en-US' && colorScheme === 'light' && viewport.width === 1366) {
            const replacement = {
              name: 'fe021-private-replacement.txt',
              mimeType: 'text/plain',
              buffer: Buffer.from('Replacement guide'),
            };
            await title.fill('FE021 private edited title');
            await input.setInputFiles(replacement);
            assert.equal(await title.inputValue(), 'FE021 private edited title');
            assert.equal(await dialog.locator('.file-row strong').textContent(), replacement.name);
            await assertDraftIsPrivate();
            adminChecks++;

            const remove = dialog.getByRole('button', {
              name: catalog['documents.upload.remove'],
              exact: true,
            });
            await remove.click();
            assert.equal(await dialog.locator('.file-row').count(), 0);
            await input.setInputFiles(replacement);
            await dialog.locator('.file-row').waitFor();
            assert.equal(await dialog.locator('.file-row strong').textContent(), replacement.name);
            await assertDraftIsPrivate();
            adminChecks++;

            const dropped = await page.evaluateHandle(() => {
              const transfer = new DataTransfer();
              transfer.items.add(new File(['first'], 'drop-private-a.txt', { type: 'text/plain' }));
              transfer.items.add(
                new File(['second'], 'drop-private-b.txt', { type: 'text/plain' }),
              );
              return transfer;
            });
            try {
              await drop.dispatchEvent('drop', { dataTransfer: dropped });
            } finally {
              await dropped.dispose();
            }
            const fileError = dialog.locator('#upload-file-error');
            await fileError.waitFor();
            assert.equal(
              (await fileError.textContent()).trim(),
              catalog['documents.upload.errors.file_multiple'],
            );
            assert.equal(await dialog.locator('.file-row strong').textContent(), replacement.name);
            await assertDraftIsPrivate();
            adminChecks++;

            for (const [invalidFile, code] of [
              [
                { name: 'empty-private.txt', mimeType: 'text/plain', buffer: Buffer.alloc(0) },
                'file_empty',
              ],
              [
                {
                  name: 'unsupported-private.docm',
                  mimeType: 'application/vnd.ms-word.document.macroEnabled.12',
                  buffer: Buffer.from('docm'),
                },
                'file_type_unsupported',
              ],
            ]) {
              await input.setInputFiles(invalidFile);
              assert.equal(
                (await fileError.textContent()).trim(),
                catalog['documents.upload.errors.' + code],
              );
              assert.equal(
                await dialog.locator('.file-row strong').textContent(),
                replacement.name,
              );
              await assertDraftIsPrivate();
              adminChecks++;
            }

            await remove.click();
            await title.fill('');
            await submit.click();
            await dialog.locator('#upload-title-error').waitFor();
            assert.equal(
              (await fileError.textContent()).trim(),
              catalog['documents.upload.errors.file_required'],
            );
            assert.equal(
              (await dialog.locator('#upload-title-error').textContent()).trim(),
              catalog['documents.upload.errors.title_required'],
            );
            await assertDraftIsPrivate();
            adminChecks++;

            await close.click();
            await dialog.waitFor({ state: 'hidden' });
            emptyLibrary = true;
            await section
              .getByRole('button', { name: catalog['common.reload'], exact: true })
              .click();
            await section.locator('.empty-hint').waitFor();
            assert.equal(
              (await section.locator('.empty-hint').textContent()).trim(),
              catalog['documents.emptyAdminHint'],
            );
            assert.equal(await add.count(), 1);
            await add.first().click();
            await dialog.waitFor({ state: 'visible' });
            adminChecks++;
          }

          const documentRequests = requests.filter(({ url }) =>
            /^\/(admin\/)?documents\/company$/.test(new URL(url).pathname),
          );
          assert.deepEqual(
            documentRequests.filter(({ method }) => method === 'POST'),
            [],
            `${scenario}: upload drafts must not send document POST requests`,
          );
          console.log(`${scenario} document request evidence: ${JSON.stringify(documentRequests)}`);
          adminChecks++;
          if (locale === 'vi-VN' && colorScheme === 'light' && viewport.width === 1366) {
            await input.setInputFiles(file);
            await title.fill('Received upload');
            const posted = page.waitForRequest(
              (request) =>
                request.method() === 'POST' && request.url().endsWith('/admin/documents/company'),
            );
            await submit.click();
            await posted;
            await page.waitForFunction(
              () =>
                document.querySelector('dialog[open] form')?.getAttribute('aria-busy') === 'true',
            );
            assert.equal(
              await dialog.locator('fieldset').evaluate((element) => element.disabled),
              true,
            );
            for (const button of await dialog.locator('button').all())
              assert.equal(await button.isDisabled(), true);
            await page.keyboard.press('Escape');
            assert.equal(await dialog.isVisible(), true);
            await page.mouse.click(1, 1);
            assert.equal(await dialog.isVisible(), true);
            await page.screenshot({
              path: fileURLToPath(new URL('../../logs/fe021/upload-sending.png', import.meta.url)),
            });
            await releaseUpload();
            await dialog.waitFor({ state: 'hidden' });
            const acceptedRow = section.locator('tbody tr').filter({ hasText: 'Received upload' });
            await acceptedRow.waitFor();
            await section.locator('.notice').filter({ hasText: 'Received upload' }).waitFor();
            await acceptedRow.locator('[data-status="running"]').waitFor();
            await acceptedRow.locator('[data-status="ready"]').waitFor();
            await assertControlSizes();
            adminChecks++;

            await openCompanyUpload();
            await input.setInputFiles(file);
            await title.fill('Unknown upload');
            uploadMode = 'network';
            await submit.click();
            await dialog.getByRole('alert').waitFor();
            assert.equal(
              (await dialog.getByRole('alert').textContent()).trim(),
              catalog['documents.upload.unknown'],
            );
            await page.screenshot({
              path: fileURLToPath(new URL('../../logs/fe021/upload-unknown.png', import.meta.url)),
            });
            await close.click();
            await dialog.waitFor({ state: 'hidden' });
            await openCompanyUpload();
            assert.equal(await title.inputValue(), 'Unknown upload');
            assert.equal(await dialog.locator('.file-row strong').textContent(), file.name);
            await close.click();
            adminChecks++;

            await section.getByRole('searchbox').fill('non-matching-filter');
            await section.locator('.empty').waitFor();
            await openCompanyUpload();
            await title.fill('Received upload');
            uploadMode = 'accepted';
            await submit.click();
            await dialog.waitFor({ state: 'hidden' });
            const notice = section
              .locator('.notice')
              .filter({ hasText: catalog['documents.receipt.hiddenByFilter'] });
            await notice.waitFor();
            await assertControlSizes();
            await page.screenshot({
              path: fileURLToPath(
                new URL('../../logs/fe021/upload-hidden-by-filter.png', import.meta.url),
              ),
            });
            await notice
              .getByRole('button', { name: catalog['documents.clearFilters'], exact: true })
              .click();
            await section
              .locator('tbody tr')
              .filter({ hasText: 'Received upload' })
              .first()
              .waitFor();
            assert.equal(await section.getByRole('searchbox').inputValue(), '');
            assert.equal(uploadNumber, 3);
            adminChecks++;

            const listGets = () =>
              requests.filter(
                ({ method, url }) => method === 'GET' && new URL(url).pathname === '/documents',
              ).length;
            const posts = () =>
              requests.filter(
                ({ method, url }) =>
                  method === 'POST' && new URL(url).pathname === '/admin/documents/company',
              ).length;
            const navigateAway = async () => {
              await page
                .getByRole('navigation')
                .getByRole('button', {
                  name: catalog['workspace.projects'],
                  exact: true,
                })
                .click();
              await section.waitFor({ state: 'detached' });
              assert.equal(new URL(page.url()).searchParams.get('view'), 'projects');
              assert.equal(await page.locator('#documents-heading').count(), 0);
            };
            const returnToDocuments = async (beforeList, beforePosts) => {
              await page
                .getByRole('navigation')
                .getByRole('button', {
                  name: catalog['nav.documents'],
                  exact: true,
                })
                .click();
              await section.waitFor({ state: 'visible' });
              await page.evaluate(() => new Promise(requestAnimationFrame));
              assert.equal(new URL(page.url()).searchParams.get('view'), 'documents');
              assert.equal(
                listGets() - beforeList,
                0,
                'Remount must retain the loaded list without GET',
              );
              assert.equal(posts(), beforePosts, 'Navigation must not resubmit uploads');
              await assertControlSizes();
              await assertNoOverflow();
            };
            const uploadTracked = async (name) => {
              const id = `uploaded-${uploadNumber + 1}`;
              trackingPlans.set(id, { enabled: false, round: 0 });
              await openCompanyUpload();
              await input.setInputFiles(file);
              await title.fill(name);
              await submit.click();
              await dialog.waitFor({ state: 'hidden' });
              const item = section.locator('tbody tr').filter({ hasText: name });
              await item.locator('[data-status="pending"]').waitFor();
              await section.locator('.notice').filter({ hasText: name }).waitFor();
              return { id, item };
            };
            const waitForStatus = (id, status) =>
              page.waitForResponse(
                async (response) =>
                  response.request().method() === 'GET' &&
                  new URL(response.url()).pathname === `/documents/${id}/status` &&
                  (await response.json()).status === status,
                { timeout: 12_000 },
              );

            const solo = await uploadTracked('AC10 solo guide');
            const soloListBefore = listGets();
            const soloPostsBefore = posts();
            await navigateAway();
            const soloReady = waitForStatus(solo.id, 'ready');
            trackingPlans.get(solo.id).enabled = true;
            await soloReady;
            const soloAway = statusRequests.filter(
              (request) => request.id === solo.id && !request.documentsMounted,
            );
            assert.ok(soloAway.some(({ status }) => status === 'running'));
            assert.ok(soloAway.some(({ status }) => status === 'ready'));
            assert.ok(soloAway.length >= 2, 'Status GETs must continue with Documents unmounted');
            assert.equal(await section.count(), 0);
            await returnToDocuments(soloListBefore, soloPostsBefore);
            await solo.item.locator('[data-status="ready"]').waitFor();
            assert.equal(await solo.item.count(), 1);
            await section.locator('.notice').filter({ hasText: 'AC10 solo guide' }).waitFor();
            console.log(
              `AC-10 solo: ${soloAway.length} status GETs while away; list GETs before=${soloListBefore}, after=${listGets()}, return delta=0; POST delta=0`,
            );
            adminChecks++;

            const a = await uploadTracked('AC10 guide A');
            const pairListBefore = listGets();
            const aPostsBefore = posts();
            await navigateAway();
            await waitForStatus(a.id, 'pending');
            await returnToDocuments(pairListBefore, aPostsBefore);
            await a.item.locator('[data-status="pending"]').waitFor();
            const b = await uploadTracked('AC10 guide B');
            const pairPostsBefore = posts();
            assert.equal(pairPostsBefore - aPostsBefore, 1, 'Only B adds a POST after returning');
            await navigateAway();
            const bothReady = Promise.all([
              waitForStatus(a.id, 'ready'),
              waitForStatus(b.id, 'ready'),
            ]);
            trackingPlans.get(a.id).enabled = true;
            trackingPlans.get(b.id).enabled = true;
            await bothReady;
            for (const { id } of [a, b]) {
              const away = statusRequests.filter(
                (request) => request.id === id && !request.documentsMounted,
              );
              assert.ok(
                away.some(({ status }) => status === 'running'),
                `${id} must still be tracked after B's upload`,
              );
              assert.ok(
                away.some(({ status }) => status === 'ready'),
                `${id} must reach terminal while away`,
              );
            }
            await returnToDocuments(pairListBefore, pairPostsBefore);
            for (const { item } of [a, b]) {
              await item.locator('[data-status="ready"]').waitFor();
              assert.equal(await item.count(), 1);
            }
            console.log(
              `AC-10 overlapping: ${JSON.stringify([a, b].map(({ id }) => ({ id, awayStatusGets: statusRequests.filter((request) => request.id === id && !request.documentsMounted).length })))}; list GETs before=${pairListBefore}, after=${listGets()}, both return deltas=0; POST delta on navigation=0`,
            );
            await page.screenshot({
              path: fileURLToPath(
                new URL('../../logs/fe021/upload-tracking-after-view-switch.png', import.meta.url),
              ),
              fullPage: true,
            });
            adminChecks++;
          }
          if (locale === 'vi-VN' && colorScheme === 'light' && viewport.width === 1366) {
            const resetAdmin = async () => {
              sessionRole = 'admin';
              holdSession = false;
              await page.goto(`${origin}/?view=documents`);
              await section.locator('tbody tr').first().waitFor();
              await add.waitFor();
            };
            const draft = async () => {
              await openCompanyUpload();
              await input.setInputFiles(file);
              await title.fill('Permission draft');
            };
            const postCount = () =>
              requests.filter(
                ({ method, url }) =>
                  method === 'POST' && new URL(url).pathname === '/admin/documents/company',
              ).length;
            await resetAdmin();
            await draft();
            uploadMode = 'csrf_invalid';
            const sessionsBefore = requests.filter(
              ({ url }) => new URL(url).pathname === '/auth/session',
            ).length;
            await submit.click();
            await dialog.getByRole('alert').waitFor();
            assert.equal(
              (await dialog.getByRole('alert').textContent()).trim(),
              catalog['documents.upload.errors.session_check'],
            );
            assert.equal(await title.inputValue(), 'Permission draft');
            assert.equal(await add.count(), 1);
            assert.equal(
              requests.filter(({ url }) => new URL(url).pathname === '/auth/session').length,
              sessionsBefore,
            );
            await assertControlSizes();
            await assertNoOverflow();
            await page.screenshot({
              path: fileURLToPath(
                new URL('../../logs/fe021/upload-session-check.png', import.meta.url),
              ),
            });
            adminChecks++;

            uploadMode = 'admin_required';
            holdSession = true;
            await submit.click();
            await section
              .getByText(catalog['documents.upload.accessCheck'], { exact: true })
              .waitFor();
            assert.equal(await add.count(), 0);
            assert.equal(await dialog.count(), 0);
            assert.ok(releaseSession);
            await releaseSession();
            holdSession = false;
            await add.waitFor();
            await openCompanyUpload();
            assert.equal(await title.inputValue(), '');
            assert.equal(await dialog.locator('.file-row').count(), 0);
            await close.click();
            adminChecks++;

            await draft();
            sessionRole = 'user';
            const beforeDenied = postCount();
            await submit.click();
            await page.getByText(catalog['admin.errors.admin_required'], { exact: true }).waitFor();
            assert.equal(await add.count(), 0);
            assert.equal(await dialog.count(), 0);
            assert.equal(new URL(page.url()).searchParams.get('view'), 'documents');
            assert.ok((await section.locator('tbody tr').count()) > 0);
            assert.equal(postCount(), beforeDenied + 1);
            await assertControlSizes();
            await assertNoOverflow();
            await page.screenshot({
              path: fileURLToPath(
                new URL('../../logs/fe021/upload-admin-required.png', import.meta.url),
              ),
            });
            adminChecks++;

            await resetAdmin();
            await draft();
            await close.click();
            await page
              .getByRole('navigation')
              .getByRole('button', { name: catalog['workspace.projects'], exact: true })
              .click();
            await section.waitFor({ state: 'detached' });
            sessionRole = 'user';
            await page.evaluate(() =>
              window.dispatchEvent(
                new CustomEvent('ruvie:account-updated', {
                  detail: { id: 'upload-admin', display_name: 'Upload Admin', system_role: 'user' },
                }),
              ),
            );
            await page.getByText(catalog['admin.errors.admin_required'], { exact: true }).waitFor();
            await page
              .getByRole('navigation')
              .getByRole('button', { name: catalog['nav.documents'], exact: true })
              .click();
            await section.waitFor();
            assert.equal(await add.count(), 0);
            assert.equal(await dialog.count(), 0);
            assert.ok(!(await section.textContent()).includes('Permission draft'));
            adminChecks++;

            await page.locator('.sidebar-brand').click();
            const chatDraft = page.locator('#question');
            await chatDraft.fill('FE021 retained chat draft');
            const attach = page.locator('.attach-trigger');
            assert.equal(await attach.isDisabled(), true);
            const beforeChat = postCount();
            await attach.evaluate((element) => {
              element.click();
              element.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
            });
            assert.equal(postCount(), beforeChat);
            assert.equal(await chatDraft.inputValue(), 'FE021 retained chat draft');
            adminChecks++;

            await resetAdmin();
            await draft();
            uploadMode = 'held';
            releaseUpload = undefined;
            const started = page.waitForRequest(
              (request) =>
                request.method() === 'POST' && request.url().endsWith('/admin/documents/company'),
            );
            await submit.click();
            await started;
            await page.waitForFunction(
              () =>
                document.querySelector('dialog[open] form')?.getAttribute('aria-busy') === 'true',
            );
            const beforeLogout = postCount();
            await page.evaluate(() =>
              window.dispatchEvent(
                new CustomEvent('ruvie:account-updated', {
                  detail: { id: 'upload-admin', system_role: 'admin', password_changed: true },
                }),
              ),
            );
            await page.locator('.workspace-shell').waitFor({ state: 'detached' });
            await releaseUpload();
            assert.equal(await page.locator('#documents-heading').count(), 0);
            assert.equal(postCount(), beforeLogout);
            assert.equal(await page.locator('.file-row').count(), 0);
            adminChecks++;
          }
          if (colorScheme === 'light' && viewport.width === 1366) {
            sessionRole = 'admin';
            holdSession = false;
            uploadMode = 'accepted';
            emptyLibrary = false;
            await page.goto(`${origin}/?view=documents`);
            await section.locator('tbody tr').first().waitFor();
            const live = section.locator('p.sr-only[role="status"]');
            assert.equal(await live.count(), 1);
            assert.equal((await live.textContent()).trim(), '');
            for (const terminal of ['ready', 'failed']) {
              const id = `uploaded-${uploadNumber + 1}`;
              const name = `Announcement ${locale} ${terminal}`;
              trackingPlans.set(id, { enabled: true, round: 0, terminal });
              await openCompanyUpload();
              await input.setInputFiles(file);
              await title.fill(name);
              await submit.click();
              await dialog.waitFor({ state: 'hidden' });
              await section
                .locator('tbody tr')
                .filter({ hasText: name })
                .locator(`[data-status="${terminal}"]`)
                .waitFor();
              const expected = catalog[`documents.processing.${terminal}`].replace(
                '{{title}}',
                name,
              );
              assert.equal((await live.textContent()).trim(), expected);
              await assertControlSizes();
              await assertNoOverflow();
              adminChecks++;
            }

            for (const formatFile of [
              {
                name: 'f027-guide.docx',
                mimeType: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
                buffer: Buffer.from('F027 DOCX upload HTTP fixture'),
              },
              {
                name: 'f027-data.csv',
                mimeType: 'application/vnd.ms-excel',
                buffer: Buffer.from('name,value\nRuvie,100\n'),
              },
            ]) {
              await openCompanyUpload();
              const [chooser] = await Promise.all([page.waitForEvent('filechooser'), drop.click()]);
              await chooser.setFiles(formatFile);
              await dialog.locator('.file-row').waitFor();
              assert.equal(await dialog.locator('.file-row strong').textContent(), formatFile.name);
              assert.equal(await dialog.locator('#upload-file-error').count(), 0);
              await title.fill(formatFile.name);
              const [sent] = await Promise.all([
                page.waitForRequest(
                  (request) =>
                    request.method() === 'POST' &&
                    new URL(request.url()).pathname === '/admin/documents/company',
                ),
                submit.click(),
              ]);
              await dialog.waitFor({ state: 'hidden' });
              const multipart = sent.postDataBuffer();
              assert.ok(multipart.includes(Buffer.from(`filename="${formatFile.name}"`)));
              assert.ok(multipart.includes(Buffer.from(`Content-Type: ${formatFile.mimeType}`)));
              assert.ok(multipart.includes(formatFile.buffer));
              const acceptedRow = section.locator('tbody tr').filter({ hasText: formatFile.name });
              await acceptedRow.waitFor();
              formatChecks++;

              if (formatFile.name.endsWith('.docx')) {
                const officeTitle = acceptedRow.locator('a.title-text');
                const href = await officeTitle.getAttribute('href');
                assert.match(href, /^\/documents\/uploaded-\d+\/content\?download=1$/);
                assert.notEqual(await officeTitle.getAttribute('download'), null);
                assert.equal(await officeTitle.getAttribute('target'), null);
                assert.equal(
                  await officeTitle.getAttribute('aria-label'),
                  catalog['documents.actions.download'].replace('{{title}}', formatFile.name),
                );
                const popups = [];
                const onPopup = (opened) => popups.push(opened);
                page.on('popup', onPopup);
                try {
                  const [download] = await Promise.all([
                    page.waitForEvent('download'),
                    officeTitle.click(),
                  ]);
                  assert.equal(download.suggestedFilename(), formatFile.name);
                  assert.equal(download.url(), origin + href);
                  assert.equal(await download.failure(), null);
                  assert.equal(downloadFixtures.get(href).requests, 1);
                  assert.deepEqual(popups, [], 'Office title must download without a new tab');
                  assert.equal(page.url(), `${origin}/?view=documents`);
                } finally {
                  page.off('popup', onPopup);
                }
                formatChecks++;
              }
            }

            await openCompanyUpload();
            const postsBeforeMacro = uploadNumber;
            await input.setInputFiles({
              name: 'f027-macros.docm',
              mimeType: 'application/vnd.ms-word.document.macroEnabled.12',
              buffer: Buffer.from('F027 macro rejection HTTP fixture'),
            });
            const macroError = dialog.locator('#upload-file-error');
            await macroError.waitFor();
            assert.equal(
              (await macroError.textContent()).trim(),
              catalog['documents.upload.errors.file_type_unsupported'],
            );
            assert.equal(await macroError.getAttribute('role'), 'alert');
            assert.equal(await dialog.locator('.file-row').count(), 0);
            await title.fill('Rejected macro');
            await submit.click();
            await dialog.locator('#upload-file-error').waitFor();
            assert.equal(await dialog.isVisible(), true);
            assert.equal(uploadNumber, postsBeforeMacro, 'Rejected macro must never be sent');
            await close.click();
            formatChecks++;
            console.log(
              `PASS F027 formats: ${locale} DOCX/CSV sent, DOCM rejected, Office downloaded`,
            );
          }
          console.log(`PASS upload dialog: ${scenario}`);
        } catch (error) {
          adminFailures.push(`${scenario}: ${error.stack}`);
          console.error(`FAIL upload dialog: ${scenario}\n${error.stack}`);
        } finally {
          await context.close();
        }
      }
    }
  }
  console.log(
    `Documents upload browser: ${adminChecks} checks passed, ${adminFailures.length} scenarios failed, 0 skipped`,
  );
  console.log(`F027 formats browser: ${formatChecks} checks passed, 0 skipped`);
  assert.deepEqual(adminFailures, [], 'All admin upload scenarios must pass');
  assert.deepEqual(errors, []);
  console.log(`Documents browser: ${checks} checks passed`);
} finally {
  if (browser) await browser.close();
  server.closeAllConnections();
  await new Promise((resolve) => server.close(resolve));
}
