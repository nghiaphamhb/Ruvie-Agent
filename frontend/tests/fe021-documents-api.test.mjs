import assert from 'node:assert/strict';
import test from 'node:test';
import {
  DocumentsApiError,
  getCompanyDocumentProcessingStatus,
  uploadCompanyDocument,
  buildCompanyDocumentFormData,
  listLibraryDocuments,
  isCompanyDocumentStatus,
  isCompanyDocumentProcessingStatus,
  isCompanyDocument,
  isLibraryDocument,
  isLibraryDocumentsPage,
  isUploadCompanyDocumentReceipt,
} from '../src/lib/features/documents/documents-api.ts';

// The Documents view lists the company library until the library tree arrives (FE024-002).
const COMPANY = { type: 'company' };

test('preserves known upload validation codes on HTTP 422', async (t) => {
  const codes = [
    'title_required',
    'title_too_long',
    'file_required',
    'file_empty',
    'file_too_large',
    'file_type_unsupported',
    'validation_error',
  ];

  for (const code of codes) {
    await t.test(code, async (t) => {
      const fetchMock = t.mock.method(globalThis, 'fetch', async () =>
        Response.json({ detail: { code } }, { status: 422 }),
      );

      await assert.rejects(uploadCompanyDocument(uploadInput(), 'csrf-token'), (error) => {
        assert.ok(error instanceof DocumentsApiError);
        assert.equal(error.kind, 'http');
        assert.equal(error.status, 422);
        assert.equal(error.code, code);
        assert.equal(error.message, 'Documents request failed.');
        return true;
      });

      assert.equal(fetchMock.mock.callCount(), 1);
    });
  }
});

test('discards unknown upload validation codes on HTTP 422', async (t) => {
  t.mock.method(globalThis, 'fetch', async () =>
    Response.json({ detail: { code: 'private server details' } }, { status: 422 }),
  );

  await assert.rejects(uploadCompanyDocument(uploadInput(), 'csrf-token'), {
    name: 'DocumentsApiError',
    kind: 'http',
    status: 422,
    code: undefined,
    message: 'Documents request failed.',
  });
});

test('accepts valid document processing statuses', () => {
  for (const status of ['pending', 'running', 'ready', 'failed']) {
    assert.equal(
      isCompanyDocumentProcessingStatus({
        document_id: 'document-1',
        status,
        error_code: status === 'failed' ? 'unsupported_content' : null,
      }),
      true,
    );
  }
});

test('rejects invalid document processing statuses', () => {
  const valid = {
    document_id: 'document-1',
    status: 'pending',
    error_code: null,
  };
  const invalidValues = [
    null,
    [],
    {},
    { ...valid, document_id: '' },
    { ...valid, document_id: '   ' },
    { ...valid, document_id: undefined },
    { ...valid, status: 'unknown' },
    { ...valid, status: undefined },
    { ...valid, error_code: {} },
    { ...valid, error_code: undefined },
  ];

  invalidValues.forEach((value, index) => {
    assert.equal(
      isCompanyDocumentProcessingStatus(value),
      false,
      `Invalid processing status fixture ${index}`,
    );
  });
});

const documentRequests = [
  ['status', (signal) => getCompanyDocumentProcessingStatus('document-1', signal)],
  ['list', (signal) => listLibraryDocuments(COMPANY, {}, signal)],
  ['upload', (signal) => uploadCompanyDocument(uploadInput(), 'csrf-token', signal)],
];

test('requests document status with an encoded ID, cookies and no cache', async (t) => {
  const result = { document_id: 'document/1', status: 'running', error_code: null };
  const fetchMock = t.mock.method(globalThis, 'fetch', async () => Response.json(result));
  assert.deepEqual(await getCompanyDocumentProcessingStatus('document/1'), result);
  const [url, options] = fetchMock.mock.calls[0].arguments;
  assert.equal(url, '/documents/document%2F1/status');
  assert.equal(options.credentials, 'same-origin');
  assert.equal(options.cache, 'no-store');
});

