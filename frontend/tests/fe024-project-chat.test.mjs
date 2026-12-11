import assert from 'node:assert/strict';
import test from 'node:test';
import { fileURLToPath } from 'node:url';
import { createServer } from 'vite';
import { svelte } from '@sveltejs/vite-plugin-svelte';
import { loadState, json, frame, catalog } from './state-loader.mjs';

// FE024-007: chat in a project (project_id on create, chip data, read-only state).

const stream = (...events) =>
  new Response(
    new ReadableStream({
      start(controller) {
        for (const [type, data] of events) controller.enqueue(frame(type, data));
        controller.close();
      },
    }),
    { headers: { 'Content-Type': 'text/event-stream' } },
  );
const answered = (conversation, turn) =>
  stream(
    ['accepted', { conversation_id: conversation, turn_id: turn, attempt_id: turn + '-a' }],
    ['delta', { text: 'Answer' }],
    ['completed', {}],
  );
const refused = (status, code) => json({ detail: { code } }, status);
const detail = (project, answer = 'Saved answer') => ({
  conversation: { id: 'c1', title: 'Chat', version: 1, project },
  turns: [
    {
      id: 't1',
      attempt_id: 't1-a',
      question: 'First question',
      answer,
      citations: [],
      model_id: 'one',
      status: 'completed',
      content_unavailable: false,
    },
  ],
  next_cursor: null,
});

/** Run `body` with a fake fetch that answers each call with the next queued response. */
async function withFetch(responses, body) {
  const original = globalThis.fetch;
  const calls = [];
  globalThis.fetch = async (url, init = {}) => {
    calls.push({ url, init, body: init.body ? JSON.parse(init.body) : undefined });
    const next = responses.shift();
    assert.ok(next, `unexpected request ${url}`);
    return typeof next === 'function' ? next(url, init) : next;
  };
  try {
    await body(calls);
  } finally {
    globalThis.fetch = original;
  }
}

async function chatState() {
  const { createChatState } = await loadState('../src/lib/features/chat/chat-state.svelte.ts');
  return createChatState({
    csrfToken: 'csrf',
    getCatalog: () => catalog,
    isLocked: () => false,
    onexpired() {},
    onModelUnavailable() {},
  });
}
const chats = (calls) => calls.filter((call) => call.url === '/chat');
const lists = () => json({ items: [], next_cursor: null });

test('a project chat sends project_id once, then continues by conversation', async () => {
  const chat = await chatState();
  await withFetch([answered('c1', 't1'), lists(), answered('c1', 't2'), lists()], async (calls) => {
    chat.startInProject({ id: 'p1', name: 'Alpha' });
    assert.deepEqual(chat.project, { id: 'p1', name: 'Alpha', archived: false });
    chat.draft = 'First';
    await chat.submit();
    chat.draft = 'Second';
    await chat.submit();
    const [first, second] = chats(calls).map((call) => call.body);
    assert.equal(first.project_id, 'p1');
    assert.equal(first.conversation_id, undefined);
    assert.equal(second.conversation_id, 'c1');
    assert.equal(second.project_id, undefined);
    assert.equal(chat.project?.name, 'Alpha', 'the chip stays for the created conversation');
    assert.equal(chat.readOnly, null);
  });
  chat.dispose();
});

test('a general new chat never sends project_id', async () => {
  const chat = await chatState();
  await withFetch([answered('c1', 't1'), lists()], async (calls) => {
    chat.draft = 'Question';
    await chat.submit();
    assert.equal(chats(calls)[0].body.project_id, undefined);
    assert.equal(chat.project, null);
  });
  chat.dispose();
});

for (const [status, code, reason] of [
  [404, 'project_not_found', 'unavailable'],
  [409, 'project_archived', 'archived'],
]) {
  test(`starting in a project refused with ${code} keeps the question`, async () => {
    const chat = await chatState();
    await withFetch([refused(status, code)], async (calls) => {
      chat.startInProject({ id: 'p1', name: 'Alpha' });
      chat.draft = 'Where is the guide?';
      await chat.submit();
      assert.equal(chat.readOnly, reason);
      assert.equal(chat.draft, 'Where is the guide?');
      assert.equal(chat.turns.length, 0);
      assert.equal(chat.conversationId, null);
      assert.equal(chat.historyError, false);
      await chat.submit();
      assert.equal(chats(calls).length, 1, 'a read-only chat sends nothing');
    });
    chat.dispose();
  });
}

test('403 on a new turn makes the conversation read-only and keeps the typed text', async () => {
  const chat = await chatState();
  await withFetch(
    [
      json(detail({ id: 'p1', name: 'Alpha', archived: false })),
      refused(403, 'project_access_required'),
    ],
    async (calls) => {
      await chat.open('c1');
      assert.equal(chat.readOnly, null);
      assert.equal(chat.project?.id, 'p1');
      chat.draft = 'Anything newer?';
      await chat.submit();
      assert.equal(chat.readOnly, 'access');
      assert.equal(chat.draft, 'Anything newer?');
      assert.deepEqual(
        chat.turns.map((turn) => turn.question),
        ['First question'],
      );
      assert.equal(chat.turns[0].answer, 'Saved answer');
      await chat.retry(chat.turns[0].id);
      assert.equal(chats(calls).length, 1, 'retry is blocked too');
    },
  );
  chat.dispose();
});

