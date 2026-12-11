import assert from 'node:assert/strict';
import test from 'node:test';
import { DocumentsApiError, uploadDocument } from '../src/lib/features/documents/documents-api.ts';

const PROJECT = { type: 'project', projectId: 'project-1' };

function uploadInput() {
  return {
    file: new File(['Project guide'], 'guide.txt', { type: 'text/plain' }),
    title: '  Project guide  ',
    request_id: 'target-upload-1',
  };
}

function receipt() {
  return {
    request_id: 'target-upload-1',
    document: {
      document_id: 'document-1',
      title: 'Project guide',
      original_filename: 'guide.txt',
      mime_type: 'text/plain',
      size_bytes: 13,
      status: 'pending',
      uploaded_at: '2026-12-11T10:00:00Z',
      uploader: { id: 'admin-1', display_name: 'Admin' },
      error_code: null,
    },
  };
}

test('project upload posts multipart data with cookies and CSRF to the project URL', async (t) => {
  const input = uploadInput();
  const expected = receipt();
  const fetchMock = t.mock.method(globalThis, 'fetch', async () =>
    Response.json(expected, { status: 202 }),
  );

  assert.deepEqual(await uploadDocument(PROJECT, input, 'project-csrf'), expected);
  assert.equal(fetchMock.mock.callCount(), 1);
  const [url, options] = fetchMock.mock.calls[0].arguments;
  assert.equal(url, '/admin/documents/projects/project-1');
  assert.equal(options.method, 'POST');
  assert.equal(options.credentials, 'same-origin');
  const headers = new Headers(options.headers);
  assert.equal(headers.get('X-CSRF-Token'), 'project-csrf');
  assert.equal(headers.has('Content-Type'), false);
  assert.ok(options.body instanceof FormData);
  assert.deepEqual([...options.body.keys()], ['file', 'title', 'request_id']);
  assert.equal(options.body.get('title'), 'Project guide');
  assert.equal(options.body.get('request_id'), 'target-upload-1');
  const file = options.body.get('file');
  assert.ok(file instanceof File);
  assert.equal(file.name, 'guide.txt');
  assert.equal(file.type, 'text/plain');
  assert.equal(await file.text(), 'Project guide');
});

test('project upload URL encodes slashes spaces and query characters in the project ID', async (t) => {
  const fetchMock = t.mock.method(globalThis, 'fetch', async () =>
    Response.json(receipt(), { status: 202 }),
  );

  assert.deepEqual(
    await uploadDocument({ type: 'project', projectId: 'a/b c?' }, uploadInput(), 'csrf'),
    receipt(),
  );
  assert.equal(fetchMock.mock.calls[0].arguments[0], '/admin/documents/projects/a%2Fb%20c%3F');
});

test('company upload still posts to the company URL', async (t) => {
  const fetchMock = t.mock.method(globalThis, 'fetch', async () =>
    Response.json(receipt(), { status: 202 }),
  );

  assert.deepEqual(await uploadDocument({ type: 'company' }, uploadInput(), 'csrf'), receipt());
  const [url, options] = fetchMock.mock.calls[0].arguments;
  assert.equal(url, '/admin/documents/company');
  assert.equal(options.method, 'POST');
});

test('project upload preserves project_archived on HTTP 409', async (t) => {
  t.mock.method(globalThis, 'fetch', async () =>
    Response.json({ detail: { code: 'project_archived' } }, { status: 409 }),
  );

  await assert.rejects(uploadDocument(PROJECT, uploadInput(), 'csrf'), (error) => {
    assert.ok(error instanceof DocumentsApiError);
    assert.equal(error.kind, 'http');
    assert.equal(error.status, 409);
    assert.equal(error.code, 'project_archived');
    return true;
  });
});

test('project upload preserves project_not_found on HTTP 404', async (t) => {
  t.mock.method(globalThis, 'fetch', async () =>
    Response.json({ detail: { code: 'project_not_found' } }, { status: 404 }),
  );

  await assert.rejects(uploadDocument(PROJECT, uploadInput(), 'csrf'), {
    name: 'DocumentsApiError',
    kind: 'http',
    status: 404,
    code: 'project_not_found',
  });
});

test('project upload discards unknown HTTP error codes', async (t) => {
  t.mock.method(globalThis, 'fetch', async () =>
    Response.json({ detail: { code: 'internal_secret' } }, { status: 409 }),
  );

  await assert.rejects(uploadDocument(PROJECT, uploadInput(), 'csrf'), {
    name: 'DocumentsApiError',
    kind: 'http',
    status: 409,
    code: undefined,
    message: 'Documents request failed.',
  });
});

test('project upload rejects an HTTP 202 receipt with a mismatched request ID', async (t) => {
  t.mock.method(globalThis, 'fetch', async () =>
    Response.json({ ...receipt(), request_id: 'another-upload' }, { status: 202 }),
  );

  await assert.rejects(uploadDocument(PROJECT, uploadInput(), 'csrf'), {
    name: 'DocumentsApiError',
    kind: 'invalid_response',
  });
});

test('project upload converts network failures to safe network errors', async (t) => {
  t.mock.method(globalThis, 'fetch', async () => {
    throw new TypeError('private network details');
  });

  await assert.rejects(uploadDocument(PROJECT, uploadInput(), 'csrf'), {
    name: 'DocumentsApiError',
    kind: 'network',
    status: undefined,
    code: undefined,
    message: 'Documents request failed.',
  });
});

test('project upload forwards the signal and rethrows the original abort error', async (t) => {
  const controller = new AbortController();
  const aborted = new DOMException('Request aborted', 'AbortError');
  t.mock.method(globalThis, 'fetch', async (_url, options) => {
    assert.equal(options.signal, controller.signal);
    controller.abort();
    throw aborted;
  });

  await assert.rejects(
    uploadDocument(PROJECT, uploadInput(), 'csrf', controller.signal),
    (error) => error === aborted,
  );
});
