export type CompanyDocumentStatus = 'pending' | 'running' | 'ready' | 'failed';

export type CompanyDocumentUploader = {
  id: string;
  display_name: string;
};

export type DocumentSummary = {
  document_id: string;
  title: string;
  original_filename: string;
  mime_type: string;
  size_bytes: number;
  status: CompanyDocumentStatus;
  uploaded_at: string;
  uploader: CompanyDocumentUploader | null;
  error_code: string | null;
};

export type DocumentProcessingStatus = {
  document_id: string;
  status: CompanyDocumentStatus;
  error_code: string | null;
};

/** Project of a project-library document; the server sends it only with a readable document. */
export type LibraryProject = {
  id: string;
  code: string;
  name: string;
  archived: boolean;
};

/** Where a document lives: the company library (project is null) or one project. */
export type LibraryRef =
  { type: 'company'; project: null } | { type: 'project'; project: LibraryProject };

/** One row of GET /documents: the company document fields plus its library. */
export type LibraryDocument = DocumentSummary & { library: LibraryRef };

/**
 * Library to list. It only narrows what the user may read; the server checks access,
 * and the project ID only selects the library.
 */
export type LibrarySelection =
  { type: 'all' } | { type: 'company' } | { type: 'project'; projectId: string };

/** Library an admin uploads into: one concrete library, never "all". */
export type UploadTarget = Exclude<LibrarySelection, { type: 'all' }>;

export type LibraryDocumentsQuery = {
  query?: string;
  status?: CompanyDocumentStatus;
  cursor?: string;
  /** Page size from 1 to 20; defaults to 20. */
  limit?: number;
};

export type LibraryDocumentsPage = {
  items: LibraryDocument[];
  next_cursor: string | null;
};

export type UploadDocumentInput = {
  file: File;
  title: string;
  request_id: string;
};

export type UploadDocumentReceipt = {
  request_id: string;
  document: DocumentSummary;
};

export function buildDocumentFormData(input: UploadDocumentInput): FormData {
  const form = new FormData();
  form.append('file', input.file);
  form.append('title', input.title.trim());
  form.append('request_id', input.request_id);
  return form;
}

export type DocumentsApiErrorKind = 'http' | 'network' | 'invalid_response';

export class DocumentsApiError extends Error {
  readonly kind: DocumentsApiErrorKind;
  readonly status: number | undefined;
  readonly code: string | undefined;