test('403 on a retry reloads the saved answer and locks the conversation', async () => {
  const chat = await chatState();
  await withFetch(
    [json(detail(null)), refused(403, 'project_access_required'), json(detail(null))],
    async (calls) => {
      await chat.open('c1');
      await chat.retry(chat.turns[0].id);
      assert.ok(calls[1].url.endsWith('/conversations/c1/turns/t1/retry'));
      assert.equal(chat.readOnly, 'access');
      assert.equal(chat.turns[0].answer, 'Saved answer');
      assert.equal(chat.busy, false);
    },
  );
  chat.dispose();
});

test('history sets the chip and locks an archived project; reset clears both', async () => {
  const chat = await chatState();
  await withFetch(
    [json(detail({ id: 'p1', name: 'Alpha', archived: true })), json(detail(null))],
    async () => {
      await chat.open('c1');
      assert.equal(chat.readOnly, 'archived');
      assert.equal(chat.project?.name, 'Alpha');
      await chat.open('c1');
      assert.equal(chat.readOnly, null, 'a general (or no longer readable) project is not locked');
      assert.equal(chat.project, null);
    },
  );
  chat.startInProject({ id: 'p1', name: 'Alpha' });
  chat.reset();
  assert.equal(chat.project, null);
  assert.equal(chat.readOnly, null);
  chat.dispose();
});

test('malformed project data is ignored', async () => {
  const chat = await chatState();
  await withFetch([json(detail({ id: 'p1', name: '', archived: 'yes' }))], async () => {
    await chat.open('c1');
    assert.equal(chat.project, null);
    assert.equal(chat.readOnly, null);
  });
  chat.dispose();
});

test('streamChat keeps project codes and treats other 403s as before', async () => {
  const { streamChat, ChatApiError } = await loadState('../src/lib/features/chat/chat-api.ts');
  const run = (operation) =>
    streamChat('Q', () => {}, undefined, 'one', { requestId: 'r', csrfToken: 'x', ...operation });
  await withFetch(
    [
      refused(403, 'project_access_required'),
      refused(404, 'project_not_found'),
      refused(404, 'conversation_not_found'),
      refused(403, 'csrf_or_origin_invalid'),
    ],
    async (calls) => {
      // HistoryError (a separately loaded module, so compared by shape, not instanceof).
      await assert.rejects(
        run({ conversationId: 'c1', projectId: 'p1' }),
        (error) =>
          error.name === 'Error' &&
          error.status === 403 &&
          error.code === 'project_access_required',
      );
      assert.equal(calls[0].body.project_id, undefined, 'never with an existing conversation');
      await assert.rejects(run({ projectId: 'p1' }), (error) => error.code === 'project_not_found');
      assert.equal(calls[1].body.project_id, 'p1');
      await assert.rejects(
        run({ conversationId: 'c1' }),
        (error) => error.code === 'conversation_not_found',
      );
      await assert.rejects(
        run({}),
        (error) => error instanceof ChatApiError && error.code === 'network_error',
      );
    },
  );
});

test('chat view shows the read-only reason and locks the composer in every locale', async (t) => {
  const server = await createServer({
    root: fileURLToPath(new URL('../', import.meta.url)),
    cacheDir: fileURLToPath(new URL('../dist/.project-chat-test-cache', import.meta.url)),
    configFile: false,
    plugins: [svelte()],
    server: { middlewareMode: true, hmr: false },
    appType: 'custom',
  });
  try {
    const { render } = await server.ssrLoadModule('svelte/server');
    const { default: ChatView } = await server.ssrLoadModule(
      '/src/lib/features/chat/ChatView.svelte',
    );
    const { initI18n, setLocale, i18n } = await server.ssrLoadModule('/src/lib/i18n/index.ts');
    await initI18n();
    const props = {
      name: 'An',
      turns: [],
      draft: 'Kept text',
      visible: true,
      disabled: false,
      modelDisabled: false,
      modelLoading: false,
      catalog,
      oninput() {},
      onsubmit() {},
    };
    for (const locale of ['vi-VN', 'en-US', 'ru-RU']) {
      await t.test(locale, async () => {
        await setLocale(locale);
        let current;
        i18n.subscribe((value) => {
          current = value;
        })();
        const open = render(ChatView, { props }).body;
        assert.doesNotMatch(open, /chat-read-only/);
        assert.doesNotMatch(open, /<button class="send-button[^"]*" type="submit" disabled/);
        for (const reason of ['access', 'unavailable', 'archived']) {
          const key = `chat.readOnly.${reason}`;
          assert.notEqual(current.t(key), key, `${locale} has ${key}`);
          const html = render(ChatView, { props: { ...props, readOnlyReason: reason } }).body;
          assert.match(html, /class="chat-read-only[^"]*"[^>]*role="status"/);
          assert.ok(html.includes(current.t(key)));
          assert.match(html, /<button class="send-button[^"]*" type="submit" disabled/);
        }
        for (const key of ['chat.projectChip', 'projectPage.newChat'])
          assert.notEqual(current.t(key), key, `${locale} has ${key}`);
      });
    }
  } finally {
    await server.close();
  }
});
