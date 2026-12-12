/** F027-007: real document upload, content and deletion against a disposable backend. */
import assert from 'node:assert/strict';
import { createServer, request as proxyRequest } from 'node:http';
import { readFile, writeFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';
import path from 'node:path';

const { chromium } = createRequire(import.meta.url)(process.env.RUVIE_PLAYWRIGHT_PATH);
const root = path.resolve(fileURLToPath(new URL('../dist/', import.meta.url)));
const filesDirectory = process.env.RUVIE_E2E_FILES_DIR;
const t = JSON.parse(
  await readFile(
    new URL('../src/lib/i18n/locales/en-US/translation.json', import.meta.url),
    'utf8',
  ),
);
const fill = (key, values) =>
  Object.entries(values).reduce(
    (text, [name, value]) => text.replace(`{{${name}}}`, value),
    t[key],
  );
const formats = [
  {
    extension: 'docx',
    mime: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
  },
  {
    extension: 'pptx',
    mime: 'application/vnd.openxmlformats-officedocument.presentationml.presentation',
  },
  { extension: 'csv', mime: 'text/csv' },
];
const project = { id: 'project-beta', name: 'Beta project' };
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
const errors = [];
const uploads = [];
const receipts = { company: [], project: [] };
let browser;
let checks = 0;
const step = (message) => {
  checks++;
  console.log(`step ${checks}: ${message}`);
};

try {
  browser = await chromium.launch({
    headless: true,
    executablePath: process.env.RUVIE_BROWSER_PATH,
  });

  async function login(email) {
    const context = await browser.newContext({
      locale: 'en-US',
      viewport: { width: 1366, height: 900 },
      acceptDownloads: true,
    });
    const page = await context.newPage();
    page.setDefaultTimeout(30000);
    page.on('pageerror', (error) => errors.push(error.message));
    page.on('request', (request) => {
      if (
        request.method() === 'POST' &&
        /^\/admin\/documents\/(company|projects\/[^/]+)$/.test(new URL(request.url()).pathname)
      )
        uploads.push(request.url());
    });
    await page.goto(origin);
    await page.getByLabel(t['auth.email'], { exact: true }).fill(email);
    await page.getByLabel(t['auth.password'], { exact: true }).fill(process.env.RUVIE_E2E_PASSWORD);
    await page.getByRole('button', { name: t['auth.login'], exact: true }).click();
    await page.locator('.workspace-shell').waitFor();
    return page;
  }

  const library = (page) =>
    page.locator('section[aria-labelledby="documents-heading"]:visible').first();
  const row = (page, title) =>
    library(page)
      .locator('tbody tr')
      .filter({ has: page.locator('.title-text', { hasText: title }) });
  const addButton = (page) =>
    library(page).getByRole('button', { name: t['documents.addDocument'], exact: true }).first();

  async function openDocuments(page) {
    await page.goto(`${origin}/?view=documents`);
    await page.locator('#documents-heading').waitFor();
  }

  async function openProject(page) {
    await page.goto(`${origin}/?view=project&project=${project.id}`);
    await page.locator('#project-heading', { hasText: project.name }).waitFor();
  }

  async function projectTab(page, tab) {
    await page.getByRole('tab', { name: t[`projectPage.tabs.${tab}`], exact: true }).click();
    if (tab === 'documents') await page.locator('#documents-heading').waitFor();
  }

  async function chooseFile(page, dialog, filename) {
    const [chooser] = await Promise.all([
      page.waitForEvent('filechooser'),
      dialog.getByRole('button', { name: t['documents.upload.drop'], exact: true }).click(),
    ]);
    await chooser.setFiles(path.join(filesDirectory, filename));
  }

  async function upload(page, scope, format) {
    const title = `F027 ${scope} ${format.extension.toUpperCase()} guide`;
    await addButton(page).click();
    const dialog = page.getByRole('dialog', {
      name: t['documents.upload.dialogTitle'],
      exact: true,
    });
    await dialog.waitFor({ state: 'visible' });
    assert.equal(await dialog.locator('#upload-target').count(), 0);
    await chooseFile(page, dialog, `guide.${format.extension}`);
    await dialog.locator('.file-row').waitFor();
    await dialog.locator('#upload-title').fill(title);
    const uploadPath =
      scope === 'company' ? '/admin/documents/company' : `/admin/documents/projects/${project.id}`;
    const [response] = await Promise.all([
      page.waitForResponse(
        (r) => new URL(r.url()).pathname === uploadPath && r.request().method() === 'POST',
      ),
      dialog.getByRole('button', { name: t['documents.upload.submit'], exact: true }).click(),
    ]);
    assert.equal(response.status(), 202, await response.text());
    const { document: receipt } = await response.json();
    assert.equal(receipt.title, title);
    assert.equal(receipt.mime_type, format.mime);
    assert.equal(receipt.original_filename, `guide.${format.extension}`);
    receipts[scope].push(receipt);
    await dialog.waitFor({ state: 'hidden' });
    await row(page, title).waitFor();
    await page.waitForFunction(
      (title) => {
        const rows = document.querySelectorAll(
          'section[aria-labelledby="documents-heading"] tbody tr',
        );
        return [...rows].some(
          (row) =>
            row.querySelector('.title-text')?.textContent.trim() === title &&
            row.querySelector('.status')?.getAttribute('data-status') === 'ready',
        );
      },
      title,
      { timeout: 60000 },
    );
    assert.equal(
      await row(page, title).locator('.format').textContent(),
      format.extension.toUpperCase(),
    );
    step(`${scope} ${format.extension} ready with format badge`);
    return receipt;
  }

  async function checkContent(page, scope) {
    async function readContent(href) {
      return page.evaluate(async (href) => {
        const response = await fetch(href);
        return {
          status: response.status,
          headers: Object.fromEntries(response.headers),
          bytes: [...new Uint8Array(await response.arrayBuffer())],
        };
      }, href);
    }

    const csv = receipts[scope][2];
    const csvLink = row(page, csv.title).locator('.title-text');
    assert.equal(await csvLink.getAttribute('target'), '_blank');
    assert.equal(await csvLink.getAttribute('download'), null);
    assert.equal(await csvLink.getAttribute('href'), `/documents/${csv.document_id}/content`);
    const csvResponse = await readContent(await csvLink.getAttribute('href'));
    assert.equal(csvResponse.status, 200);
    assert.equal(csvResponse.headers['content-type'], 'text/plain; charset=utf-8');
    assert.match(csvResponse.headers['content-disposition'], /^inline;/);
    assert.deepEqual(
      Buffer.from(csvResponse.bytes),
      await readFile(path.join(filesDirectory, 'guide.csv')),
    );

    const docx = receipts[scope][0];
    const docxLink = row(page, docx.title).locator('.title-text');
    assert.notEqual(await docxLink.getAttribute('download'), null);
    assert.equal(await docxLink.getAttribute('target'), null);
    assert.equal(
      await docxLink.getAttribute('href'),
      `/documents/${docx.document_id}/content?download=1`,
    );
    const docxResponse = await readContent(`/documents/${docx.document_id}/content`);
    assert.equal(docxResponse.status, 200);
    assert.equal(docxResponse.headers['content-type'], formats[0].mime);
    assert.match(docxResponse.headers['content-disposition'], /^attachment;/);
    assert.deepEqual(
      Buffer.from(docxResponse.bytes),
      await readFile(path.join(filesDirectory, 'guide.docx')),
    );
    const [download] = await Promise.all([page.waitForEvent('download'), docxLink.click()]);
    assert.equal(download.suggestedFilename(), 'guide.docx');
    assert.equal(await download.failure(), null);
    step(`${scope} CSV is inline and DOCX downloads`);
  }

  const admin = await login('alpha@example.test');
  await openDocuments(admin);
  await admin
    .locator('.library-tree')
    .getByRole('button', { name: t['documents.libraries.company'], exact: true })
    .click();
  await library(admin).locator('.empty').waitFor();
  for (const format of formats) await upload(admin, 'company', format);
  await checkContent(admin, 'company');

  const beforeUnsupported = uploads.length;
  await addButton(admin).click();
  const unsupported = admin.getByRole('dialog', {
    name: t['documents.upload.dialogTitle'],
    exact: true,
  });
  await unsupported.waitFor({ state: 'visible' });
  await chooseFile(admin, unsupported, 'unsupported.docm');
  await unsupported
    .getByText(t['documents.upload.errors.file_type_unsupported'], { exact: true })
    .waitFor();
  assert.equal(await unsupported.locator('.file-row').count(), 0);
  assert.equal(uploads.length, beforeUnsupported);
  await unsupported.locator('#upload-title').fill('F027 rejected macro');
  await unsupported
    .getByRole('button', { name: t['documents.upload.submit'], exact: true })
    .click();
  await unsupported
    .getByText(t['documents.upload.errors.file_required'], { exact: true })
    .waitFor();
  await unsupported
    .getByRole('button', { name: t['documents.upload.cancel'], exact: true })
    .click();
  await unsupported.waitFor({ state: 'hidden' });
  assert.equal(uploads.length, beforeUnsupported);
  step('macro extension rejected locally without an upload request');

  await openProject(admin);
  await projectTab(admin, 'documents');
  for (const format of formats) await upload(admin, 'project', format);
  await checkContent(admin, 'project');
  await projectTab(admin, 'overview');
  await admin
    .locator('.counts li[data-status="ready"] strong')
    .filter({ hasText: /^3$/ })
    .waitFor();
  await projectTab(admin, 'documents');

  const member = await login('beta@example.test');
  await openProject(member);
  await projectTab(member, 'documents');
  for (const receipt of receipts.project) await row(member, receipt.title).waitFor();
  assert.equal(await library(member).locator('button.delete').count(), 0);
  const deleted = receipts.project[0];
  const beforeDelete = await member.evaluate(async (id) => {
    const response = await fetch(`/documents/${id}/content`);
    await response.arrayBuffer();
    return response.status;
  }, deleted.document_id);
  assert.equal(beforeDelete, 200);
  step('project member can read the document and has no delete controls');

  await row(admin, deleted.title)
    .getByRole('button', {
      name: fill('documents.actions.delete', { title: deleted.title }),
      exact: true,
    })
    .click();
  const confirmation = admin.getByRole('dialog', {
    name: t['documents.delete.title'],
    exact: true,
  });
  await confirmation.waitFor({ state: 'visible' });
  await confirmation
    .getByText(fill('documents.delete.description', { title: deleted.title }), { exact: true })
    .waitFor();
  await confirmation.getByText(t['documents.delete.citationWarning'], { exact: true }).waitFor();
  const [deletion] = await Promise.all([
    admin.waitForResponse(
      (r) =>
        new URL(r.url()).pathname === `/admin/documents/${deleted.document_id}` &&
        r.request().method() === 'DELETE',
    ),
    confirmation.getByRole('button', { name: t['documents.delete.confirm'], exact: true }).click(),
  ]);
  assert.equal(deletion.status(), 204);
  assert.equal(await deletion.text(), '');
  await confirmation.waitFor({ state: 'hidden' });
  await admin
    .getByText(fill('documents.delete.deleted', { title: deleted.title }), { exact: true })
    .waitFor();
  await row(admin, deleted.title).waitFor({ state: 'detached' });
  assert.equal(await library(admin).locator('tbody tr').count(), 2);
  await projectTab(admin, 'overview');
  await admin
    .locator('.counts li[data-status="ready"] strong')
    .filter({ hasText: /^2$/ })
    .waitFor();
  assert.equal(
    await admin.locator('.latest .title-text').filter({ hasText: deleted.title }).count(),
    0,
  );
  step('delete returns 204, shows success and refreshes the project count from 3 to 2');

  const afterDelete = await member.evaluate(async (id) => {
    const response = await fetch(`/documents/${id}/content`);
    return { status: response.status, body: await response.json() };
  }, deleted.document_id);
  assert.equal(afterDelete.status, 404);
  assert.deepEqual(afterDelete.body, { detail: { code: 'document_not_found' } });
  await openDocuments(member);
  for (const receipt of [...receipts.company, ...receipts.project.slice(1)])
    await row(member, receipt.title).waitFor();
  assert.equal(await library(member).locator('tbody tr').count(), 5);
  assert.equal(await row(member, deleted.title).count(), 0);
  assert.equal(await library(member).locator('button.delete').count(), 0);
  assert.equal(uploads.length, 6);
  step('deleted content is 404 and the member list has no deleted row or delete controls');

  assert.deepEqual(errors, []);
  await writeFile(
    process.env.RUVIE_E2E_RESULT_PATH,
    JSON.stringify({ ...receipts, deletedDocumentId: deleted.document_id }),
  );
  console.log(`F027 E2E: ${checks} checks`);
} finally {
  await browser?.close();
  server.close();
}