  constructor(kind: DocumentsApiErrorKind, status?: number, code?: string) {
    super('Documents request failed.');
    this.name = 'DocumentsApiError';
    this.kind = kind;
    this.status = status;
    this.code = code;
  }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

const safeHttpErrorCodes = [
  'authentication_required',
  'admin_required',
  'csrf_invalid',
  'origin_not_allowed',
  'title_required',
  'title_too_long',
  'file_required',
  'file_empty',
  'file_too_large',
  'file_type_unsupported',
  'validation_error',
  // The project library is missing, purged, archived for a member or not the user's;
  // for an upload target: missing or purged.
  'project_not_found',
  'project_archived',
  'document_not_found',
];

async function readDocumentsHttpError(
  response: Response,
  signal?: AbortSignal,
): Promise<DocumentsApiError> {
  let value: unknown;
  try {
    value = await response.json();
  } catch (error) {
    if (signal?.aborted) throw error;
    return new DocumentsApiError('http', response.status);
  }

  const detail = isRecord(value) ? value.detail : undefined;
  const code =
    isRecord(detail) && typeof detail.code === 'string' && safeHttpErrorCodes.includes(detail.code)
      ? detail.code
      : undefined;

  return new DocumentsApiError('http', response.status, code);
}

function isNonEmptyString(value: unknown): value is string {
  return typeof value === 'string' && value.trim().length > 0;
}

export function isCompanyDocumentStatus(value: unknown): value is CompanyDocumentStatus {
  return value === 'pending' || value === 'running' || value === 'ready' || value === 'failed';
}

export function isDocumentSummary(value: unknown): value is DocumentSummary {
  if (!isRecord(value)) return false;

  return (
    isNonEmptyString(value.document_id) &&
    isNonEmptyString(value.title) &&
    // Older project documents may have an empty filename; the UI never shows it.
    typeof value.original_filename === 'string' &&
    isNonEmptyString(value.mime_type) &&
    typeof value.size_bytes === 'number' &&
    Number.isSafeInteger(value.size_bytes) &&
    value.size_bytes >= 0 &&
    isCompanyDocumentStatus(value.status) &&
    isNonEmptyString(value.uploaded_at) &&
    Number.isFinite(Date.parse(value.uploaded_at)) &&
    (value.uploader === null ||
      (isRecord(value.uploader) &&
        isNonEmptyString(value.uploader.id) &&
        typeof value.uploader.display_name === 'string')) &&
    (value.error_code === null || typeof value.error_code === 'string')
  );
}

export function isDocumentProcessingStatus(value: unknown): value is DocumentProcessingStatus {
  return (
    isRecord(value) &&
    isNonEmptyString(value.document_id) &&
    isCompanyDocumentStatus(value.status) &&
    (value.error_code === null || typeof value.error_code === 'string')
  );
}

function isLibraryProject(value: unknown): value is LibraryProject {
  return (
    isRecord(value) &&
    isNonEmptyString(value.id) &&
    isNonEmptyString(value.code) &&
    isNonEmptyString(value.name) &&
    typeof value.archived === 'boolean'
  );
}

/** A company document never names a project; a project document always does. */
function isLibraryRef(value: unknown): value is LibraryRef {
  if (!isRecord(value)) return false;
  if (value.type === 'company') return value.project === null;
  return value.type === 'project' && isLibraryProject(value.project);
}

export function isLibraryDocument(value: unknown): value is LibraryDocument {
  return isDocumentSummary(value) && isLibraryRef((value as Record<string, unknown>).library);
}

export function isLibraryDocumentsPage(value: unknown): value is LibraryDocumentsPage {
  if (!isRecord(value)) return false;

  return (
    Array.isArray(value.items) &&
    value.items.every(isLibraryDocument) &&
    (value.next_cursor === null || isNonEmptyString(value.next_cursor))
  );
}

export function isUploadDocumentReceipt(value: unknown): value is UploadDocumentReceipt {
  return isRecord(value) && isNonEmptyString(value.request_id) && isDocumentSummary(value.document);
}

function uploadUrl(target: UploadTarget): string {
  return target.type === 'company'
    ? '/admin/documents/company'
    : `/admin/documents/projects/${encodeURIComponent(target.projectId)}`;
}

/** Upload one file into the company library or one project library (admins only). */
export async function uploadDocument(
  target: UploadTarget,
  input: UploadDocumentInput,
  csrfToken: string,
  signal?: AbortSignal,
): Promise<UploadDocumentReceipt> {
  const body = buildDocumentFormData(input);

  let response: Response;
  try {
    response = await fetch(uploadUrl(target), {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'X-CSRF-Token': csrfToken },
      body,
      signal,
    });
  } catch (error) {
    if (signal?.aborted) throw error;
    throw new DocumentsApiError('network');
  }

  if (!response.ok) {
    throw await readDocumentsHttpError(response, signal);
  }

  if (response.status !== 202) {
    throw new DocumentsApiError('invalid_response');
  }

  let result: unknown;
  try {
    result = await response.json();
  } catch (error) {
    if (signal?.aborted) throw error;
    throw new DocumentsApiError('invalid_response');
  }

  if (!isUploadDocumentReceipt(result) || result.request_id !== input.request_id) {
    throw new DocumentsApiError('invalid_response');
  }

  return result;
}

/**
 * URL of a document's stored file, served only through the authorized content route.
 *
 * The server checks read access on every request, so the URL grants nothing by itself.
 * `page` adds a `#page=N` fragment that browser PDF viewers use to open the cited page;
 * other viewers ignore it.
 */
