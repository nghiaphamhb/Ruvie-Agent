/**
 * F025-006: project document upload through the real UI and API.
 *
 * Launched by backend/tests/test_f025_006_project_upload_e2e.py with a disposable backend,
 * database and a worker that drains ingestion jobs. Admin "alpha" uploads three files into
 * project A ("Beta project"): from the library tree, from "All" with the target picker, and
 * from the project page. Archived "Old project" offers no upload. Member "beta" sees the
 * documents and chats in the project and in a general chat (the prompts are checked by
 * Python); outsider "gamma" sees none of them.
 */
import assert from 'node:assert/strict';
import { createServer, request as proxyRequest } from 'node:http';
import { readFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';
import path from 'node:path';

const { chromium } = createRequire(import.meta.url)(process.env.RUVIE_PLAYWRIGHT_PATH);
const root = path.resolve(fileURLToPath(new URL('../dist/', import.meta.url)));
const t = JSON.parse(
  await readFile(
    new URL('../src/lib/i18n/locales/vi-VN/translation.json', import.meta.url),
    'utf8',
  ),
);
const fill = (key, values) =>
  Object.entries(values).reduce(
    (text, [name, value]) => text.replace(`{{${name}}}`, value),
    t[key],
  );

// Same-origin proxy: API paths go to the disposable backend, the rest is the production build.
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
      { '.js': 'text/javascript', '.css': 'text/css', '.svg': 'image/svg+xml' }[
        path.extname(target)
      ] || 'text/html',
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
const projectA = { id: 'project-beta', name: 'Beta project' };
const archived = { id: 'project-old', name: 'Old project' };
const [treeMarker, allMarker, pageMarker] = process.env.RUVIE_E2E_MARKERS.split(',');
const files = [
  { title: 'Hướng dẫn từ cây kho', name: 'tree.txt', marker: treeMarker },
  { title: 'Hướng dẫn từ Tất cả', name: 'all.txt', marker: allMarker },
  { title: 'Hướng dẫn từ trang dự án', name: 'page.txt', marker: pageMarker },
];
const answer = "Answer from Alpha's guide.";
const uploadPath = `/admin/documents/projects/${projectA.id}`;
let browser;
const errors = [];
let checks = 0;
const step = () => {
  checks++;
  console.log(`step ${checks} ok`);
};
try {
  browser = await chromium.launch({
    headless: true,
    executablePath: process.env.RUVIE_BROWSER_PATH,
  });

  async function login(email) {
    const context = await browser.newContext({
      locale: 'vi-VN',
      viewport: { width: 1366, height: 768 },
    });
    const page = await context.newPage();
    page.setDefaultTimeout(15000);
    page.on('pageerror', (error) => errors.push(error.message));
    await page.goto(origin);
    await page.getByLabel('Email', { exact: true }).fill(email);
    await page.getByLabel('Mật khẩu', { exact: true }).fill(process.env.RUVIE_E2E_PASSWORD);
    await page.getByRole('button', { name: 'Đăng nhập', exact: true }).click();
    await page.locator('.workspace-shell').waitFor();
    return page;
  }

  async function openDocuments(page) {
    await page.goto(`${origin}/?view=documents`);
    await page.locator('#documents-heading').waitFor();
  }

  async function openProjectDocuments(page) {
    await page.goto(`${origin}/?view=project&project=${projectA.id}`);
    await page.locator('#project-heading', { hasText: projectA.name }).waitFor();
    await page.getByRole('tab', { name: t['projectPage.tabs.documents'], exact: true }).click();
    await page.locator('#documents-heading').waitFor();
  }

  const library = (page) =>
    page.locator('section[aria-labelledby="documents-heading"]:visible').first();
  const treeProject = (page, name) => page.locator('ul.projects button', { hasText: name });
  const addButton = (page) =>
    library(page).getByRole('button', { name: t['documents.addDocument'], exact: true });

  /**
   * Upload one file through the open library's dialog into project A.
   *
   * With `pick`, the dialog must ask for the target (no archived project offered, submit
   * disabled until chosen); otherwise it must show the fixed project scope and no picker.
   */
  async function upload(page, file, { pick = false } = {}) {
    await addButton(page).first().click();
    const dialog = library(page).locator('dialog');
    await dialog.waitFor({ state: 'visible' });
    const picker = dialog.locator('#upload-target');
    if (pick) {
      await picker.waitFor();
      const values = await picker
        .locator('option')
        .evaluateAll((options) => options.map((option) => option.value));
      assert.ok(values.includes(`project:${projectA.id}`), values.join(','));
      assert.ok(values.includes('company'), values.join(','));
      assert.ok(!values.includes(`project:${archived.id}`), values.join(','));
    } else {
      assert.equal(await picker.count(), 0);
      await dialog
        .getByText(fill('documents.upload.scopeProject', { name: projectA.name }))
        .waitFor();
    }
    const [chooser] = await Promise.all([
      page.waitForEvent('filechooser'),
      dialog.getByRole('button', { name: t['documents.upload.drop'], exact: true }).click(),
    ]);
    await chooser.setFiles({
      name: file.name,
      mimeType: 'text/plain',
      buffer: Buffer.from(`${file.marker}: ${file.title}.`),
    });
    await dialog.locator('.file-row').waitFor();
    await dialog.locator('#upload-title').fill(file.title);
    const submit = dialog.getByRole('button', { name: t['documents.upload.submit'], exact: true });
    if (pick) {
      assert.equal(await submit.isDisabled(), true);
      await picker.selectOption(`project:${projectA.id}`);
      assert.equal(await submit.isDisabled(), false);
    }
    const [response] = await Promise.all([
      page.waitForResponse(
        (r) => new URL(r.url()).pathname === uploadPath && r.request().method() === 'POST',
      ),
      submit.click(),
    ]);
    assert.equal(response.status(), 202);
    const receipt = await response.json();
    assert.equal(receipt.document.title, file.title);
    assert.ok(!JSON.stringify(receipt).includes('blob'), 'receipt exposes storage');
    await dialog.waitFor({ state: 'hidden' });
    await library(page)
      .getByText(fill('documents.receipt.accepted', { title: file.title }), { exact: true })
      .waitFor();
  }

  /** Send one question; return the /chat response status. */
  async function ask(page, question) {
    await page.getByRole('button', { name: 'Chọn model', exact: true }).waitFor();
    await page.waitForFunction(() => !document.querySelector('[aria-label="Chọn model"]').disabled);
    await page.getByLabel('Câu hỏi của bạn', { exact: true }).fill(question);
    const [response] = await Promise.all([
      page.waitForResponse(
        (r) => new URL(r.url()).pathname === '/chat' && r.request().method() === 'POST',
      ),
      page.getByRole('button', { name: 'Gửi câu hỏi', exact: true }).click(),
    ]);
    if (response.status() === 200) {
      await page.waitForURL(/[?&]conversation=/);
      await page.getByRole('button', { name: 'Gửi câu hỏi', exact: true }).waitFor();
    }
    return response.status();
  }

  // 1. Admin: library tree -> project A -> upload; the dialog has the fixed project scope.
  const admin = await login('alpha@example.test');
  await openDocuments(admin);
  await treeProject(admin, projectA.name).click();
  await upload(admin, files[0]);
  await library(admin).getByText(files[0].title, { exact: true }).waitFor();
  step();

  // 2. Admin: "All" -> upload asks for the target; no archived project; submit waits for it.
  await admin
    .getByRole('button', { name: t['documents.libraries.all'], exact: true })
    .first()
    .click();
  await upload(admin, files[1], { pick: true });
  step();

  // 3. Admin: the archived project offers no upload.
  await Promise.all([
    admin.waitForResponse((r) => new URL(r.url()).searchParams.get('project_id') === archived.id),
    treeProject(admin, archived.name).click(),
  ]);
  assert.equal(await addButton(admin).count(), 0);
  step();

  // 4. Admin: project page -> Documents tab -> upload into its project, no picker.
  const polls = [];
  admin.on('response', (r) => {
    const match = new URL(r.url()).pathname.match(/^\/documents\/([^/]+)\/status$/);
    if (match) polls.push(`${match[1].slice(0, 8)}:${r.status()}`);
  });
  await openProjectDocuments(admin);
  await upload(admin, files[2]);
  step();

  // 5. The worker drains the jobs: all three rows turn ready without a reload.
  const rowStatuses = () =>
    admin.evaluate(() =>
      [...document.querySelectorAll('section[aria-labelledby="documents-heading"] tbody tr')].map(
        (row) => [
          row.querySelector('.title')?.textContent.trim(),
          row.querySelector('.status')?.getAttribute('data-status'),
        ],
      ),
    );
  try {
    await admin.waitForFunction(
      () => {
        const statuses = [
          ...document.querySelectorAll(
            'section[aria-labelledby="documents-heading"] tbody tr .status',
          ),
        ].map((cell) => cell.getAttribute('data-status'));
        return statuses.length === 3 && statuses.every((status) => status === 'ready');
      },
      null,
      { timeout: 60000 },
    );
  } catch (error) {
    console.error(`row statuses: ${JSON.stringify(await rowStatuses())}`);
    console.error(`status polls: ${JSON.stringify(polls)}`);
    throw error;
  }
  step();

  // 5b. Overview caught up without a page reload: three ready documents, all listed as latest.
  await admin.getByRole('tab', { name: t['projectPage.tabs.overview'], exact: true }).click();
  // The overview reuses DocumentsTable (F026); `.title` also holds the format badge.
  const latest = admin.locator('.latest tbody .title-text');
  await admin.waitForFunction(
    () => document.querySelectorAll('.latest tbody .title-text').length === 3,
    null,
    { timeout: 15000 },
  );
  assert.deepEqual((await latest.allTextContents()).sort(), files.map((file) => file.title).sort());
  await admin
    .locator('li', { hasText: t['upload.status.ready'] })
    .locator('strong', { hasText: '3' })
    .first()
    .waitFor();
  step();

  // 5c. Project archived while the admin uploads from its page: the server answers 409, and the
  // reloaded overview (onprojectsstale) shows the archived badge and removes the upload button.
  await admin.goto(`${origin}/?view=project&project=project-alpha`);
  await admin.locator('#project-heading', { hasText: 'Alpha project' }).waitFor();
  await admin.getByRole('tab', { name: t['projectPage.tabs.documents'], exact: true }).click();
  await addButton(admin).first().click();
  const late = library(admin).locator('dialog');
  await late.waitFor({ state: 'visible' });
  const [lateChooser] = await Promise.all([
    admin.waitForEvent('filechooser'),
    late.getByRole('button', { name: t['documents.upload.drop'], exact: true }).click(),
  ]);
  await lateChooser.setFiles({
    name: 'late.txt',
    mimeType: 'text/plain',
    buffer: Buffer.from('Too late.'),
  });
  await late.locator('#upload-title').fill('Quá muộn');
  const archivedStatus = await admin.evaluate(async () => {
    const session = await (await fetch('/auth/session')).json();
    const response = await fetch('/admin/projects/project-alpha/archive', {
      method: 'POST',
      headers: { 'X-CSRF-Token': session.csrf_token },
    });
    return response.status;
  });
  assert.equal(archivedStatus, 200);
  const [lateResponse] = await Promise.all([
    admin.waitForResponse(
      (r) =>
        new URL(r.url()).pathname === '/admin/documents/projects/project-alpha' &&
        r.request().method() === 'POST',
    ),
    late.getByRole('button', { name: t['documents.upload.submit'], exact: true }).click(),
  ]);
  assert.equal(lateResponse.status(), 409);
  assert.deepEqual(await lateResponse.json(), { detail: { code: 'project_archived' } });
  // The hidden Projects list has its own archived badges (F026): wait for the page header's.
  await admin
    .locator('.project-page .badge', { hasText: t['documents.libraries.archived'] })
    .first()
    .waitFor();
  await addButton(admin).first().waitFor({ state: 'detached' });
  step();

  // 6. Member beta sees the three documents in the library tree and on the project page.
  const member = await login('beta@example.test');
  await openDocuments(member);
  await treeProject(member, projectA.name).click();
  for (const file of files) await library(member).getByText(file.title, { exact: true }).waitFor();
  assert.equal(await addButton(member).count(), 0);
  await openProjectDocuments(member);
  for (const file of files) await library(member).getByText(file.title, { exact: true }).waitFor();
  assert.equal(await addButton(member).count(), 0);
  step();

  // 7. Outsider gamma: project A is not in the tree and no document is listed.
  const outsider = await login('gamma@example.test');
  await openDocuments(outsider);
  await library(outsider).locator('.empty').waitFor();
  assert.equal(await treeProject(outsider, projectA.name).count(), 0);
  for (const file of files)
    assert.equal(await outsider.getByText(file.title, { exact: true }).count(), 0);
  step();

  // 8. Beta asks in a project chat, then in a general chat (prompts are checked by Python).
  await member.goto(`${origin}/?view=project&project=${projectA.id}`);
  await member.locator('#project-heading', { hasText: projectA.name }).waitFor();
  await member.getByRole('button', { name: t['projectPage.newChat'], exact: true }).click();
  assert.equal(await ask(member, 'Hướng dẫn dự án nói gì?'), 200);
  await member.getByText(answer).first().waitFor();
  await member.goto(origin);
  assert.equal(await ask(member, 'Kho công ty có gì?'), 200);
  await member.getByText(answer).first().waitFor();
  step();

  assert.deepEqual(errors, []);
  console.log(`F025 E2E: ${checks} checks`);
} finally {
  await browser?.close();
  server.close();
}
