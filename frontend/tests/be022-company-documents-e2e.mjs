/** Real company library UI -> active API -> worker -> disposable PostgreSQL (BE022-007). */
import assert from 'node:assert/strict';
import { createServer, request as proxyRequest } from 'node:http';
import { readFile, writeFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';
import path from 'node:path';

const { chromium } = createRequire(import.meta.url)(process.env.RUVIE_PLAYWRIGHT_PATH);
const root = path.resolve(fileURLToPath(new URL('../dist/', import.meta.url)));
const catalog = JSON.parse(
  await readFile(
    new URL('../src/lib/i18n/locales/vi-VN/translation.json', import.meta.url),
    'utf8',
  ),
);
const server = createServer(async (req, res) => {
  const pathname = new URL(req.url, 'http://localhost').pathname;
  if (/^\/(auth|admin|projects|documents|llm|models|chat|conversations)(\/|$)/.test(pathname)) {
    const upstream = proxyRequest(
      new URL(req.url, process.env.RUVIE_E2E_BACKEND_URL),
      { method: req.method, headers: req.headers },
      (received) => {
        res.writeHead(received.statusCode, received.headers);
        received.pipe(res);
      },
    );
    upstream.on('error', () => res.writeHead(502).end());
    req.pipe(upstream);
    return;
  }
  const target = path.resolve(root, '.' + pathname.replace(/\/$/, '/index.html'));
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
        '.svg': 'image/svg+xml',
        '.png': 'image/png',
      }[path.extname(target)] || 'text/html',
    );
    res.end(await readFile(target));
  } catch {
    res.writeHead(404).end();
  }
});
await new Promise((resolve) =>
  server.listen(Number(process.env.RUVIE_E2E_FRONTEND_PORT), '127.0.0.1', resolve),
);
const origin = `http://127.0.0.1:${server.address().port}`;
const title = 'BE022 Sổ tay công ty';
const secretText = 'BE022_HANDBOOK_SECRET: badges are collected at the front desk.';
// Private values that no library response may contain.
const forbidden = [
  'blob',
  'file://',
  'project_id',
  '@example.test',
  'embedding',
  'BE022_HANDBOOK_SECRET',
];
let browser;
const errors = [];
const libraryBodies = [];
let checks = 0;
try {
  browser = await chromium.launch({
    headless: true,
    executablePath: process.env.RUVIE_BROWSER_PATH,
  });

  async function login(email) {
    const context = await browser.newContext({ locale: 'vi-VN' });
    const page = await context.newPage();
    page.setDefaultTimeout(15000);
    page.on('pageerror', (error) => errors.push(error.message));
    page.on('response', async (response) => {
      const url = new URL(response.url());
      // The list is GET /documents?library=… (FE024-001); status and upload stay under /documents/.
      if (/^\/(admin\/)?documents(\/|$)/.test(url.pathname)) {
        try {
          libraryBodies.push({ path: url.pathname, body: await response.text() });
        } catch {
          // Aborted polling requests have no body to inspect.
        }
      }
    });
    await page.goto(origin);
    await page.getByLabel('Email', { exact: true }).fill(email);
    await page.getByLabel('Mật khẩu', { exact: true }).fill(process.env.RUVIE_E2E_PASSWORD);
    await page.getByRole('button', { name: 'Đăng nhập', exact: true }).click();
    await page.locator('.workspace-shell').waitFor();
    await page.goto(`${origin}/?view=documents`);
    await page.locator('#documents-heading').waitFor();
    return page;
  }
  const library = (page) => page.locator('section[aria-labelledby="documents-heading"]');
  const rows = (page) => library(page).locator('tbody tr');
  const rowStatus = (page) => rows(page).first().locator('.status').getAttribute('data-status');

  // Admin uploads one TXT file through the real dialog.
  const admin = await login('alpha@example.test');
  await library(admin).locator('.empty').waitFor();
  // The empty library shows the action in the header and in the empty-state hint.
  const add = library(admin).getByRole('button', {
    name: catalog['documents.addDocument'],
    exact: true,
  });
  await add.first().click();
  const dialog = library(admin).locator('dialog');
  await dialog.waitFor({ state: 'visible' });
  const [picker] = await Promise.all([
    admin.waitForEvent('filechooser'),
    dialog.getByRole('button', { name: catalog['documents.upload.drop'], exact: true }).click(),
  ]);
  await picker.setFiles({
    name: 'so-tay.txt',
    mimeType: 'text/plain',
    buffer: Buffer.from(secretText),
  });
  await dialog.locator('.file-row').waitFor();
  await dialog.locator('#upload-title').fill(title);
  // Since F025 the "All" library asks for the target library before it can submit.
  await dialog.locator('#upload-target').selectOption('company');
  const [uploadResponse] = await Promise.all([
    admin.waitForResponse((r) => new URL(r.url()).pathname === '/admin/documents/company'),
    dialog.getByRole('button', { name: catalog['documents.upload.submit'], exact: true }).click(),
  ]);
  assert.equal(uploadResponse.status(), 202);
  const receipt = await uploadResponse.json();
  assert.equal(receipt.document.title, title);
  assert.equal(receipt.document.uploader.display_name, 'Alpha');
  await dialog.waitFor({ state: 'hidden' });
  await library(admin)
    .getByText(catalog['documents.receipt.accepted'].replace('{{title}}', title), { exact: true })
    .waitFor();
  await library(admin).getByText(title, { exact: true }).waitFor();
  assert.equal(await rows(admin).count(), 1);
  assert.ok(['pending', 'running'].includes(await rowStatus(admin)));
  checks++;

  // Processing starts only now; the row must turn ready without a page reload.
  await writeFile(process.env.RUVIE_E2E_WORKER_SIGNAL, 'run');
  await admin.waitForFunction(
    () => document.querySelector('tbody tr .status')?.getAttribute('data-status') === 'ready',
    null,
    { timeout: 60000 },
  );
  await admin
    .getByText(catalog['documents.processing.ready'].replace('{{title}}', title), { exact: true })
    .waitFor({ state: 'attached' });
  checks++;

  // Search and status filter run against the real list API.
  const search = library(admin).getByRole('searchbox');
  await search.fill('sổ tay');
  await admin.waitForResponse((r) => new URL(r.url()).searchParams.get('query') === 'sổ tay');
  await library(admin).getByText(title, { exact: true }).waitFor();
  await search.fill('không có tài liệu này');
  await library(admin).locator('.empty').waitFor();
  await search.fill('');
  await library(admin).getByText(title, { exact: true }).waitFor();
  // The status filter is a menu in the Status column header; its button shows the choice.
  async function chooseStatus(current, status) {
    await library(admin).getByRole('button', { name: current, exact: true }).click();
    await admin
      .getByRole('menuitemradio', { name: catalog[`upload.status.${status}`], exact: true })
      .click();
  }
  await chooseStatus(catalog['documents.columns.status'], 'failed');
  await library(admin).locator('.empty').waitFor();
  // The header stays while the filter hides every row, so it can be changed back.
  await chooseStatus(catalog['upload.status.failed'], 'ready');
  await library(admin).getByText(title, { exact: true }).waitFor();
  assert.equal(await rows(admin).count(), 1);
  checks++;

  // A regular user reads the library but cannot upload.
  const reader = await login('beta@example.test');
  await library(reader).getByText(title, { exact: true }).waitFor();
  assert.equal(await rowStatus(reader), 'ready');
  assert.equal(
    await library(reader)
      .getByRole('button', { name: catalog['documents.addDocument'], exact: true })
      .count(),
    0,
  );
  const readerApi = await reader.evaluate(async (documentId) => {
    const list = await fetch('/documents?library=company');
    const status = await fetch(`/documents/${documentId}/status`);
    const csrf = (await (await fetch('/auth/session')).json()).csrf_token;
    const upload = await fetch('/admin/documents/company', {
      method: 'POST',
      headers: { 'X-CSRF-Token': csrf },
      body: (() => {
        const form = new FormData();
        form.append('title', 'Not allowed');
        form.append('request_id', crypto.randomUUID());
        form.append('file', new File(['x'], 'x.txt', { type: 'text/plain' }));
        return form;
      })(),
    });
    return {
      list: { status: list.status, body: await list.text() },
      status: { status: status.status, body: await status.json() },
      upload: { status: upload.status, body: await upload.json() },
    };
  }, receipt.document.document_id);
  assert.equal(readerApi.list.status, 200);
  assert.deepEqual(readerApi.status.body, {
    document_id: receipt.document.document_id,
    status: 'ready',
    error_code: null,
  });
  assert.equal(readerApi.upload.status, 403);
  assert.deepEqual(readerApi.upload.body, { detail: { code: 'admin_required' } });
  libraryBodies.push({ path: 'reader-list', body: readerApi.list.body });
  checks++;

  // No library response leaks storage, project, email, embedding or file content.
  assert.ok(libraryBodies.length >= 4, `captured ${libraryBodies.length} library responses`);
  for (const { path: source, body } of libraryBodies) {
    for (const value of forbidden) assert.ok(!body.includes(value), `${source} contains ${value}`);
  }
  checks++;

  assert.deepEqual(errors, []);
  console.log(`BE022 E2E: ${checks} checks, ${libraryBodies.length} library responses inspected`);
} finally {
  await browser?.close();
  server.close();
}
