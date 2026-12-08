import assert from 'node:assert/strict';
import test from 'node:test';
import { loadState, catalog, json, frame } from './state-loader.mjs';

test('Stop retains committed partial text and retry uses the durable turn without duplicating the question', async () => {
  const module = await loadState('../src/lib/features/chat/chat-state.svelte.ts');
  const originalFetch = globalThis.fetch,
    requests = [];
  try {
    globalThis.fetch = async (path, init) => {
      if (path === '/conversations') return json({ items: [], next_cursor: null });
      if (path.endsWith('/stop')) return json({ attempt_id: 'attempt', status: 'stopped' });
      if (init.method === 'GET')
        return json({
          conversation: { id: 'chat', title: 'Original question', version: 1 },
          turns: [
            {
              id: 'turn',
              attempt_id: 'attempt',
              question: 'Original question',
              answer: 'Partial',
              model_id: 'one',
              citations: [],
              status: 'stopped',
              content_unavailable: false,
            },
          ],
          next_cursor: null,
        });
      let controller;
      const stream = new ReadableStream({
        start(c) {
          controller = c;
        },
      });
      requests.push({ path, body: JSON.parse(init.body), controller });
      controller.enqueue(
        frame('accepted', {
          conversation_id: 'chat',
          turn_id: 'turn',
          attempt_id: requests.length === 1 ? 'attempt' : 'retry-attempt',
        }),
      );
      init.signal.addEventListener('abort', () => controller.error(new Error('aborted')), {
        once: true,
      });
      return new Response(stream, { headers: { 'Content-Type': 'text/event-stream' } });
    };
    const chat = module.createChatState({
      csrfToken: 'csrf',
      onexpired() {
        assert.fail('unexpected logout');
      },
      getCatalog: () => catalog,
      isLocked: () => false,
      onModelUnavailable() {},
    });
    chat.draft = 'Original question';
    const first = chat.submit();
    await new Promise((resolve) => setTimeout(resolve, 0));
    requests[0].controller.enqueue(frame('delta', { text: 'Partial' }));
    await new Promise((resolve) => setTimeout(resolve, 0));
    await chat.stop();
    assert.equal(chat.busy, false);
    assert.equal(chat.turns[0].status, 'stopped');
    assert.equal(chat.turns[0].answer, 'Partial');
    assert.deepEqual(chat.turns[0].citations, []);
    await first;
    chat.draft = 'Unsent draft';
    const retry = chat.retry(chat.turns[0].id);
    await new Promise((resolve) => setTimeout(resolve, 0));
    assert.equal(requests[1].path, '/conversations/chat/turns/turn/retry');
    assert.deepEqual(Object.keys(requests[1].body).sort(), ['model_id', 'request_id']);
    assert.equal(requests[1].body.model_id, 'one');
    assert.equal(chat.turns.length, 1);
    assert.equal(chat.draft, 'Unsent draft');
    requests[1].controller.enqueue(frame('delta', { text: 'Replacement' }));
    requests[1].controller.enqueue(frame('completed', {}));
    await retry;
    assert.equal(chat.turns[0].answer, 'Replacement');
    assert.equal(chat.turns[0].status, 'completed');
    chat.dispose();
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test('LLM initialization is idempotent and failed preference change preserves the confirmed model', async () => {
  const module = await loadState('../src/lib/features/ai/models/models-state.svelte.ts');
  assert.ok(module, 'LLM feature owner must exist');
  const originalFetch = globalThis.fetch;
  const calls = [];
  try {
    globalThis.fetch = async (path, init = {}) => {
      calls.push({ path, init });
      if (init.method === 'PATCH') return json({ detail: 'secret provider detail' }, 503);
      return path === '/models'
        ? json(catalog)
        : json({
            configured: true,
            configuration_version: 1,
            selected_model_id: 'one',
          });
    };
    const llm = module.createLlmState({
      csrfToken: 'csrf',
      onexpired() {
        assert.fail('unexpected logout');
      },
      isLocked: () => false,
    });
    await Promise.all([llm.initialize(), llm.initialize()]);
    assert.equal(calls.filter((c) => c.path === '/models').length, 1);
    await llm.chooseModel('two');
    assert.equal(llm.catalog.selected_model_id, 'one');
    assert.ok(llm.modelError);
    assert.ok(!JSON.stringify(llm.modelError).includes('secret provider detail'));
    llm.dispose();
    assert.equal(llm.apiKey, undefined);
    assert.equal(llm.catalog, null);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test('submitting without a valid model reports configuration error and retains the draft without a request', async () => {
  const { createChatState } = await loadState('../src/lib/features/chat/chat-state.svelte.ts');
  const originalFetch = globalThis.fetch;
  let notices = 0;
  try {
    globalThis.fetch = () => assert.fail('Missing model must not send an API request');
    for (const value of [
      null,
      { ...catalog, selection_required: true },
      { ...catalog, selected_model_id: null },
      { ...catalog, selected_model_id: 'missing' },
    ]) {
      const chat = createChatState({
        getCatalog: () => value,
        isLocked: () => false,
        onexpired() {},
        onModelUnavailable() {},
        onMissingModel() {
          notices++;
        },
      });
      chat.draft = 'Software fails to start';
      await chat.submit();
      assert.equal(chat.draft, 'Software fails to start');
      assert.equal(chat.turns.length, 0);
      assert.equal(chat.busy, false);
      chat.dispose();
    }
    assert.equal(notices, 4);
  } finally {
    globalThis.fetch = originalFetch;
  }
});