test('rejects invalid or mismatched document status responses', async (t) => {
  const responses = [
    ['malformed JSON', () => new Response('{invalid')],
    ['invalid structure', () => Response.json({})],
    [
      'mismatched document ID',
      () =>
        Response.json({
          document_id: 'another-document',
          status: 'ready',
          error_code: null,
        }),
    ],
  ];
  for (const [name, response] of responses) {
    await t.test(name, async (t) => {
      t.mock.method(globalThis, 'fetch', async () => response());
      await assert.rejects(getCompanyDocumentProcessingStatus('document-1'), {
        name: 'DocumentsApiError',
        kind: 'invalid_response',
      });
    });
  }
});

test('converts status request network failures into safe errors', async (t) => {
  t.mock.method(globalThis, 'fetch', async () => {
    throw new TypeError('private network details');
  });
  await assert.rejects(getCompanyDocumentProcessingStatus('document-1'), {
    name: 'DocumentsApiError',
    kind: 'network',
    message: 'Documents request failed.',
  });
});

test('preserves cancellation during the status request', async (t) => {
  const controller = new AbortController();
  const aborted = new DOMException('Request aborted', 'AbortError');
  t.mock.method(globalThis, 'fetch', async (_url, options) => {
    assert.equal(options.signal, controller.signal);
    controller.abort();
    throw aborted;
  });
  await assert.rejects(
    getCompanyDocumentProcessingStatus('document-1', controller.signal),
    (error) => error === aborted,
  );
});

test('preserves cancellation while reading the status response', async (t) => {
  const controller = new AbortController();
  const aborted = new DOMException('Request aborted', 'AbortError');
  t.mock.method(globalThis, 'fetch', async () => ({
    ok: true,
    async json() {
      controller.abort();
      throw aborted;
    },
  }));
  await assert.rejects(
    getCompanyDocumentProcessingStatus('document-1', controller.signal),
    (error) => error === aborted,
  );
});

test('a reader can list documents but receives admin_required when uploading', async (t) => {
  const page = { items: [listed()], next_cursor: null };
  const fetchMock = t.mock.method(globalThis, 'fetch', async (url) => {
    if (url === '/documents?library=company&limit=20') return Response.json(page);
    assert.equal(url, '/admin/documents/company');
    return Response.json({ detail: { code: 'admin_required' } }, { status: 403 });
  });

  assert.deepEqual(await listLibraryDocuments(COMPANY), page);
  await assert.rejects(uploadCompanyDocument(uploadInput(), 'reader-csrf'), {
    name: 'DocumentsApiError',
    kind: 'http',
    status: 403,
    code: 'admin_required',
  });
  assert.equal(fetchMock.mock.callCount(), 2);
});

