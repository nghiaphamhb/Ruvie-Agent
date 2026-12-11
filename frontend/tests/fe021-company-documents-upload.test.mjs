import assert from 'node:assert/strict';
import test from 'node:test';
import { setImmediate as flush } from 'node:timers/promises';
import { loadState, json } from './state-loader.mjs';

const mod = await loadState('../src/lib/features/documents/documents-state.svelte.ts');
const row = (id = 'one', status = 'pending') => ({
  document_id: id,
  title: `Guide ${id}`,
  original_filename: 'guide.txt',
  mime_type: 'text/plain',
  size_bytes: 5,
  status,
  uploaded_at: '2026-12-07T09:00:00Z',
  uploader: null,
  error_code: null,
  // List rows carry their library (FE024-001); a receipt may too, the state sets it anyway.
  library: { type: 'company', project: null },
});

function owner(t, onexpired = () => {}, onadminrequired) {
  t.mock.timers.enable({ apis: ['setTimeout', 'Date'], now: 1000 });
  const state = mod.createDocumentsState({
    csrfToken: 'upload-csrf',
    onexpired,
    onadminrequired,
  });
  t.after(() => state.dispose());
  state.openUpload({ type: 'company', project: null });
  state.selectFiles([new File(['guide'], 'guide.txt', { type: 'text/plain' })]);
  state.setTitle('  Guide  ');
  return state;
}

const receipt = (options, document = row()) =>
  json({ request_id: options.body.get('request_id'), document }, 202);

for (const terminal of ['ready', 'failed']) {
  test(`a followed document announces ${terminal} once with its title`, async (t) => {
    const state = owner(t);
    let polls = 0;
    t.mock.method(globalThis, 'fetch', async (_url, options) => {
      if (options.method === 'POST') return receipt(options);
      polls++;
      return json({ document_id: 'one', status: terminal, error_code: null });
    });
    await state.submitUpload();
    assert.equal(state.statusAnnouncement, null);
    t.mock.timers.tick(2000);
    await flush();
    assert.deepEqual(state.statusAnnouncement, { title: 'Guide one', status: terminal });
    const announcement = state.statusAnnouncement;
    t.mock.timers.tick(10_000);
    await flush();
    assert.equal(polls, 1);
    assert.equal(state.statusAnnouncement, announcement);
    state.dispose();
    assert.equal(state.statusAnnouncement, null);
  });
}

test('a second followed completion replaces the first announcement', async (t) => {
  const state = owner(t);
  let number = 0;
  t.mock.method(globalThis, 'fetch', async (url, options) => {
    if (options.method === 'POST') return receipt(options, row(String(++number)));
    const id = url.split('/')[2];
    return json({ document_id: id, status: id === '1' ? 'ready' : 'failed', error_code: null });
  });
  await state.submitUpload();
  t.mock.timers.tick(2000);
  await flush();
  assert.deepEqual(state.statusAnnouncement, { title: 'Guide 1', status: 'ready' });
  state.openUpload({ type: 'company', project: null });
  state.selectFiles([new File(['two'], 'two.txt', { type: 'text/plain' })]);
  await state.submitUpload();
  t.mock.timers.tick(2000);
  await flush();
  assert.deepEqual(state.statusAnnouncement, { title: 'Guide 2', status: 'failed' });
});

test('terminal list rows and untracked terminal receipts do not announce', async (t) => {
  const state = owner(t);
  t.mock.method(globalThis, 'fetch', async (_url, options) =>
    options.method === 'POST'
      ? receipt(options, row('receipt', 'ready'))
      : json({ items: [row('ready', 'ready'), row('failed', 'failed')], next_cursor: null }),
  );
  await state.reload();
  assert.equal(state.statusAnnouncement, null);
  await state.submitUpload();
  assert.equal(state.statusAnnouncement, null);
});

