/**
 * Lazy chunks on the production build, with fake APIs: no account or provider.
 *
 * English ships in the main bundle; Vietnamese and Russian catalogs are fetched on demand.
 * The admin area is a separate chunk that only administrators download.
 */
import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import { readFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';
import path from 'node:path';
const require = createRequire(import.meta.url);
const { chromium } = require(process.env.RUVIE_PLAYWRIGHT_PATH || 'playwright');
const root = path.resolve(fileURLToPath(new URL('../dist/', import.meta.url)));
const server = createServer(async (req, res) => {
  const target = path.resolve(
    root,
    '.' + new URL(req.url, 'http://localhost').pathname.replace(/\/$/, '/index.html'),
  );
  if (!target.startsWith(root + path.sep)) {
    res.writeHead(403).end();
    return;
  }
  try {
    res.setHeader(
      'Content-Type',
      {
        '.js': 'text/javascript',
        '.css': 'text/css',
        '.json': 'application/json',
        '.png': 'image/png',
        '.svg': 'image/svg+xml',
      }[path.extname(target)] || 'text/html',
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
try {
  browser = await chromium.launch({
    headless: true,
    executablePath: process.env.RUVIE_BROWSER_PATH || undefined,
  });
  const page = await browser.newPage({ locale: 'vi-VN', viewport: { width: 1366, height: 768 } });
  page.setDefaultTimeout(8000);
  const errors = [];
  page.on('pageerror', (error) => errors.push(error.message));
  let role = null; // null: signed out
  let blockCatalogs = false;
  let blockAdmin = false;
  const catalogs = [];
  const adminChunks = [];
  await page.route('**/*', (route) => {
    const pathname = new URL(route.request().url()).pathname;
    const json = (data, status = 200) =>
      route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(data) });
    if (/^\/assets\/translation-[^/]+\.json$/.test(pathname)) {
      catalogs.push(pathname);
      return blockCatalogs ? route.abort() : route.continue();
    }
    if (/^\/assets\/AdminArea-[^/]+\.js$/.test(pathname)) {
      adminChunks.push(pathname);
      return blockAdmin ? route.abort() : route.continue();
    }
    if (!/^\/(auth|projects|models|llm|admin|conversations|documents)(\/|$)/.test(pathname))
      return route.continue();
    if (pathname === '/auth/session') {
      if (!role) return json({ detail: 'not_authenticated' }, 401);
      return json({
        user: { id: role, system_role: role, display_name: 'Chief' },
        csrf_token: 'csrf',
      });
    }
    if (pathname === '/models')
      return json({
        models: [{ id: 'one', name: 'One' }],
        selected_model_id: 'one',
        selection_required: false,
      });
    return json({ items: [], next_cursor: null });
  });

  // 1. A Vietnamese browser fetches only the Vietnamese catalog; English needs no fetch.
  await page.goto(origin);
  const select = page.locator('#login-language');
  await select.waitFor();
  assert.equal(await select.inputValue(), 'vi-VN');
  assert.equal(await page.evaluate(() => document.documentElement.lang), 'vi-VN');
  assert.equal(catalogs.length, 1);
  await select.selectOption('en-US');
  await page.waitForFunction(() => document.documentElement.lang === 'en-US');
  await select.selectOption('vi-VN');
  await page.waitForFunction(() => document.documentElement.lang === 'vi-VN');
  assert.equal(catalogs.length, 1, 'English is bundled and Vietnamese stays loaded');
  checks++;

  // 2. A failed catalog keeps the language, shows an alert, and the next choice retries.
  blockCatalogs = true;
  await select.selectOption('ru-RU');
  const alert = page.locator('#login-language-error');
  await alert.waitFor();
  assert.equal(await alert.getAttribute('role'), 'alert');
  assert.equal(
    (await alert.textContent()).trim(),
    'Không tải được ngôn ngữ này. Kiểm tra kết nối rồi thử lại.',
  );
  assert.equal(await select.inputValue(), 'vi-VN');
  assert.equal(await page.evaluate(() => localStorage.getItem('ruvie.ui.locale')), 'vi-VN');
  blockCatalogs = false;
  const before = catalogs.length;
  await select.selectOption('ru-RU');
  await page.waitForFunction(() => document.documentElement.lang === 'ru-RU');
  assert.equal(catalogs.length, before + 1, 'retry fetches the catalog again');
  assert.equal(await alert.count(), 0);
  checks++;

  // 3. A saved choice whose catalog fails at startup opens in English and keeps the choice.
  blockCatalogs = true;
  await page.reload();
  await select.waitFor();
  assert.equal(await page.evaluate(() => document.documentElement.lang), 'en-US');
  assert.equal(await select.inputValue(), 'en-US');
  assert.equal(await page.evaluate(() => localStorage.getItem('ruvie.ui.locale')), 'ru-RU');
  blockCatalogs = false;
  await page.evaluate(() => localStorage.setItem('ruvie.ui.locale', 'en-US'));
  checks++;

  // 4. An employee never downloads the admin chunk.
  role = 'user';
  await page.goto(origin);
  await page.locator('#question').waitFor();
  await page.goto(`${origin}/?view=admin-users`);
  await page.locator('#question').waitFor();
  assert.deepEqual(adminChunks, []);
  checks++;

  // 5. An administrator whose admin chunk fails is told to reload; reloading loads it.
  role = 'admin';
  blockAdmin = true;
  await page.goto(`${origin}/?view=admin-users`);
  const failed = page.locator('.admin-area-status[role="alert"]');
  await failed.waitFor();
  assert.ok(
    (await failed.textContent()).includes(
      "Couldn't load administration. Check your connection, then reload the page.",
    ),
  );
  blockAdmin = false;
  await failed.getByRole('button', { name: 'Reload page', exact: true }).click();
  await page.getByRole('tab', { name: 'Users', exact: true }).waitFor();
  assert.equal(await failed.count(), 0);
  assert.ok(adminChunks.length >= 2, 'the reload fetched the admin chunk again');
  checks++;

  assert.deepEqual(errors, []);
  console.log(`Lazy chunks browser: ${checks} checks passed`);
} finally {
  await browser?.close();
  server.close();
}