for (const [name, request] of documentRequests) {
  test(`${name}: unavailable endpoints fail without retries or fallback`, async (t) => {
    const expectedUrl = {
      list: '/documents?library=company&limit=20',
      upload: '/admin/documents/company',
      status: '/documents/document-1/status',
    }[name];
    for (const status of [404, 405, 501]) {
      await t.test(`HTTP ${status}`, async (t) => {
        const fetchMock = t.mock.method(globalThis, 'fetch', async () =>
          Response.json({ detail: { code: 'unavailable' } }, { status }),
        );
        await assert.rejects(request(), {
          name: 'DocumentsApiError',
          kind: 'http',
          status,
          code: undefined,
        });
        assert.equal(fetchMock.mock.callCount(), 1);
        assert.equal(fetchMock.mock.calls[0].arguments[0], expectedUrl);
      });
    }
  });
  test(`${name}: preserves only known HTTP error codes`, async (t) => {
    const cases = [
      [401, 'authentication_required'],
      [403, 'admin_required'],
      [403, 'csrf_invalid'],
      [403, 'origin_not_allowed'],
    ];

    for (const [status, code] of cases) {
      await t.test(code, async (t) => {
        t.mock.method(globalThis, 'fetch', async () =>
          Response.json({ detail: { code, message: 'private server details' } }, { status }),
        );

        await assert.rejects(request(), (error) => {
          assert.ok(error instanceof DocumentsApiError);
          assert.equal(error.kind, 'http');
          assert.equal(error.status, status);
          assert.equal(error.code, code);
          assert.equal(error.message, 'Documents request failed.');
          return true;
        });
      });
    }
  });

  test(`${name}: discards unknown codes and malformed error bodies`, async (t) => {
    const bodies = [
      null,
      [],
      {},
      { detail: null },
      { detail: [] },
      { detail: 'private server details' },
      { detail: { code: 123 } },
      { detail: { code: 'private server details' } },
    ];

    for (const [index, body] of bodies.entries()) {
      await t.test(`body ${index}`, async (t) => {
        t.mock.method(globalThis, 'fetch', async () => Response.json(body, { status: 403 }));

        await assert.rejects(request(), {
          name: 'DocumentsApiError',
          kind: 'http',
          status: 403,
          code: undefined,
          message: 'Documents request failed.',
        });
      });
    }
  });

  test(`${name}: preserves HTTP status when the error body is not JSON`, async (t) => {
    t.mock.method(
      globalThis,
      'fetch',
      async () => new Response('private server details', { status: 500 }),
    );

    await assert.rejects(request(), {
      name: 'DocumentsApiError',
      kind: 'http',
      status: 500,
      code: undefined,
      message: 'Documents request failed.',
    });
  });

  test(`${name}: preserves cancellation while reading an HTTP error`, async (t) => {
    const controller = new AbortController();
    const aborted = new DOMException('Request aborted', 'AbortError');

    t.mock.method(globalThis, 'fetch', async () => ({
      ok: false,
      status: 403,
      async json() {
        controller.abort();
        throw aborted;
      },
    }));

    await assert.rejects(request(controller.signal), (error) => error === aborted);
  });
}

test('preserves an API error code with a safe message', () => {
  const error = new DocumentsApiError('http', 403, 'admin_required');

  assert.equal(error.code, 'admin_required');
  assert.equal(error.message, 'Documents request failed.');
});

function uploadInput() {
  return {
    file: new File(['VPN guide'], 'vpn-guide.txt', { type: 'text/plain' }),
    title: '  VPN Guide  ',
    request_id: 'upload-1',
  };
}

test('uploads multipart data with cookies and CSRF and returns the receipt', async (t) => {
  const input = uploadInput();
  const receipt = {
    request_id: input.request_id,
    document: document({ status: 'pending' }),
  };
  const fetchMock = t.mock.method(globalThis, 'fetch', async () =>
    Response.json(receipt, { status: 202 }),
  );

  assert.deepEqual(await uploadCompanyDocument(input, 'csrf-token'), receipt);
  assert.equal(fetchMock.mock.callCount(), 1);

  const [url, options] = fetchMock.mock.calls[0].arguments;
  assert.equal(url, '/admin/documents/company');
  assert.equal(options.method, 'POST');
  assert.equal(options.credentials, 'same-origin');

  const headers = new Headers(options.headers);
  assert.equal(headers.get('X-CSRF-Token'), 'csrf-token');
  assert.equal(headers.has('Content-Type'), false);

  assert.ok(options.body instanceof FormData);
  assert.deepEqual([...options.body.keys()], ['file', 'title', 'request_id']);
  assert.equal(options.body.get('title'), 'VPN Guide');
  assert.equal(options.body.get('request_id'), input.request_id);
  assert.equal(await options.body.get('file').text(), 'VPN guide');
});