for (const action of ['stale', 'dispose']) {
  test(`${action} poll completion cannot create an announcement`, async (t) => {
    const state = owner(t);
    let release;
    t.mock.method(globalThis, 'fetch', (url, options) => {
      if (options.method === 'POST') return Promise.resolve(receipt(options));
      if (url.includes('/status'))
        return new Promise((resolve) => {
          release = resolve;
        });
      return Promise.resolve(json({ items: [row('one', 'ready')], next_cursor: null }));
    });
    await state.submitUpload();
    t.mock.timers.tick(2000);
    await flush();
    if (action === 'dispose') state.dispose();
    else await state.reload();
    release(
      json({
        document_id: 'one',
        status: action === 'stale' ? 'running' : 'ready',
        error_code: null,
      }),
    );
    await flush();
    assert.equal(state.statusAnnouncement, null);
  });
}

test('admin_required locks and discards once until access is restored with a new request ID', async (t) => {
  let required = 0;
  const state = owner(
    t,
    () => {},
    () => required++,
  );
  const ids = [];
  const fetch = t.mock.method(globalThis, 'fetch', async (_url, options) => {
    ids.push(options.body.get('request_id'));
    return json({ detail: { code: 'admin_required' } }, 403);
  });
  await state.submitUpload();
  assert.equal(required, 1);
  assert.equal(state.uploadLocked, true);
  assert.equal(state.uploadOpen, false);
  assert.equal(state.draftFile, null);
  assert.equal(state.draftTitle, '');
  assert.equal(state.formError, null);
  state.openUpload({ type: 'company', project: null });
  await state.submitUpload();
  assert.equal(state.uploadOpen, false);
  assert.equal(fetch.mock.callCount(), 1);
  state.restoreUpload();
  assert.equal(state.uploadLocked, false);
  state.openUpload({ type: 'company', project: null });
  state.selectFiles([new File(['new'], 'new.txt', { type: 'text/plain' })]);
  fetch.mock.mockImplementation(async (_url, options) => {
    ids.push(options.body.get('request_id'));
    return receipt(options, row('new', 'ready'));
  });
  await state.submitUpload();
  assert.notEqual(ids[0], ids[1]);
  assert.equal(state.items[0].document_id, 'new');
  assert.equal(required, 1);
});

for (const code of ['csrf_invalid', 'origin_not_allowed', 'other_code', undefined]) {
  test(`403 ${code} retains the draft and request ID without revoking access`, async (t) => {
    let required = 0;
    const state = owner(
      t,
      () => {},
      () => required++,
    );
    const file = state.draftFile;
    const ids = [];
    const fetch = t.mock.method(globalThis, 'fetch', async (_url, options) => {
      ids.push(options.body.get('request_id'));
      return json({ detail: { code } }, 403);
    });
    await state.submitUpload();
    assert.equal(
      state.formError,
      ['csrf_invalid', 'origin_not_allowed'].includes(code) ? 'session_check' : 'upload_failed',
    );
    assert.equal(state.uploadLocked, false);
    assert.equal(required, 0);
    assert.equal(state.draftFile, file);
    assert.equal(state.draftTitle, '  Guide  ');
    t.mock.timers.tick(600_000);
    await flush();
    assert.equal(fetch.mock.callCount(), 1);
    await state.submitUpload();
    assert.equal(ids[0], ids[1]);
  });
}

