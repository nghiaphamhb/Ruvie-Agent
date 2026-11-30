/** F020 desktop HTTP-boundary checks: preparation, stop, warnings and reload. */
import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import { readFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';
import path from 'node:path';
const { chromium } = createRequire(import.meta.url)(
  process.env.RUVIE_PLAYWRIGHT_PATH || 'playwright',
);
const root = path.resolve(fileURLToPath(new URL('../dist/', import.meta.url)));
let saved = [],
  pending = null,
  generationCalls = 0,
  serial = 0;
const chat = {
  id: '00000000-0000-0000-0000-000000000020',
  title: 'Context test',
  version: 1,
  created_at: new Date().toISOString(),
  updated_at: new Date().toISOString(),
};
const frame = (name, data) => `event: ${name}\ndata: ${JSON.stringify(data)}\n\n`;
const server = createServer(async (req, res) => {
  if (req.url === '/chat' && req.method === 'POST') {
    let body = '';
    for await (const part of req) body += part;
    const input = JSON.parse(body);
    assert.ok(input.request_id);
    assert.equal(input.messages, undefined);
    const turn = {
      id: 'turn' + ++serial,
      attempt_id: 'attempt' + serial,
      question: input.message,
      answer: '',
      status: 'generating',
      model_id: 'one',
      citations: [],
      content_unavailable: false,
      context_flags: [],
    };
    saved.push(turn);
    pending = { res, turn };
    res.writeHead(200, { 'Content-Type': 'text/event-stream', 'Cache-Control': 'no-store' });
    res.write(
      frame('accepted', {
        conversation_id: chat.id,
        turn_id: turn.id,
        attempt_id: turn.attempt_id,
      }),
    );
    res.write(frame('context', { phase: 'preparing', flags: [] }));
    return;
  }
  if (req.url === '/release') {
    assert.ok(pending);
    const { res: stream, turn } = pending;
    pending = null;
    generationCalls++;
    turn.answer = 'Context answer';
    turn.status = 'completed';
    turn.context_flags = ['truncated', 'summary_failed'];
    stream.write(frame('context', { phase: 'ready', flags: turn.context_flags }));
    stream.write(frame('delta', { text: turn.answer }));
    stream.end(frame('completed', {}));
    res.writeHead(204).end();
    return;
  }
  if (req.url.endsWith('/stop') && req.method === 'POST') {
    assert.ok(pending);
    pending.turn.status = 'stopped';
    pending.res.end();
    pending = null;
    res
      .writeHead(200, { 'Content-Type': 'application/json' })
      .end(JSON.stringify({ status: 'stopped' }));
    return;
  }
  const target = path.resolve(
    root,
    '.' + new URL(req.url, 'http://test').pathname.replace(/\/$/, '/index.html'),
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
const browser = await chromium.launch({
  headless: true,
  executablePath: process.env.RUVIE_BROWSER_PATH || undefined,
});
try {
  for (const locale of ['vi-VN', 'en-US', 'ru-RU']) {
    saved = [];
    pending = null;
    generationCalls = 0;
    serial = 0;
    const labels = JSON.parse(
      await readFile(
        new URL(`../src/lib/i18n/locales/${locale}/translation.json`, import.meta.url),
        'utf8',
      ),
    );
    const context = await browser.newContext({
      viewport: { width: 1366, height: 900 },
      locale,
      colorScheme: locale === 'ru-RU' ? 'dark' : 'light',
    });
    const page = await context.newPage();
    const errors = [];
    page.on('pageerror', (e) => errors.push(e.message));
    await page.route('**/*', async (route) => {
      const url = new URL(route.request().url()),
        api = url.pathname;
      const json = (data) =>
        route.fulfill({ contentType: 'application/json', body: JSON.stringify(data) });
      if (api === '/auth/setup') return json({ requires_initial_admin: false });
      if (api === '/auth/session')
        return json({
          user: { id: 'owner', display_name: 'Owner', system_role: 'user' },
          csrf_token: 'csrf',
        });
      if (api === '/auth/presence') return json({});
      if (api === '/projects') return json({ items: [] });
      if (api === '/llm/connection')
        return json({ configured: true, configuration_version: 1, selected_model_id: 'one' });
      if (api === '/models')
        return json({
          models: [{ id: 'one', name: 'One' }],
          selected_model_id: 'one',
          selection_required: false,
          configuration_version: 1,
        });
      if (api === '/conversations')
        return json({ items: saved.length ? [chat] : [], next_cursor: null });
      if (api === `/conversations/${chat.id}`)
        return json({ conversation: chat, turns: saved, next_cursor: null });
      return route.continue();
    });
    await page.goto(origin);
    await page.locator('#question').fill('Context question');
    await page.locator('#question').press('Enter');
    await page.getByText(labels['chat.context.preparing'], { exact: true }).waitFor();
    const stop = page.getByRole('button', { name: labels['chat.stop'], exact: true });
    await stop.focus();
    assert.equal(await stop.isEnabled(), true);
    await page.screenshot({ path: `logs/f020-${locale}-preparing.png` });
    await page.keyboard.press('Enter');
    await page.getByText(labels['chat.stopped'], { exact: true }).waitFor();
    assert.equal(generationCalls, 0);
    await page.locator('#question').fill('Followup question');
    await page.locator('#question').press('Enter');
    await page.getByText(labels['chat.context.preparing'], { exact: true }).waitFor();
    await page.request.post(origin + '/release');
    await page.getByText('Context answer', { exact: true }).waitFor();
    const warning = labels['chat.context.truncated'] + ' ' + labels['chat.context.summary_failed'];
    await page.getByText(warning, { exact: true }).waitFor();
    await page.reload();
    await page.getByText('Context answer', { exact: true }).waitFor();
    await page.getByText(warning, { exact: true }).waitFor();
    assert.equal(generationCalls, 1);
    await page.screenshot({ path: `logs/f020-${locale}-ready.png` });
    assert.deepEqual(errors, []);
    await context.close();
    console.log(`PASS F020 ${locale}: preparing, keyboard stop, warning, reload`);
  }
} finally {
  pending?.res.end();
  await browser.close();
  server.closeAllConnections();
  await new Promise((resolve) => server.close(resolve));
}
