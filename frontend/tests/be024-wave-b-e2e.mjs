/**
 * BE024-012 / FE024-009: project chat wave (b) through the real UI and API.
 *
 * Launched by backend/tests/test_be024_012_wave_b_e2e.py with a disposable backend and database.
 * Member "beta" chats in a general chat and in project-beta, checks History (label, filter)
 * and the project's "My conversations" tab. Admin "alpha" chats in project-beta, then
 * archives and purges it through the API; both see the read-only state, and beta loses
 * the project conversation from History.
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
const project = { id: 'project-beta', name: 'Beta project', code: 'beta' };
// The fake provider always streams this answer.
const answer = "Answer from Alpha's guide.";
const questions = {
  general: 'Kho công ty có gì?',
  project: 'Hướng dẫn Beta nói gì?',
  admin: 'Quản trị hỏi trong dự án Beta',
  refused: 'Còn gì nữa?',
};
let browser;
const errors = [];
// Chat and history responses received by the member; none may leak a URI or an email.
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
        if (!/^\/(chat|conversations)(\/|$)/.test(url.pathname)) return;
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

  /** Send one question; return the /chat response status and the open conversation id. */
  async function ask(page, question) {
    // Sending waits for the model catalog: the picker is disabled until it loads.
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
      // The send button comes back once the streamed answer has finished.
      await page.waitForURL(/[?&]conversation=/);
      await page.getByRole('button', { name: 'Gửi câu hỏi', exact: true }).waitFor();
    }
    return { status: response.status(), id: new URL(page.url()).searchParams.get('conversation') };
  }

  /** Call an admin route with the page's own session and CSRF token. */
  const adminPost = (page, route, body) =>
    page.evaluate(
      async ({ route, body }) => {
        const session = await (await fetch('/auth/session')).json();
        const response = await fetch(route, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': session.csrf_token },
          ...(body ? { body: JSON.stringify(body) } : {}),
        });
        return response.status;
      },
      { route, body },
    );
  const chip = (page) => page.locator('.chat-project-chip');
  const readOnly = (page) => page.locator('.chat-read-only');
  const historyRows = (page) =>
    page.locator('.view-panel:not([hidden]) .history-page .history-row');

  // 1. Beta asks a general question: no chip, company library only (checked by Python).
  const member = await login('beta@example.test', { capture: true });
  const general = await ask(member, questions.general);
  assert.equal(general.status, 200);
  await member.getByText(answer).first().waitFor();
  assert.equal(await chip(member).count(), 0);
  checks++;
  console.log(`step ${checks} ok`);

  // 2. Beta starts a chat from the project page; the chip stays after the first answer.
  await member.goto(`${origin}/?view=project&project=${project.id}`);
  await member.locator('#project-heading', { hasText: project.name }).waitFor();
  await member.getByRole('button', { name: t['projectPage.newChat'], exact: true }).click();
  await chip(member)
    .filter({ hasText: fill('chat.projectChip', { name: project.name }) })
    .waitFor();
  const projectChat = await ask(member, questions.project);
  assert.equal(projectChat.status, 200);
  assert.notEqual(projectChat.id, general.id);
  await member.getByText(answer).first().waitFor();
  await chip(member).waitFor();
  checks++;
  console.log(`step ${checks} ok`);

  // 3. History: the project row carries a label; the filter keeps only that conversation.
  await member.getByRole('button', { name: t['workspace.conversationMenu'], exact: true }).click();
  await historyRows(member).nth(1).waitFor();
  assert.equal(await historyRows(member).count(), 2);
  const labelled = historyRows(member).filter({ hasText: questions.project });
  assert.equal(await labelled.locator('.project-name').textContent(), project.name);
  // A general conversation is labelled with the company library, not left blank.
  assert.equal(
    await historyRows(member)
      .filter({ hasText: questions.general })
      .locator('.project-name')
      .textContent(),
    t['history.company'],
  );
  await member
    .getByRole('button', {
      name: fill('history.filter.label', { name: t['history.filter.all'] }),
      exact: true,
    })
    .click();
  const [filtered] = await Promise.all([
    member.waitForResponse((r) => new URL(r.url()).searchParams.get('project_id') === project.id),
    member.getByRole('menuitemradio', { name: new RegExp(project.name) }).click(),
  ]);
  assert.equal(filtered.status(), 200);
  await historyRows(member).filter({ hasText: questions.general }).waitFor({ state: 'detached' });
  assert.equal(await historyRows(member).count(), 1);
  checks++;
  console.log(`step ${checks} ok`);

  // 4. The project's "My conversations" tab lists the chat and opens it with the chip.
  await member.goto(`${origin}/?view=project&project=${project.id}`);
  await member.getByRole('tab', { name: t['projectPage.tabs.conversations'], exact: true }).click();
  const link = member.locator('.conversation-link', { hasText: questions.project });
  await link.waitFor();
  assert.equal(await member.locator('.conversation-link').count(), 1);
  await link.click();
  await member.waitForURL(new RegExp(`conversation=${projectChat.id}`));
  await chip(member).waitFor();
  checks++;
  console.log(`step ${checks} ok`);

  // 5. The admin chats in the same project, then archives it through the API.
  const admin = await login('alpha@example.test');
  await admin.goto(`${origin}/?view=project&project=${project.id}`);
  await admin.locator('#project-heading', { hasText: project.name }).waitFor();
  await admin.getByRole('button', { name: t['projectPage.newChat'], exact: true }).click();
  const adminChat = await ask(admin, questions.admin);
  assert.equal(adminChat.status, 200);
  assert.equal(await adminPost(admin, `/admin/projects/${project.id}/archive`), 200);
  checks++;
  console.log(`step ${checks} ok`);

  // 6. The admin reopens the conversation: locked at once with the "archived" reason.
  await admin.goto(`${origin}/?conversation=${adminChat.id}`);
  await readOnly(admin).filter({ hasText: t['chat.readOnly.archived'] }).waitFor();
  await admin.locator('#question').fill('Thử gửi');
  assert.equal(await admin.locator('.send-button').isDisabled(), true);
  checks++;
  console.log(`step ${checks} ok`);

  // 7. The member is refused on send (403): the text stays, no turn is added, sending locks.
  await member.goto(`${origin}/?conversation=${projectChat.id}`);
  await member.getByText(questions.project, { exact: true }).first().waitFor();
  const refused = await ask(member, questions.refused);
  assert.equal(refused.status, 403);
  await readOnly(member).filter({ hasText: t['chat.readOnly.access'] }).waitFor();
  assert.equal(await member.locator('#question').inputValue(), questions.refused);
  assert.equal(await member.getByText(questions.refused, { exact: true }).count(), 0);
  assert.equal(await member.locator('.send-button').isDisabled(), true);
  checks++;
  console.log(`step ${checks} ok`);

  // 8. Purge needs the exact code; afterwards the project chat leaves the member's History.
  const purge = `/admin/projects/${project.id}/purge`;
  assert.equal(await adminPost(admin, purge, { confirm_code: 'BETA' }), 422);
  assert.equal(await adminPost(admin, purge, { confirm_code: project.code }), 202);
  await member.goto(`${origin}/?view=history`);
  await historyRows(member).first().waitFor();
  assert.equal(await historyRows(member).count(), 1);
  assert.equal(
    await historyRows(member).first().locator('.chat-link').textContent(),
    questions.general,
  );
  checks++;
  console.log(`step ${checks} ok`);

  // No chat or history response sent to the member contains a URI or an email.
  assert.ok(memberBodies.length >= 8, `captured ${memberBodies.length} member responses`);
  for (const { path: source, body } of memberBodies) {
    assert.ok(!body.includes('@example.test'), `${source} exposes an email`);
    assert.ok(!body.includes('://'), `${source} exposes a URI`);
  }
  checks++;
  console.log(`step ${checks} ok`);

  assert.deepEqual(errors, []);
  console.log(
    `BE024 wave (b) E2E: ${checks} checks, ${memberBodies.length} member responses inspected`,
  );
} finally {
  await browser?.close();
  server.close();
}