for (const outcome of ['network', 403, 422, 500, 202]) {
  test(`discard during sending does not abort and handles late ${outcome} without reopening`, async (t) => {
    const state = owner(t);
    let release;
    let signal;
    t.mock.method(globalThis, 'fetch', (_url, options) => {
      signal = options.signal;
      return new Promise((resolve, reject) => {
        release = () =>
          outcome === 'network'
            ? reject(new TypeError('offline'))
            : resolve(
                outcome === 202
                  ? receipt(options, row('late', 'ready'))
                  : json({ detail: { code: 'admin_required' } }, outcome),
              );
      });
    });
    const pending = state.submitUpload();
    state.discardUpload();
    assert.equal(signal.aborted, false);
    assert.equal(state.draftFile, null);
    assert.equal(state.draftTitle, '');
    release();
    await pending;
    assert.equal(state.uploadOpen, false);
    assert.equal(state.uploadPhase, 'idle');
    assert.equal(state.formError, null);
    assert.equal(state.uploadLocked, false);
    if (outcome === 202) {
      assert.equal(state.items[0].document_id, 'late');
      assert.deepEqual(state.receiptNotice, {
        title: 'Guide late',
        hiddenByFilter: false,
        library: { type: 'company', project: null },
      });
    } else assert.deepEqual([...state.items], []);
  });
}

test('optional permission callback is safe and dispose resets the lock permanently', async (t) => {
  const state = owner(t);
  t.mock.method(globalThis, 'fetch', async () => json({ detail: { code: 'admin_required' } }, 403));
  await state.submitUpload();
  assert.equal(state.uploadLocked, true);
  state.dispose();
  assert.equal(state.uploadLocked, false);
  state.restoreUpload();
  state.openUpload({ type: 'company', project: null });
  assert.equal(state.uploadOpen, false);
});

test('upload sends one multipart POST with CSRF and locks duplicate submission', async (t) => {
  const state = owner(t);
  let release;
  const fetch = t.mock.method(
    globalThis,
    'fetch',
    (_url, options) =>
      new Promise((resolve) => {
        release = () => resolve(receipt(options));
      }),
  );
  const pending = state.submitUpload();
  assert.equal(state.uploadPhase, 'sending');
  await state.submitUpload();
  assert.equal(fetch.mock.callCount(), 1);
  const [url, options] = fetch.mock.calls[0].arguments;
  assert.equal(url, '/admin/documents/company');
  assert.equal(options.method, 'POST');
  assert.equal(new Headers(options.headers).get('X-CSRF-Token'), 'upload-csrf');
  assert.deepEqual([...options.body.keys()], ['file', 'title', 'request_id']);
  assert.equal(options.body.get('title'), 'Guide');
  assert.equal(await options.body.get('file').text(), 'guide');
  assert.ok(options.body.get('request_id'));
  state.closeUpload();
  assert.equal(state.uploadOpen, true);
  release();
  await pending;
});

test('unknown outcome reuses its request ID until the draft changes or a receipt arrives', async (t) => {
  const state = owner(t);
  const ids = [];
  let accept = false;
  t.mock.method(globalThis, 'fetch', async (_url, options) => {
    ids.push(options.body.get('request_id'));
    if (accept) return receipt(options, row('one', 'ready'));
    throw new TypeError('offline');
  });
  await state.submitUpload();
  await state.submitUpload();
  assert.equal(ids[0], ids[1]);
  state.setTitle('Changed title');
  await state.submitUpload();
  assert.notEqual(ids[2], ids[1]);
  state.selectFiles([new File(['new'], 'new.txt', { type: 'text/plain' })]);
  await state.submitUpload();
  assert.notEqual(ids[3], ids[2]);
  state.removeFile();
  state.selectFiles([new File(['guide'], 'guide.txt', { type: 'text/plain' })]);
  await state.submitUpload();
  assert.notEqual(ids[4], ids[3]);
  accept = true;
  await state.submitUpload();
  assert.equal(ids[5], ids[4]);
  state.openUpload({ type: 'company', project: null });
  state.selectFiles([new File(['guide'], 'guide.txt', { type: 'text/plain' })]);
  await state.submitUpload();
  assert.notEqual(ids[6], ids[5]);
});