test('returns safe upload HTTP errors without retrying', async (t) => {
  for (const status of [401, 403, 413, 500]) {
    await t.test(`HTTP ${status}`, async (t) => {
      const fetchMock = t.mock.method(
        globalThis,
        'fetch',
        async () => new Response('private server details', { status }),
      );

      await assert.rejects(uploadCompanyDocument(uploadInput(), 'csrf-token'), (error) => {
        assert.ok(error instanceof DocumentsApiError);
        assert.equal(error.kind, 'http');
        assert.equal(error.status, status);
        assert.equal(error.message, 'Documents request failed.');
        return true;
      });
      assert.equal(fetchMock.mock.callCount(), 1);
    });
  }
});

test('returns a safe network error without retrying the upload', async (t) => {
  const fetchMock = t.mock.method(globalThis, 'fetch', async () => {
    throw new TypeError('private network details');
  });

  await assert.rejects(uploadCompanyDocument(uploadInput(), 'csrf-token'), (error) => {
    assert.ok(error instanceof DocumentsApiError);
    assert.equal(error.kind, 'network');
    assert.equal(error.message, 'Documents request failed.');
    return true;
  });
  assert.equal(fetchMock.mock.callCount(), 1);
});

test('rejects upload success responses other than HTTP 202', async (t) => {
  for (const status of [200, 201, 204]) {
    await t.test(`HTTP ${status}`, async (t) => {
      t.mock.method(globalThis, 'fetch', async () => new Response(null, { status }));

      await assert.rejects(uploadCompanyDocument(uploadInput(), 'csrf-token'), {
        name: 'DocumentsApiError',
        kind: 'invalid_response',
      });
    });
  }
});

test('rejects malformed or mismatched upload receipts', async (t) => {
  const responses = [
    ['malformed JSON', () => new Response('{invalid', { status: 202 })],
    ['invalid structure', () => Response.json({}, { status: 202 })],
    [
      'mismatched request ID',
      () => Response.json({ request_id: 'another-upload', document: document() }, { status: 202 }),
    ],
  ];

  for (const [name, response] of responses) {
    await t.test(name, async (t) => {
      t.mock.method(globalThis, 'fetch', async () => response());

      await assert.rejects(uploadCompanyDocument(uploadInput(), 'csrf-token'), {
        name: 'DocumentsApiError',
        kind: 'invalid_response',
      });
    });
  }
});

test('passes the signal and preserves cancellation during upload', async (t) => {
  const controller = new AbortController();
  const aborted = new DOMException('Request aborted', 'AbortError');

  t.mock.method(globalThis, 'fetch', async (_url, options) => {
    assert.equal(options.signal, controller.signal);
    controller.abort();
    throw aborted;
  });

  await assert.rejects(
    uploadCompanyDocument(uploadInput(), 'csrf-token', controller.signal),
    (error) => error === aborted,
  );
});

test('preserves cancellation while reading the upload receipt', async (t) => {
  const controller = new AbortController();
  const aborted = new DOMException('Request aborted', 'AbortError');

  t.mock.method(globalThis, 'fetch', async () => ({
    ok: true,
    status: 202,
    async json() {
      controller.abort();
      throw aborted;
    },
  }));

  await assert.rejects(
    uploadCompanyDocument(uploadInput(), 'csrf-token', controller.signal),
    (error) => error === aborted,
  );
});

test('accepts a valid upload receipt', () => {
  assert.equal(
    isUploadCompanyDocumentReceipt({
      request_id: 'upload-1',
      document: document({ status: 'pending' }),
    }),
    true,
  );
});

test('rejects invalid upload receipts', () => {
  const invalidValues = [
    null,
    [],
    {},
    { document: document() },
    { request_id: 'upload-1' },
    { request_id: '', document: document() },
    { request_id: '   ', document: document() },
    { request_id: 1, document: document() },
    { request_id: 'upload-1', document: null },
    { request_id: 'upload-1', document: document({ status: 'unknown' }) },
  ];

  invalidValues.forEach((value, index) => {
    assert.equal(isUploadCompanyDocumentReceipt(value), false, `Invalid receipt fixture ${index}`);
  });
});

