/**
 * BE024-008 / FE024-006: project workspace wave (a) through the real UI and API.
 *
 * Launched by backend/tests/test_be024_008_wave_a_e2e.py with a disposable backend and database.
 * Admin "alpha" creates a project, adds member "beta", archives it and purges it; "beta"
 * checks the document library tree, the project page and losing access after archive.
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
const project = { code: 'wave-a', name: 'Dự án nghiệm thu', description: 'Dự án thử của BE024.' };
let browser;
const errors = [];
// Bodies of project/document responses received by the member; none may contain an email.
const memberBodies = [];
let checks = 0;
try {
  browser = await chromium.launch({
    headless: true,
    executablePath: process.env.RUVIE_BROWSER_PATH,
  });

  async function login(email, { capture = false } = {}) {
    const context = await browser.newContext({
      locale: 'vi-VN',
      viewport: { width: 1366, height: 768 },
    });
    const page = await context.newPage();
    page.setDefaultTimeout(15000);
    page.on('pageerror', (error) => errors.push(error.message));
    if (capture)
      page.on('response', async (response) => {
        const url = new URL(response.url());
        if (!/^\/(projects|documents)(\/|$)/.test(url.pathname)) return;
        try {
          memberBodies.push({ path: url.pathname, body: await response.text() });
        } catch {
          // Aborted requests have no body to inspect.
        }
      });
    await page.goto(origin);
    await page.getByLabel('Email', { exact: true }).fill(email);
    await page.getByLabel('Mật khẩu', { exact: true }).fill(process.env.RUVIE_E2E_PASSWORD);
    await page.getByRole('button', { name: 'Đăng nhập', exact: true }).click();
    await page.locator('.workspace-shell').waitFor();
    return page;
  }
  const tree = (page) =>
    page.getByRole('navigation', { name: t['documents.libraries.label'], exact: true });
  const adminRow = (page) =>
    page.locator('tbody tr', { has: page.getByText(project.code, { exact: true }) });

  // 1. Admin creates the project through the form dialog.
  const admin = await login('alpha@example.test');
  await admin.goto(`${origin}/?view=admin-projects`);
  await admin.locator('#admin-projects-caption').waitFor({ state: 'attached' });
  await admin.getByRole('button', { name: t['adminProjects.createTitle'], exact: true }).click();
  const form = admin.locator('dialog[open]');
  // The code label also wraps its help text, so its accessible name only starts with the label.
  await form.getByLabel(t['adminProjects.fields.code']).fill(project.code);
  await form.getByLabel(t['adminProjects.fields.name'], { exact: true }).fill(project.name);
  // A textarea inside its label adds its own text to the label name; the form has one textarea.
  await form.locator('textarea').fill(project.description);
  const [created] = await Promise.all([
    admin.waitForResponse(
      (r) => new URL(r.url()).pathname === '/admin/projects' && r.request().method() === 'POST',
    ),
    form.getByRole('button', { name: t['adminProjects.create'], exact: true }).click(),
  ]);
  assert.equal(created.status(), 201);
  const projectId = (await created.json()).id;
  await form.waitFor({ state: 'detached' });
  await adminRow(admin).waitFor();
  checks++;

  // 2. Admin opens the project page and adds Beta; the admin member table shows emails.
  await adminRow(admin).getByRole('button', { name: project.name, exact: true }).click();
  await admin.locator('#project-heading', { hasText: project.name }).waitFor();
  await admin.getByRole('tab', { name: t['projectPage.tabs.members'], exact: true }).click();
  await admin
    .getByRole('button', { name: t['adminProjects.members.addTitle'], exact: true })
    .click();
  const addDialog = admin.locator('dialog[open]');
  await addDialog.getByLabel(t['adminProjects.members.search'], { exact: true }).fill('beta');
  const addBeta = addDialog.getByRole('button', {
    name: t['adminProjects.members.addNamed'].replace('{{name}}', 'Beta'),
    exact: true,
  });
  const [added] = await Promise.all([
    admin.waitForResponse(
      (r) =>
        new URL(r.url()).pathname === `/admin/projects/${projectId}/members` &&
        r.request().method() === 'POST',
    ),
    addBeta.click(),
  ]);
  assert.equal(added.status(), 201);
  await addDialog.getByText(t['adminProjects.members.alreadyMember'], { exact: true }).waitFor();
  await addDialog
    .getByRole('button', { name: t['adminProjects.members.done'], exact: true })
    .click();
  // The email sits under the name in the same cell (F026), so match its own span.
  await admin.locator('.members .user-email', { hasText: 'beta@example.test' }).waitFor();
  checks++;

  // 3. Beta sees the new project and the seeded project document in the library tree.
  const member = await login('beta@example.test', { capture: true });
  await member.goto(`${origin}/?view=documents`);
  const library = member.locator('section[aria-labelledby="documents-heading"]');
  await library.getByText('Beta guide', { exact: true }).waitFor();
  await library
    .getByRole('columnheader', { name: t['documents.columns.library'], exact: true })
    .waitFor();
  await library.getByRole('cell', { name: 'Beta project', exact: true }).waitFor();
  await tree(member).getByRole('button', { name: project.name, exact: true }).waitFor();
  assert.equal(
    await tree(member).getByRole('button', { name: 'Alpha project', exact: true }).count(),
    0,
    'members see only their own projects',
  );
  await tree(member).getByRole('button', { name: project.name, exact: true }).click();
  await library.locator('.empty').waitFor();
  checks++;

  // 4. Beta's project page has four tabs (My conversations since FE024-008) and shows display names, never emails.
  await member.goto(`${origin}/?view=project&project=${projectId}`);
  await member.locator('#project-heading', { hasText: project.name }).waitFor();
  // The hidden Projects list also renders the description on its card (F026): scope to the page.
  await member.locator('.project-page').getByText(project.description, { exact: true }).waitFor();
  assert.equal(await member.getByRole('tab').count(), 4);
  await member.getByRole('tab', { name: t['projectPage.tabs.members'], exact: true }).click();
  // Beta views their own row, which also shows "(you)", so match the name span (F026).
  await member.locator('.members .user-name', { hasText: 'Beta' }).waitFor();
  assert.equal(
    await member
      .getByRole('columnheader', { name: t['projectPage.members.email'], exact: true })
      .count(),
    0,
  );
  assert.ok(!(await member.locator('body').innerText()).includes('@example.test'));
  await member.getByRole('tab', { name: t['projectPage.tabs.documents'], exact: true }).click();
  await member.locator('#documents-heading').waitFor();
  assert.equal(await member.locator('nav.library-tree').count(), 0, 'library is locked');
  checks++;

  // 5. Admin archives the project; Beta loses it from the tree and the project page.
  await admin.goto(`${origin}/?view=admin-projects`);
  await adminRow(admin)
    .getByRole('button', {
      name: t['adminProjects.actions.archiveNamed'].replace('{{name}}', project.name),
      exact: true,
    })
    .click();
  const archiveDialog = admin.locator('dialog[open]');
  await Promise.all([
    admin.waitForResponse(
      (r) => new URL(r.url()).pathname === `/admin/projects/${projectId}/archive`,
    ),
    archiveDialog
      .getByRole('button', { name: t['adminProjects.actions.archive'], exact: true })
      .click(),
  ]);
  await adminRow(admin)
    .getByRole('button', {
      name: t['adminProjects.actions.purgeNamed'].replace('{{name}}', project.name),
      exact: true,
    })
    .waitFor();
  await member.goto(`${origin}/?view=documents`);
  await library.getByText('Beta guide', { exact: true }).waitFor();
  assert.equal(
    await tree(member).getByRole('button', { name: project.name, exact: true }).count(),
    0,
  );
  await member.goto(`${origin}/?view=project&project=${projectId}`);
  await member.getByText(t['projectPage.unavailable'], { exact: true }).waitFor();
  await member.waitForURL((url) => url.searchParams.get('view') === 'projects');
  checks++;

  // 6. Purge stays disabled until the exact code is typed, then removes the row.
  await adminRow(admin)
    .getByRole('button', {
      name: t['adminProjects.actions.purgeNamed'].replace('{{name}}', project.name),
      exact: true,
    })
    .click();
  const purgeDialog = admin.locator('dialog[open]');
  const confirmPurge = purgeDialog.getByRole('button', {
    name: t['adminProjects.actions.purge'],
    exact: true,
  });
  const typed = purgeDialog.locator('input');
  await typed.fill('WAVE-A');
  assert.equal(await confirmPurge.isDisabled(), true, 'code comparison is case-sensitive');
  await typed.fill(project.code);
  assert.equal(await confirmPurge.isEnabled(), true);
  const [purged] = await Promise.all([
    admin.waitForResponse(
      (r) => new URL(r.url()).pathname === `/admin/projects/${projectId}/purge`,
    ),
    confirmPurge.click(),
  ]);
  assert.equal(purged.status(), 202);
  await adminRow(admin).waitFor({ state: 'detached' });
  checks++;

  // No project or document response sent to the member contains an email address.
  assert.ok(memberBodies.length >= 5, `captured ${memberBodies.length} member responses`);
  for (const { path: source, body } of memberBodies)
    assert.ok(!body.includes('@example.test'), `${source} exposes an email`);
  checks++;

  assert.deepEqual(errors, []);
  console.log(
    `BE024 wave (a) E2E: ${checks} checks, ${memberBodies.length} member responses inspected`,
  );
} finally {
  await browser?.close();
  server.close();
}