for (const [code, field, expected] of [
  ['title_required', 'titleError', 'title_required'],
  ['title_too_long', 'titleError', 'title_too_long'],
  ['file_required', 'fileError', 'file_required'],
  ['file_empty', 'fileError', 'file_empty'],
  ['file_too_large', 'fileError', 'file_too_large'],
  ['file_type_unsupported', 'fileError', 'file_type_unsupported'],
  ['validation_error', 'formError', 'validation_error'],
  ['private_unknown_code', 'formError', 'validation_error'],
]) {
  test(`HTTP 422 ${code} maps to ${field} and retains the draft`, async (t) => {
    const state = owner(t);
    const file = state.draftFile;
    t.mock.method(globalThis, 'fetch', async () => json({ detail: { code } }, 422));
    await state.submitUpload();
    assert.equal(state[field], expected);
    assert.equal(state.draftFile, file);
    assert.equal(state.draftTitle, '  Guide  ');
    assert.equal(state.uploadOpen, true);
    assert.equal(state.uploadPhase, 'idle');
  });
}

for (const status of [400, 403, 404, 405, 409, 429, 501]) {
  test(`HTTP ${status} reports a definite failure without discarding the draft`, async (t) => {
    const state = owner(t);
    const file = state.draftFile;
    const fetch = t.mock.method(globalThis, 'fetch', async () => json({}, status));
    await state.submitUpload();
    assert.equal(
      state.formError,
      [404, 405, 501].includes(status) ? 'service_unavailable' : 'upload_failed',
    );
    assert.equal(state.uploadPhase, 'idle');
    assert.equal(state.draftFile, file);
    assert.equal(state.draftTitle, '  Guide  ');
    assert.equal(fetch.mock.callCount(), 1);
  });
}

for (const status of ['network', 408, 500, 503]) {
  test(`${status} leaves an unknown outcome without retrying and permits closing`, async (t) => {
    const state = owner(t);
    const file = state.draftFile;
    const fetch = t.mock.method(globalThis, 'fetch', async () => {
      if (status === 'network') throw new TypeError('offline');
      return json({}, status);
    });
    await state.submitUpload();
    assert.equal(state.uploadPhase, 'unknown');
    t.mock.timers.tick(600_000);
    await flush();
    assert.equal(fetch.mock.callCount(), 1);
    assert.equal(state.draftFile, file);
    assert.equal(state.draftTitle, '  Guide  ');
    state.closeUpload();
    assert.equal(state.uploadOpen, false);
  });
}

test('five-minute upload timeout aborts once and keeps the unknown draft', async (t) => {
  const state = owner(t);
  let signal;
  const fetch = t.mock.method(globalThis, 'fetch', (_url, options) => {
    signal = options.signal;
    return new Promise((_resolve, reject) => {
      signal.addEventListener('abort', () => reject(new DOMException('Aborted', 'AbortError')), {
        once: true,
      });
    });
  });
  const pending = state.submitUpload();
  t.mock.timers.tick(299_999);
  assert.equal(signal.aborted, false);
  t.mock.timers.tick(1);
  await pending;
  assert.equal(signal.aborted, true);
  assert.equal(state.uploadPhase, 'unknown');
  assert.ok(state.draftFile);
  assert.equal(state.draftTitle, '  Guide  ');
  assert.equal(fetch.mock.callCount(), 1);
});

test('upload 401 expires once and disposes the owner', async (t) => {
  let expired = 0;
  const state = owner(t, () => expired++);
  const fetch = t.mock.method(globalThis, 'fetch', async () => json({}, 401));
  await state.submitUpload();
  await state.submitUpload();
  assert.equal(expired, 1);
  assert.equal(fetch.mock.callCount(), 1);
  assert.equal(state.draftFile, null);
  assert.equal(state.uploadOpen, false);
  assert.deepEqual([...state.items], []);
});