test('builds multipart data with only the agreed upload fields', async () => {
  const file = new File(['VPN guide'], 'vpn-guide.txt', {
    type: 'text/plain',
  });
  const form = buildCompanyDocumentFormData({
    file,
    title: '  VPN Guide  ',
    request_id: 'upload-1',
  });

  assert.deepEqual([...form.keys()], ['file', 'title', 'request_id']);
  assert.equal(form.get('title'), 'VPN Guide');
  assert.equal(form.get('request_id'), 'upload-1');

  const uploadedFile = form.get('file');
  assert.ok(uploadedFile instanceof File);
  assert.equal(uploadedFile.name, file.name);
  assert.equal(uploadedFile.type, file.type);
  assert.equal(await uploadedFile.text(), 'VPN guide');
});

test('requests the first page with cookies and no cache', async (t) => {
  const page = { items: [listed()], next_cursor: null };
  const fetchMock = t.mock.method(globalThis, 'fetch', async () => Response.json(page));

  assert.deepEqual(await listLibraryDocuments(COMPANY), page);

  const [url, options] = fetchMock.mock.calls[0].arguments;
  assert.equal(url, '/documents?library=company&limit=20');
  assert.equal(options.credentials, 'same-origin');
  assert.equal(options.cache, 'no-store');
});

test('encodes search, status and pagination parameters', async (t) => {
  const fetchMock = t.mock.method(globalThis, 'fetch', async () =>
    Response.json({ items: [], next_cursor: null }),
  );

  await listLibraryDocuments(COMPANY, {
    query: '  VPN & Revit  ',
    status: 'ready',
    cursor: 'next+page/token',
  });

  const [url] = fetchMock.mock.calls[0].arguments;
  const params = new URL(url, 'http://localhost').searchParams;
  assert.deepEqual(
    [...params.entries()],
    [
      ['library', 'company'],
      ['limit', '20'],
      ['query', 'VPN & Revit'],
      ['status', 'ready'],
      ['cursor', 'next+page/token'],
    ],
  );
});

test('omits blank search and empty optional parameters', async (t) => {
  const fetchMock = t.mock.method(globalThis, 'fetch', async () =>
    Response.json({ items: [], next_cursor: null }),
  );

  await listLibraryDocuments(COMPANY, { query: '   ', cursor: '' });
  assert.equal(fetchMock.mock.calls[0].arguments[0], '/documents?library=company&limit=20');
});

test('returns safe HTTP errors without exposing response bodies', async (t) => {
  for (const status of [401, 403, 500]) {
    await t.test(`HTTP ${status}`, async (t) => {
      t.mock.method(
        globalThis,
        'fetch',
        async () => new Response('private server details', { status }),
      );

      await assert.rejects(listLibraryDocuments(COMPANY), (error) => {
        assert.ok(error instanceof DocumentsApiError);
        assert.equal(error.kind, 'http');
        assert.equal(error.status, status);
        assert.equal(error.message, 'Documents request failed.');
        return true;
      });
    });
  }
});

test('converts fetch failures into safe network errors', async (t) => {
  t.mock.method(globalThis, 'fetch', async () => {
    throw new TypeError('private network details');
  });

  await assert.rejects(listLibraryDocuments(COMPANY), (error) => {
    assert.ok(error instanceof DocumentsApiError);
    assert.equal(error.kind, 'network');
    assert.equal(error.status, undefined);
    assert.equal(error.message, 'Documents request failed.');
    return true;
  });
});

test('rejects malformed JSON', async (t) => {
  t.mock.method(globalThis, 'fetch', async () => new Response('{invalid'));
  await assert.rejects(listLibraryDocuments(COMPANY), {
    name: 'DocumentsApiError',
    kind: 'invalid_response',
  });
});

test('rejects a page containing an invalid document', async (t) => {
  t.mock.method(globalThis, 'fetch', async () =>
    Response.json({
      items: [listed({ status: 'unknown' })],
      next_cursor: null,
    }),
  );
  await assert.rejects(listLibraryDocuments(COMPANY), {
    name: 'DocumentsApiError',
    kind: 'invalid_response',
  });
});