export function documentContentUrl(
  documentId: string,
  { download = false, page = null }: { download?: boolean; page?: number | null } = {},
): string {
  const url = `/documents/${encodeURIComponent(documentId)}/content`;
  return `${url}${download ? '?download=1' : ''}${page ? `#page=${page}` : ''}`;
}

/**
 * Delete one whole document with its file and chunks (admins only).
 *
 * Resolves on 204. A document that is already gone answers 404 `document_not_found`
 * (DocumentsApiError with that code); a role lost meanwhile answers 403 `admin_required`.
 */
export async function deleteDocument(
  documentId: string,
  csrfToken: string,
  signal?: AbortSignal,
): Promise<void> {
  let response: Response;
  try {
    response = await fetch(`/admin/documents/${encodeURIComponent(documentId)}`, {
      method: 'DELETE',
      credentials: 'same-origin',
      headers: { 'X-CSRF-Token': csrfToken },
      signal,
    });
  } catch (error) {
    if (signal?.aborted) throw error;
    throw new DocumentsApiError('network');
  }

  if (!response.ok) {
    throw await readDocumentsHttpError(response, signal);
  }

  if (response.status !== 204) {
    throw new DocumentsApiError('invalid_response');
  }
}

/**
 * Tell whether a browser can show a document type itself (PDF and text).
 *
 * The content route sends DOCX, XLSX and PPTX as attachments, so those are only downloaded.
 */
export function isBrowserViewable(mimeType: string): boolean {
  return mimeType === 'application/pdf' || mimeType.startsWith('text/');
}

export async function getDocumentProcessingStatus(
  documentId: string,
  signal?: AbortSignal,
): Promise<DocumentProcessingStatus> {
  let response: Response;
  try {
    response = await fetch(`/documents/${encodeURIComponent(documentId)}/status`, {
      credentials: 'same-origin',
      cache: 'no-store',
      signal,
    });
  } catch (error) {
    if (signal?.aborted) throw error;
    throw new DocumentsApiError('network');
  }

  if (!response.ok) {
    throw await readDocumentsHttpError(response, signal);
  }

  let result: unknown;
  try {
    result = await response.json();
  } catch (error) {
    if (signal?.aborted) throw error;
    throw new DocumentsApiError('invalid_response');
  }

  if (!isDocumentProcessingStatus(result) || result.document_id !== documentId) {
    throw new DocumentsApiError('invalid_response');
  }

  return result;
}

/**
 * List one page of readable documents: GET /documents?library=…&limit=1..20 (default 20).
 *
 * `library` is always sent; `project_id` only for a project library. A project the
 * user cannot open answers 404 `project_not_found` (DocumentsApiError with that code).
 */
export async function listLibraryDocuments(
  library: LibrarySelection,
  query: LibraryDocumentsQuery = {},
  signal?: AbortSignal,
): Promise<LibraryDocumentsPage> {
  const params = new URLSearchParams({ library: library.type });
  if (library.type === 'project') params.set('project_id', library.projectId);
  const limit = query.limit ?? 20;
  params.set('limit', String(Number.isInteger(limit) ? Math.min(Math.max(limit, 1), 20) : 20));

  if (query.query?.trim()) params.set('query', query.query.trim());
  if (query.status) params.set('status', query.status);
  if (query.cursor) params.set('cursor', query.cursor);

  let response: Response;
  try {
    response = await fetch(`/documents?${params}`, {
      credentials: 'same-origin',
      cache: 'no-store',
      signal,
    });
  } catch (error) {
    if (signal?.aborted) throw error;
    throw new DocumentsApiError('network');
  }

  if (!response.ok) {
    throw await readDocumentsHttpError(response, signal);
  }

  let result: unknown;
  try {
    result = await response.json();
  } catch (error) {
    if (signal?.aborted) throw error;
    throw new DocumentsApiError('invalid_response');
  }

  if (!isLibraryDocumentsPage(result)) {
    throw new DocumentsApiError('invalid_response');
  }

  return result;
}