test('receipt prepends one row, clears the draft and survives stale and duplicate reloads', async (t) => {
  const state = owner(t);
  let page = [row('older', 'ready')];
  t.mock.method(globalThis, 'fetch', async (_url, options) =>
    options.method === 'POST' ? receipt(options) : json({ items: page, next_cursor: null }),
  );
  await state.reload();
  await state.submitUpload();
  assert.deepEqual(
    state.items.map((item) => item.document_id),
    ['one', 'older'],
  );
  assert.equal(state.uploadOpen, false);
  assert.equal(state.draftFile, null);
  assert.equal(state.draftTitle, '');
  assert.equal(state.draftTitleEdited, false);
  assert.deepEqual(state.receiptNotice, {
    title: 'Guide one',
    hiddenByFilter: false,
    library: { type: 'company', project: null },
  });
  await state.reload();
  assert.deepEqual(
    state.items.map((item) => item.document_id),
    ['one', 'older'],
  );
  page = [row(), row('older', 'ready')];
  await state.reload();
  assert.equal(state.items.filter((item) => item.document_id === 'one').length, 1);
  state.dismissReceipt();
  assert.equal(state.receiptNotice, null);
});

for (const filter of ['query', 'status']) {
  test(`a non-matching ${filter} hides the receipt row and marks the notice`, async (t) => {
    const state = owner(t);
    t.mock.method(globalThis, 'fetch', async (_url, options) =>
      options.method === 'POST' ? receipt(options) : json({ items: [], next_cursor: null }),
    );
    if (filter === 'query') state.setQuery('unrelated');
    else await state.setStatus('ready');
    await state.submitUpload();
    assert.deepEqual([...state.items], []);
    assert.deepEqual(state.receiptNotice, {
      title: 'Guide one',
      hiddenByFilter: true,
      library: { type: 'company', project: null },
    });
  });
}

test('two accepted documents poll every two seconds and stop independently at terminal status', async (t) => {
  const state = owner(t);
  let accepted = 0;
  let round = 0;
  const polls = [];
  t.mock.method(globalThis, 'fetch', async (url, options) => {
    if (options.method === 'POST') return receipt(options, row(String(++accepted)));
    const id = url.split('/')[2];
    polls.push(id);
    assert.equal(options.method ?? 'GET', 'GET');
    return json({
      document_id: id,
      status:
        round === 0 || (id === '2' && round === 1) ? 'running' : id === '1' ? 'ready' : 'failed',
      error_code: null,
    });
  });
  await state.submitUpload();
  state.openUpload({ type: 'company', project: null });
  state.selectFiles([new File(['second'], 'second.txt', { type: 'text/plain' })]);
  await state.submitUpload();
  t.mock.timers.tick(1999);
  await flush();
  assert.deepEqual(polls, []);
  t.mock.timers.tick(1);
  await flush();
  assert.deepEqual(polls.sort(), ['1', '2']);
  assert.ok(state.items.every((item) => item.status === 'running'));
  round++;
  t.mock.timers.tick(2000);
  await flush();
  assert.equal(state.items.find((item) => item.document_id === '1').status, 'ready');
  assert.equal(state.items.find((item) => item.document_id === '2').status, 'running');
  round++;
  t.mock.timers.tick(2000);
  await flush();
  assert.deepEqual(polls, ['1', '2', '1', '2', '2']);
  assert.equal(state.items.find((item) => item.document_id === '2').status, 'failed');
  t.mock.timers.tick(10_000);
  await flush();
  assert.equal(polls.length, 5);
});

test('a late running poll and stale list page cannot regress a ready row', async (t) => {
  const state = owner(t);
  let pageStatus = 'pending';
  let release;
  t.mock.method(globalThis, 'fetch', (url, options) => {
    if (options.method === 'POST') return Promise.resolve(receipt(options));
    if (url.includes('/status'))
      return new Promise((resolve) => {
        release = resolve;
      });
    return Promise.resolve(json({ items: [row('one', pageStatus)], next_cursor: null }));
  });
  await state.submitUpload();
  t.mock.timers.tick(2000);
  await flush();
  pageStatus = 'ready';
  await state.reload();
  release(json({ document_id: 'one', status: 'running', error_code: null }));
  await flush();
  assert.equal(state.items[0].status, 'ready');
  pageStatus = 'pending';
  await state.reload();
  assert.equal(state.items[0].status, 'ready');
});