test('passes the signal and preserves cancellation during fetch', async (t) => {
  const controller = new AbortController();
  const aborted = new DOMException('Request aborted', 'AbortError');
  t.mock.method(globalThis, 'fetch', async (_url, options) => {
    assert.equal(options.signal, controller.signal);
    controller.abort();
    throw aborted;
  });
  await assert.rejects(
    listLibraryDocuments(COMPANY, {}, controller.signal),
    (error) => error === aborted,
  );
});

test('preserves cancellation while reading the response body', async (t) => {
  const controller = new AbortController();
  const aborted = new DOMException('Request aborted', 'AbortError');
  t.mock.method(globalThis, 'fetch', async () => ({
    ok: true,
    async json() {
      controller.abort();
      throw aborted;
    },
  }));
  await assert.rejects(
    listLibraryDocuments(COMPANY, {}, controller.signal),
    (error) => error === aborted,
  );
});

test('preserves the error kind and HTTP status with a safe message', () => {
  const error = new DocumentsApiError('http', 403);

  assert.ok(error instanceof Error);
  assert.equal(error.name, 'DocumentsApiError');
  assert.equal(error.kind, 'http');
  assert.equal(error.status, 403);
  assert.equal(error.message, 'Documents request failed.');
});

test('allows errors without an HTTP response', () => {
  for (const kind of ['network', 'invalid_response']) {
    const error = new DocumentsApiError(kind);

    assert.equal(error.kind, kind);
    assert.equal(error.status, undefined);
  }
});

function document(overrides = {}) {
  return {
    document_id: 'document-1',
    title: 'Hướng dẫn cấu hình VPN',
    original_filename: 'vpn-guide.pdf',
    mime_type: 'application/pdf',
    size_bytes: 1024,
    status: 'ready',
    uploaded_at: '2026-12-06T09:00:00Z',
    uploader: { id: 'admin-1', display_name: 'Admin' },
    error_code: null,
    ...overrides,
  };
}

/** A row of GET /documents: a company document with its library (FE024-001). */
function listed(overrides = {}) {
  return document({ library: { type: 'company', project: null }, ...overrides });
}

const projectRef = { id: 'project-1', code: 'alpha', name: 'Alpha', archived: false };

test('accepts library rows for the company library and for a project', () => {
  assert.equal(isLibraryDocument(listed()), true);
  assert.equal(
    isLibraryDocument(listed({ library: { type: 'project', project: projectRef } })),
    true,
  );
  assert.equal(
    isLibraryDocument(
      listed({ library: { type: 'project', project: { ...projectRef, archived: true } } }),
    ),
    true,
  );
});

test('rejects a row whose library is missing or contradicts itself', () => {
  const invalid = [
    document(),
    listed({ library: null }),
    listed({ library: { type: 'company' } }),
    listed({ library: { type: 'company', project: projectRef } }),
    listed({ library: { type: 'project', project: null } }),
    listed({ library: { type: 'project', project: { ...projectRef, code: '' } } }),
    listed({ library: { type: 'project', project: { ...projectRef, archived: 'no' } } }),
    listed({ library: { type: 'shared', project: null } }),
  ];
  invalid.forEach((value, index) => {
    assert.equal(isLibraryDocument(value), false, `Invalid library fixture ${index}`);
  });
});

test('lists a project library with its project ID and all without one', async (t) => {
  const fetchMock = t.mock.method(globalThis, 'fetch', async () =>
    Response.json({ items: [], next_cursor: null }),
  );
  await listLibraryDocuments({ type: 'project', projectId: 'project/1' }, { status: 'ready' });
  await listLibraryDocuments({ type: 'all' });
  const [projectUrl, allUrl] = fetchMock.mock.calls.map((call) => call.arguments[0]);
  assert.equal(
    projectUrl,
    '/documents?library=project&project_id=project%2F1&limit=20&status=ready',
  );
  assert.equal(allUrl, '/documents?library=all&limit=20');
});

