import assert from 'node:assert/strict';
import test from 'node:test';
import { streamChat, ChatApiError } from '../src/lib/features/chat/chat-api.ts';
import { loadState, json, frame, catalog } from './state-loader.mjs';

test('context frames expose only allowlisted phase and flags', async () => {
  const original = globalThis.fetch;
  try {
    globalThis.fetch = async () =>
      new Response(
        new ReadableStream({
          start(c) {
            c.enqueue(frame('context', { phase: 'preparing', flags: [] }));
            c.enqueue(
              frame('context', {
                phase: 'ready',
                flags: ['truncated', 'query_fallback'],
                summary: 'PRIVATE',
              }),
            );
            c.enqueue(frame('completed', {}));
            c.close();
          },
        }),
        { headers: { 'Content-Type': 'text/event-stream' } },
      );
    const events = [];
    await streamChat('Question', (event) => events.push(event));
    assert.deepEqual(events[0], { type: 'context', phase: 'preparing', flags: [] });
    assert.deepEqual(events[1], {
      type: 'context',
      phase: 'ready',
      flags: ['truncated', 'query_fallback'],
    });
    assert.ok(!JSON.stringify(events).includes('PRIVATE'));
    for (const data of [
      { phase: 'unknown', flags: [] },
      { phase: 'ready', flags: ['private_source'] },
      { phase: 'ready', flags: 'truncated' },
    ]) {
      globalThis.fetch = async () =>
        new Response(frame('context', data), { headers: { 'Content-Type': 'text/event-stream' } });
      await assert.rejects(
        streamChat('Question', () => {}),
        (error) => error instanceof ChatApiError && error.code === 'protocol_error',
      );
    }
  } finally {
    globalThis.fetch = original;
  }
});

test('context errors remain safe localized codes', async () => {
  const original = globalThis.fetch;
  try {
    for (const code of [
      'context_limit_exceeded',
      'context_preparation_timeout',
      'context_changed',
    ]) {
      globalThis.fetch = async () =>
        new Response(frame('error', { code, message: 'PRIVATE' }), {
          headers: { 'Content-Type': 'text/event-stream' },
        });
      await assert.rejects(
        streamChat('Question', () => {}),
        (error) => error.code === code && error.uiMessage.key === `chat.errors.${code}`,
      );
    }
  } finally {
    globalThis.fetch = original;
  }
});

test('chat state keeps preparing nonterminal and restores safe flags on reload', async () => {
  const { createChatState } = await loadState('../src/lib/features/chat/chat-state.svelte.ts');
  const original = globalThis.fetch;
  let controller;
  const chat = createChatState({
    csrfToken: 'csrf',
    getCatalog: () => catalog,
    isLocked: () => false,
    onexpired() {},
    onModelUnavailable() {},
  });
  globalThis.fetch = async (url, init) => {
    if (init.method === 'POST')
      return new Response(
        new ReadableStream({
          start(c) {
            controller = c;
          },
        }),
        { headers: { 'Content-Type': 'text/event-stream' } },
      );
    if (url === '/conversations') return json({ items: [], next_cursor: null });
    return json({
      conversation: { id: 'chat' },
      turns: [
        {
          id: 'turn',
          question: 'Question',
          answer: 'Answer',
          status: 'completed',
          citations: [],
          context_flags: ['truncated', 'private_source'],
        },
      ],
      next_cursor: null,
    });
  };
  try {
    chat.draft = 'Question';
    const pending = chat.submit();
    await new Promise((resolve) => setImmediate(resolve));
    controller.enqueue(
      frame('accepted', { conversation_id: 'chat', turn_id: 'turn', attempt_id: 'attempt' }),
    );
    controller.enqueue(frame('context', { phase: 'preparing', flags: [] }));
    await new Promise((resolve) => setImmediate(resolve));
    assert.equal(chat.busy, true);
    assert.equal(chat.turns[0].contextPhase, 'preparing');
    controller.enqueue(
      frame('context', { phase: 'ready', flags: ['summary_failed', 'truncated'] }),
    );
    controller.enqueue(frame('delta', { text: 'Answer' }));
    controller.enqueue(frame('completed', {}));
    controller.close();
    await pending;
    assert.equal(chat.turns[0].status, 'completed');
    assert.deepEqual(chat.turns[0].contextFlags, ['summary_failed', 'truncated']);
    await chat.open('chat');
    assert.deepEqual(chat.turns[0].contextFlags, ['truncated']);
    chat.reset();
    assert.equal(chat.turns.length, 0);
  } finally {
    chat.dispose();
    globalThis.fetch = original;
  }
});