test('processing times out after five minutes and manual refresh follows it to completion', async (t) => {
  const state = owner(t);
  let terminal = false;
  let polls = 0;
  t.mock.method(globalThis, 'fetch', async (_url, options) => {
    if (options.method === 'POST') return receipt(options);
    polls++;
    return json({ document_id: 'one', status: terminal ? 'ready' : 'pending', error_code: null });
  });
  await state.submitUpload();
  for (let i = 0; i < 150; i++) {
    t.mock.timers.tick(2000);
    await flush();
  }
  assert.equal(state.processingTimedOut, true);
  const before = polls;
  t.mock.timers.tick(10_000);
  await flush();
  assert.equal(polls, before);
  terminal = true;
  state.refreshStatuses();
  await flush();
  assert.equal(state.items[0].status, 'ready');
  assert.equal(state.processingTimedOut, false);
});

test('poll errors retain status, poll 401 expires once and cancels future rounds', async (t) => {
  let expired = 0;
  const state = owner(t, () => expired++);
  let status = 503;
  const fetch = t.mock.method(globalThis, 'fetch', async (_url, options) =>
    options.method === 'POST' ? receipt(options) : json({}, status),
  );
  await state.submitUpload();
  t.mock.timers.tick(2000);
  await flush();
  assert.equal(state.items[0].status, 'pending');
  status = 401;
  t.mock.timers.tick(2000);
  await flush();
  assert.equal(expired, 1);
  assert.deepEqual([...state.items], []);
  const before = fetch.mock.callCount();
  t.mock.timers.tick(600_000);
  await flush();
  assert.equal(fetch.mock.callCount(), before);
});

for (const operation of ['upload', 'poll']) {
  test(`dispose aborts and ignores a late ${operation} response`, async (t) => {
    const state = owner(t);
    let release;
    let signal;
    let calls = 0;
    t.mock.method(globalThis, 'fetch', (_url, options) => {
      calls++;
      if (operation === 'poll' && options.method === 'POST')
        return Promise.resolve(receipt(options));
      signal = options.signal;
      return new Promise((resolve) => {
        release = () =>
          resolve(
            options.method === 'POST'
              ? receipt(options)
              : json({ document_id: 'one', status: 'ready', error_code: null }),
          );
      });
    });
    const upload = state.submitUpload();
    if (operation === 'poll') {
      await upload;
      t.mock.timers.tick(2000);
      await flush();
    }
    state.dispose();
    assert.equal(signal.aborted, true);
    release();
    await upload;
    await flush();
    assert.deepEqual([...state.items], []);
    assert.equal(state.receiptNotice, null);
    const before = calls;
    t.mock.timers.tick(600_000);
    await flush();
    assert.equal(calls, before);
  });
}

test('a company receipt is not added while a project library is listed', async (t) => {
  const state = owner(t);
  t.mock.method(globalThis, 'fetch', async (url, options) => {
    if (options?.method === 'POST') return receipt(options, row('new'));
    return json({
      items: [
        {
          ...row('p1'),
          library: {
            type: 'project',
            project: {
              id: 'project-1',
              code: 'alpha',
              name: 'Alpha',
              archived: false,
            },
          },
        },
      ],
      next_cursor: null,
    });
  });
  await state.setLibrary({ type: 'project', projectId: 'project-1' });
  await state.submitUpload();
  await flush();
  assert.deepEqual(
    state.items.map((item) => item.document_id),
    ['p1'],
  );
  assert.deepEqual(state.receiptNotice, {
    title: 'Guide new',
    hiddenByFilter: true,
    library: { type: 'company', project: null },
  });

  // Back on the company library, the receipt shows with its company library.
  await state.setLibrary({ type: 'company' });
  const added = state.items.find((item) => item.document_id === 'new');
  assert.deepEqual(added?.library, { type: 'company', project: null });
});