test('keeps project_not_found as a safe error code', async (t) => {
  t.mock.method(globalThis, 'fetch', async () =>
    Response.json({ detail: { code: 'project_not_found' } }, { status: 404 }),
  );
  await assert.rejects(listLibraryDocuments({ type: 'project', projectId: 'p' }), {
    name: 'DocumentsApiError',
    kind: 'http',
    status: 404,
    code: 'project_not_found',
  });
});

test('accepts only the four document statuses', () => {
  for (const status of ['pending', 'running', 'ready', 'failed']) {
    assert.equal(isCompanyDocumentStatus(status), true, status);
  }
  for (const status of ['success', '', null, undefined, 1, {}]) {
    assert.equal(isCompanyDocumentStatus(status), false);
  }
});

test('accepts a valid document without the removed fields', () => {
  const value = document();
  assert.equal(isCompanyDocument(value), true);
  assert.equal('revision_id' in value, false);
  assert.equal('software' in value, false);
  assert.equal('software_version' in value, false);
});

test('accepts missing uploader information and a string error code', () => {
  assert.equal(isCompanyDocument(document({ uploader: null })), true);
  assert.equal(
    isCompanyDocument(document({ status: 'failed', error_code: 'unsupported_content' })),
    true,
  );
});

test('accepts an older document with an empty original filename', () => {
  assert.equal(isCompanyDocument(document({ original_filename: '' })), true);
  assert.equal(
    isLibraryDocumentsPage({ items: [listed({ original_filename: '' })], next_cursor: null }),
    true,
  );
  assert.equal(isCompanyDocument(document({ original_filename: 42 })), false);
});

test('rejects invalid document fields', () => {
  const invalidValues = [
    null,
    [],
    {},
    document({ document_id: '' }),
    document({ title: '   ' }),
    document({ original_filename: null }),
    document({ mime_type: '' }),
    document({ size_bytes: -1 }),
    document({ size_bytes: 1.5 }),
    document({ size_bytes: NaN }),
    document({ size_bytes: Infinity }),
    document({ size_bytes: Number.MAX_SAFE_INTEGER + 1 }),
    document({ status: 'success' }),
    document({ uploaded_at: 'not-a-date' }),
    document({ uploaded_at: null }),
    document({ uploader: [] }),
    document({ uploader: { id: '', display_name: 'Admin' } }),
    document({ uploader: { id: 'admin-1' } }),
    document({ error_code: {} }),
  ];
  invalidValues.forEach((value, index) => {
    assert.equal(isCompanyDocument(value), false, `Invalid fixture ${index}`);
  });
});

test('rejects a document when a required field is absent', () => {
  for (const field of Object.keys(document())) {
    const value = document();
    delete value[field];
    assert.equal(isCompanyDocument(value), false, field);
  }
});

test('accepts empty pages and pages with a next cursor', () => {
  assert.equal(isLibraryDocumentsPage({ items: [], next_cursor: null }), true);
  assert.equal(isLibraryDocumentsPage({ items: [listed()], next_cursor: 'next-page-token' }), true);
});

test('rejects the whole page when its structure or a document is invalid', () => {
  const invalidValues = [
    null,
    [],
    {},
    { items: null, next_cursor: null },
    { items: [], next_cursor: '' },
    { items: [], next_cursor: '   ' },
    { items: [], next_cursor: 1 },
    { items: [] },
    { next_cursor: null },
    { items: [listed(), listed({ status: 'unknown' })], next_cursor: null },
  ];
  invalidValues.forEach((value, index) => {
    assert.equal(isLibraryDocumentsPage(value), false, `Invalid page fixture ${index}`);
  });
});

test('allows additional fields without requiring them', () => {
  assert.equal(
    isLibraryDocumentsPage({
      items: [listed({ extra_field: 'ignored' })],
      next_cursor: null,
      total: 1,
    }),
    true,
  );
});
