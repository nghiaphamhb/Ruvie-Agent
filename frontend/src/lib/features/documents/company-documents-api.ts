export type CompanyDocumentStatus = 'pending' | 'running' | 'ready' | 'failed';

export type CompanyDocumentUploader = {
  id: string;
  display_name: string;
};

export type CompanyDocument = {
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

export type CompanyDocumentProcessingStatus = {
  document_id: string;
  status: CompanyDocumentStatus;
  error_code: string | null;
};

export type CompanyDocumentsQuery = {
  query?: string;
  status?: CompanyDocumentStatus;
  cursor?: string;
};

export type CompanyDocumentsPage = {
  items: CompanyDocument[];
  next_cursor: string | null;
};

export type UploadCompanyDocumentInput = {
  file: File;
  title: string;
  request_id: string;
};

export type UploadCompanyDocumentReceipt = {
  request_id: string;
  document: CompanyDocument;
};

export function buildCompanyDocumentFormData(input: UploadCompanyDocumentInput): FormData {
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

// Accept only non-null objects that are not arrays.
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

export function isCompanyDocument(value: unknown): value is CompanyDocument {
  if (!isRecord(value)) return false;

  return (
    isNonEmptyString(value.document_id) &&
    isNonEmptyString(value.title) &&
    isNonEmptyString(value.original_filename) &&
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

export function isCompanyDocumentProcessingStatus(
  value: unknown,
): value is CompanyDocumentProcessingStatus {
  return (
    isRecord(value) &&
    isNonEmptyString(value.document_id) &&
    isCompanyDocumentStatus(value.status) &&
    (value.error_code === null || typeof value.error_code === 'string')
  );
}

export function isCompanyDocumentsPage(value: unknown): value is CompanyDocumentsPage {
  if (!isRecord(value)) return false;

  return (
    Array.isArray(value.items) &&
    value.items.every(isCompanyDocument) &&
    (value.next_cursor === null || isNonEmptyString(value.next_cursor))
  );
}

export function isUploadCompanyDocumentReceipt(
  value: unknown,
): value is UploadCompanyDocumentReceipt {
  return isRecord(value) && isNonEmptyString(value.request_id) && isCompanyDocument(value.document);
}

export async function uploadCompanyDocument(
  input: UploadCompanyDocumentInput,
  csrfToken: string,
  signal?: AbortSignal,
): Promise<UploadCompanyDocumentReceipt> {
  const body = buildCompanyDocumentFormData(input);

  let response: Response;
  try {
    response = await fetch('/admin/documents/company', {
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

  if (!isUploadCompanyDocumentReceipt(result) || result.request_id !== input.request_id) {
    throw new DocumentsApiError('invalid_response');
  }

  return result;
}

export async function getCompanyDocumentProcessingStatus(
  documentId: string,
  signal?: AbortSignal,
): Promise<CompanyDocumentProcessingStatus> {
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

  if (!isCompanyDocumentProcessingStatus(result) || result.document_id !== documentId) {
    throw new DocumentsApiError('invalid_response');
  }

  return result;
}

export async function listCompanyDocuments(
  query: CompanyDocumentsQuery = {},
  signal?: AbortSignal,
): Promise<CompanyDocumentsPage> {
  const params = new URLSearchParams({ limit: '20' });

  if (query.query?.trim()) params.set('query', query.query.trim());
  if (query.status) params.set('status', query.status);
  if (query.cursor) params.set('cursor', query.cursor);

  let response: Response;
  try {
    response = await fetch(`/documents/company?${params}`, {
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

  if (!isCompanyDocumentsPage(result)) {
    throw new DocumentsApiError('invalid_response');
  }

  return result;
}
