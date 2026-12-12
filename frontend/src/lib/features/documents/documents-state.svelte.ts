import {
  DocumentsApiError,
  deleteDocument as deleteDocumentRequest,
  getDocumentProcessingStatus,
  listLibraryDocuments,
  uploadDocument,
  type DocumentSummary,
  type CompanyDocumentStatus,
  type LibraryDocument,
  type LibraryRef,
  type LibrarySelection,
} from './documents-api.ts';

/** Largest accepted upload: 100 MiB, counted in bytes. */
export const MAX_DOCUMENT_BYTES = 104_857_600;

/** Largest accepted title, counted in Unicode code points after trimming. */
export const MAX_COMPANY_DOCUMENT_TITLE_LENGTH = 500;

// Error codes match the server's HTTP 422 codes, so one set of translations covers both.
export type UploadFileError = 'file_empty' | 'file_too_large' | 'file_type_unsupported';
export type DocumentTitleError = 'title_required' | 'title_too_long';
// Draft-only codes: 'file_required' matches the server code; 'file_multiple' exists only in the UI.
export type DraftFileError = UploadFileError | 'file_required' | 'file_multiple';

const UPLOAD_TIMEOUT_MS = 5 * 60 * 1000;

// 'unknown': the request ended without a valid answer, so the server may have stored the file.
export type UploadPhase = 'idle' | 'sending' | 'unknown';
// session_check: CSRF or Origin was rejected; the session must be verified, the role is unchanged.
// target_unavailable / target_archived: the chosen project is gone or archived; choose another library.
export type UploadFormError =
  | 'validation_error'
  | 'upload_failed'
  | 'service_unavailable'
  | 'session_check'
  | 'target_unavailable'
  | 'target_archived';
// Shown in the Documents view after a receipt; hiddenByFilter means the new row may be filtered out.
// library is where the document went, so the view can open that library to show it.
export type UploadReceiptNotice = { title: string; hiddenByFilter: boolean; library: LibraryRef };
export type StatusAnnouncement = { title: string; status: 'ready' | 'failed' };
// gone: the document was already deleted by someone else; the list is updated either way.
export type DeleteDocumentResult =
  | { ok: true; gone: boolean }
  | { ok: false; code: 'delete_failed' | 'session_check' | 'admin_required' };

const POLL_INTERVAL_MS = 2000;
/** Each document is followed for at most 5 minutes before the user must refresh it. */
const TRACK_LIMIT_MS = 5 * 60 * 1000;

// Processing only moves forward: pending -> running -> ready/failed.
const STATUS_RANK: Record<CompanyDocumentStatus, number> = {
  pending: 0,
  running: 1,
  ready: 2,
  failed: 2,
};

function isTerminal(status: CompanyDocumentStatus): boolean {
  return status === 'ready' || status === 'failed';
}

type KnownStatus = { status: CompanyDocumentStatus; error_code: string | null };

const DOCX = 'application/vnd.openxmlformats-officedocument.wordprocessingml.document';
const XLSX = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet';
const PPTX = 'application/vnd.openxmlformats-officedocument.presentationml.presentation';

// Browser MIME types each extension may arrive with. Windows often labels CSV as an
// Excel type, and Markdown has no single registered type in every browser.
const ALLOWED_MIME_TYPES: Record<string, readonly string[]> = {
  pdf: ['application/pdf'],
  txt: ['text/plain'],
  csv: ['text/csv', 'application/vnd.ms-excel', 'text/plain'],
  md: ['text/markdown', 'text/x-markdown', 'text/plain'],
  markdown: ['text/markdown', 'text/x-markdown', 'text/plain'],
  docx: [DOCX],
  xlsx: [XLSX],
  pptx: [PPTX],
};

/** Value of the file input's `accept` attribute: every allowed extension and type. */
export const UPLOAD_ACCEPT = [
  ...Object.keys(ALLOWED_MIME_TYPES).map((extension) => `.${extension}`),
  ...Object.values(ALLOWED_MIME_TYPES)
    .flat()
    .filter((mime, index, all) => all.indexOf(mime) === index),
].join(',');

/**
 * Suggest a document title from a file name.
 *
 * Only the last extension is dropped: "a.b.pdf" becomes "a.b". A name without
 * an extension, or one that starts with its only dot (".txt"), is kept as is.
 */
export function suggestDocumentTitle(filename: string): string {
  const dot = filename.lastIndexOf('.');
  return dot > 0 ? filename.slice(0, dot) : filename;
}

/**
 * Check a selected file before any upload request.
 *
 * The extension decides the type. A non-empty browser MIME type must be one listed
 * for it;
 * an empty MIME type is accepted because browsers may omit it. This check does not
 * prove the content is safe or valid UTF-8: the backend must verify the real bytes.
 *
 * Returns:
 *   The first error code found, or null when the file may be sent.
 */
export function validateUploadFile(file: File): UploadFileError | null {
  const dot = file.name.lastIndexOf('.');
  const extension = dot >= 0 ? file.name.slice(dot + 1).toLowerCase() : '';
  const allowed = Object.hasOwn(ALLOWED_MIME_TYPES, extension)
    ? ALLOWED_MIME_TYPES[extension]
    : null;
  const mime = file.type.split(';')[0].trim().toLowerCase();
  if (allowed === null || (mime !== '' && !allowed.includes(mime))) return 'file_type_unsupported';
  if (file.size === 0) return 'file_empty';
  if (file.size > MAX_DOCUMENT_BYTES) return 'file_too_large';
  return null;
}

/** Check a title after trimming; the length counts code points, so one emoji counts as one. */
export function validateDocumentTitle(title: string): DocumentTitleError | null {
  const trimmed = title.trim();
  if (trimmed === '') return 'title_required';
  if ([...trimmed].length > MAX_COMPANY_DOCUMENT_TITLE_LENGTH) return 'title_too_long';
  return null;
}

/**
 * Own the document list and the admin upload draft for one authenticated workspace.
 *
 * Args:
 *   csrfToken: Token of the current session, sent with every upload.
 *   onexpired: Called once when the server answers 401; the owner is disposed first.
 *   onadminrequired: Called when the server refuses an upload with 403 admin_required.
 *     Upload stays locked until the caller confirms the role and calls restoreUpload.
 *   library: First library to list; all readable documents by default. A view that locks
 *     one library (the project page) creates its own owner with that library.
 *   onprojectsstale: Called when an upload target project answered 404 project_not_found
 *     or 409 project_archived, so the Projects owner can reload its list.
 *   ondocumentschanged: Called with the document's library when an upload is accepted and
 *     when a followed document (a receipt, or a listed pending/running row) finishes as ready
 *     or failed, so summaries such as the project overview can reload. Never called for rows
 *     that are already final when a list page loads them. Also called after a deletion.
 *   ondocumentdeleted: Called with the document's ID and library after this owner deleted
 *     it (or found it already gone), so the caller can drop it from other owners.
 */
export function createDocumentsState({
  csrfToken,
  onexpired,
  onadminrequired = () => {},
  library = { type: 'all' },
  onprojectsstale = () => {},
  ondocumentschanged = () => {},
  ondocumentdeleted = () => {},
}: {
  csrfToken: string;
  onexpired: () => void;
  onadminrequired?: () => void;
  library?: LibrarySelection;
  onprojectsstale?: () => void;
  ondocumentschanged?: (library: LibraryRef) => void;
  ondocumentdeleted?: (documentId: string, library: LibraryRef) => void;
}) {
  const state = $state({
    query: '',
    status: undefined as CompanyDocumentStatus | undefined, // for filter
    library: library as LibrarySelection,
    items: [] as LibraryDocument[],
    nextCursor: null as string | null,
    loading: false,
    loadingMore: false,
    loaded: false,
    // project_unavailable: the project library answered 404 (gone, archived or no longer a member).
    error: null as 'load_failed' | 'project_unavailable' | null,
    // Upload draft lives only in memory; it is never written to storage or the URL.
    uploadOpen: false,
    draftFile: null as File | null,
    draftTarget: null as LibraryRef | null,
    draftTitle: '',
    // True after the user types a title, so a new file does not overwrite their text.
    draftTitleEdited: false,
    fileError: null as DraftFileError | null,
    titleError: null as DocumentTitleError | null,
    uploadPhase: 'idle' as UploadPhase,
    formError: null as UploadFormError | null,
    receiptNotice: null as UploadReceiptNotice | null,
    processingTimedOut: false,
    // True after a 403 admin_required, until the caller confirms the admin role again.
    uploadLocked: false,
    statusAnnouncement: null as StatusAnnouncement | null,
  });
  let disposed = false;
  let controller: AbortController | null = null;
  let searchTimer: ReturnType<typeof setTimeout> | undefined;
  let uploadController: AbortController | null = null;
  // One ID per draft: a manual resend of the same draft reuses it, so a backend
  // with idempotency support can recognise the duplicate. Reset when the draft changes.
  let draftRequestId: string | null = null;
  // Receipts from this workspace, re-added to an unfiltered first page if an older
  // list response arrives without them.
  // eslint-disable-next-line svelte/prefer-svelte-reactivity -- Lookup cache, not rendered state.
  const acceptedDocuments = new Map<string, LibraryDocument>();
  // eslint-disable-next-line svelte/prefer-svelte-reactivity -- Lookup cache, not rendered state.
  const knownStatuses = new Map<string, KnownStatus>();
  // eslint-disable-next-line svelte/prefer-svelte-reactivity -- Lookup cache, not rendered state.
  const tracked = new Map<string, number>();
  // eslint-disable-next-line svelte/prefer-svelte-reactivity -- Lookup cache, not rendered state.
  const timedOutIds = new Set<string>();
  let pollTimer: ReturnType<typeof setTimeout> | undefined;
  // True while one status round runs, so rounds never overlap or duplicate requests.
  let pollRunning = false;
  const pollController = new AbortController();
  let deleteController: AbortController | null = null;
  // Deleted documents, dropped from list pages that were requested before the deletion.
  // eslint-disable-next-line svelte/prefer-svelte-reactivity -- Lookup cache, not rendered state.
  const deletedIds = new Set<string>();

  function withoutDeleted(items: LibraryDocument[]): LibraryDocument[] {
    return items.filter((item) => !deletedIds.has(item.document_id));
  }

  function isFiltered(): boolean {
    return state.query.trim() !== '' || state.status !== undefined;
  }

  /** True when the listed library includes documents of `ref`, so a receipt for it belongs here. */
  function listsLibrary(ref: LibraryRef): boolean {
    const listed = state.library;
    if (listed.type === 'all') return true;
    if (ref.type === 'company') return listed.type === 'company';
    return listed.type === 'project' && listed.projectId === ref.project.id;
  }

  function listError(error: unknown): 'load_failed' | 'project_unavailable' {
    return error instanceof DocumentsApiError &&
      error.status === 404 &&
      error.code === 'project_not_found'
      ? 'project_unavailable'
      : 'load_failed';
  }

  /**
   * Show another library: clear the list and load its first page.
   *
   * The selection only narrows what the server lists; the server checks access.
   */
  async function setLibrary(library: LibrarySelection) {
    if (disposed) return;
    const current = state.library;
    const same =
      current.type === library.type &&
      (library.type !== 'project' ||
        (current.type === 'project' && current.projectId === library.projectId));
    if (same) return;
    state.library = library;
    resetList();
    await reload();
  }

  function withAcceptedDocuments(items: LibraryDocument[]): LibraryDocument[] {
    if (isFiltered()) return items;
    // eslint-disable-next-line svelte/prefer-svelte-reactivity -- Temporary lookup, not reactive state.
    const present = new Set(items.map((document) => document.document_id));
    const missing = [...acceptedDocuments.values()].filter(
      (document) => listsLibrary(document.library) && !present.has(document.document_id),
    );
    return [...missing, ...items];
  }

  function resetList() {
    clearTimeout(searchTimer);
    searchTimer = undefined;
    controller?.abort();
    controller = null;
    state.items = [];
    state.nextCursor = null;
    state.loading = false;
    state.loadingMore = false;
    state.loaded = false;
    state.error = null;
  }

  function setQuery(query: string) {
    if (disposed || query === state.query) return;
    state.query = query;
    resetList();
    state.loading = true;
    searchTimer = setTimeout(() => {
      void reload();
    }, 300);
  }

  /**
   * Record a status for one document unless it would move processing backwards.
   *
   * A terminal status is final. Rows in the list and stored receipts are updated,
   * and a finished document stops being followed.
   */
  function applyStatus(id: string, next: KnownStatus) {
    const known = knownStatuses.get(id);
    if (
      known &&
      (isTerminal(known.status) || STATUS_RANK[next.status] < STATUS_RANK[known.status])
    ) {
      return;
    }
    knownStatuses.set(id, next);
    state.items = state.items.map((item) =>
      item.document_id === id ? { ...item, ...next } : item,
    );
    const accepted = acceptedDocuments.get(id);
    if (accepted) acceptedDocuments.set(id, { ...accepted, ...next });
    if (isTerminal(next.status)) {
      // Announce only a followed document that finishes now, not rows loaded already final.
      const row = accepted ?? state.items.find((item) => item.document_id === id);
      if (tracked.has(id) && row !== undefined) {
        state.statusAnnouncement = { title: row.title, status: next.status as 'ready' | 'failed' };
        ondocumentschanged(row.library);
      }
      tracked.delete(id);
    }
  }

  /** Use the newest known status for a list row, so an older page cannot regress it. */
  function withKnownStatus(item: LibraryDocument): LibraryDocument {
    const known = knownStatuses.get(item.document_id);
    if (
      known &&
      (isTerminal(known.status) || STATUS_RANK[known.status] > STATUS_RANK[item.status])
    ) {
      return { ...item, ...known };
    }
    knownStatuses.set(item.document_id, { status: item.status, error_code: item.error_code });
    return item;
  }

  function trackActive(items: LibraryDocument[]) {
    for (const item of items) {
      if (isTerminal(item.status)) tracked.delete(item.document_id);
      else track(item.document_id);
    }
  }

  function track(id: string) {
    if (!tracked.has(id)) tracked.set(id, Date.now());
    timedOutIds.delete(id);
    state.processingTimedOut = timedOutIds.size > 0;
    schedulePoll();
  }

  function schedulePoll() {
    if (disposed || pollRunning || pollTimer !== undefined || tracked.size === 0) return;
    pollTimer = setTimeout(() => {
      pollTimer = undefined;
      void pollOnce();
    }, POLL_INTERVAL_MS);
  }

  async function pollOnce() {
    if (disposed || pollRunning) return;
    pollRunning = true;
    try {
      const now = Date.now();
      for (const [id, startedAt] of [...tracked]) {
        if (now - startedAt >= TRACK_LIMIT_MS) {
          tracked.delete(id);
          timedOutIds.add(id);
        }
      }
      state.processingTimedOut = timedOutIds.size > 0;
      await Promise.all([...tracked.keys()].map(pollDocument));
    } finally {
      pollRunning = false;
      schedulePoll();
    }
  }

  /** Ask for one document's status; errors other than 401 keep the last known status. */
  async function pollDocument(id: string) {
    try {
      const result = await getDocumentProcessingStatus(id, pollController.signal);
      if (disposed) return;
      applyStatus(id, { status: result.status, error_code: result.error_code });
    } catch (error) {
      if (disposed) return;
      if (error instanceof DocumentsApiError && error.status === 401) {
        dispose();
        onexpired();
      }
      // Any other error does not mean processing failed; the next round asks again.
    }
  }

  function refreshStatuses() {
    if (disposed) return;
    for (const id of [...timedOutIds]) track(id);
    if (!pollRunning) {
      clearTimeout(pollTimer);
      pollTimer = undefined;
      void pollOnce();
    }
  }

  function dismissReceipt() {
    if (disposed) return;
    state.receiptNotice = null;
  }

  async function setStatus(status: CompanyDocumentStatus | undefined) {
    if (disposed || status === state.status) return;
    state.status = status;
    resetList();
    await reload();
  }

  async function reload() {
    if (disposed) return;
    clearTimeout(searchTimer);
    searchTimer = undefined;
    controller?.abort();
    const request = new AbortController();
    controller = request;
    state.loading = true;
    state.error = null;
    state.loadingMore = false;
    try {
      const page = await listLibraryDocuments(
        state.library,
        { query: state.query, status: state.status },
        request.signal,
      );
      // Ignore superseded requests, even if the transport ignores abort.
      if (disposed || controller !== request) return;
      state.items = withAcceptedDocuments(withoutDeleted(page.items)).map(withKnownStatus);
      state.nextCursor = page.next_cursor;
      trackActive(state.items);
      state.loaded = true;
    } catch (error) {
      if (disposed || controller !== request) return;
      if (error instanceof DocumentsApiError && error.status === 401) {
        dispose();
        onexpired();
        return;
      }
      state.error = listError(error);
    } finally {
      if (!disposed && controller === request) {
        controller = null;
        state.loading = false;
      }
    }
  }

  async function loadMore() {
    if (disposed || state.loading || state.loadingMore || !state.loaded || !state.nextCursor) {
      return;
    }
    const request = new AbortController();
    controller = request;
    state.loadingMore = true;
    state.error = null;
    try {
      const page = await listLibraryDocuments(
        state.library,
        { query: state.query, status: state.status, cursor: state.nextCursor },
        request.signal,
      );
      if (disposed || controller !== request) return;
      // eslint-disable-next-line svelte/prefer-svelte-reactivity -- Temporary merge index, not reactive state.
      const documents = new Map(state.items.map((document) => [document.document_id, document]));
      const pageItems = withoutDeleted(page.items).map(withKnownStatus);
      for (const document of pageItems) {
        documents.set(document.document_id, document);
      }
      state.items = [...documents.values()];
      state.nextCursor = page.next_cursor;
      trackActive(pageItems);
    } catch (error) {
      if (disposed || controller !== request) return;
      if (error instanceof DocumentsApiError && error.status === 401) {
        dispose();
        onexpired();
        return;
      }
      state.error = listError(error);
    } finally {
      if (!disposed && controller === request) {
        controller = null;
        state.loadingMore = false;
      }
    }
  }

  /**
   * Open the upload dialog; an unsent draft from earlier in this workspace is kept.
   *
   * Args:
   *   target: The library the view shows. A concrete library becomes the draft target;
   *     null (every library is listed) keeps the target chosen earlier for this draft.
   */
  function openUpload(target: LibraryRef | null = null) {
    if (disposed || state.uploadLocked) return;
    if (target !== null && !sameLibrary(state.draftTarget, target)) {
      state.draftTarget = target;
      draftChanged();
    }
    state.uploadOpen = true;
  }

  /** Choose the draft target in the dialog; a new target is a new upload request. */
  function setUploadTarget(target: LibraryRef | null) {
    if (disposed || state.uploadPhase === 'sending') return;
    if (sameLibrary(state.draftTarget, target)) return;
    state.draftTarget = target;
    draftChanged();
  }

  function sameLibrary(a: LibraryRef | null, b: LibraryRef | null): boolean {
    if (a === null || b === null) return a === b;
    if (a.type === 'company' || b.type === 'company') return a.type === b.type;
    return a.project.id === b.project.id;
  }

  /**
   * Drop the upload draft because admin access is gone or doubtful.
   *
   * The dialog closes and the file, title, request ID and messages are cleared. A
   * request already sent is not cancelled: the server decides, and a receipt from it is
   * still shown, but a late error no longer reopens anything.
   */
  function discardUpload() {
    if (disposed) return;
    draftRequestId = null;
    state.formError = null;
    if (state.uploadPhase !== 'sending') state.uploadPhase = 'idle';
    resetDraft();
  }

  /** Unlock upload after the caller has confirmed that the user is still an admin. */
  function restoreUpload() {
    if (disposed) return;
    state.uploadLocked = false;
  }

  function closeUpload() {
    // While a request runs the dialog stays open, so its outcome is not lost.
    if (state.uploadPhase === 'sending') return;
    state.uploadOpen = false;
  }

  /** A changed draft is a new upload: drop its request ID and any stale outcome message. */
  function draftChanged() {
    draftRequestId = null;
    state.formError = null;
    if (state.uploadPhase === 'unknown') state.uploadPhase = 'idle';
  }

  /**
   * Take the files chosen by the picker or dropped on the dialog.
   *
   * Only one valid file is accepted. When the choice has several files or an invalid
   * file, the error is shown and the previous valid file stays selected. Nothing is sent.
   */
  function selectFiles(files: ArrayLike<File>) {
    if (disposed || state.uploadPhase === 'sending' || files.length === 0) return;
    if (files.length > 1) {
      state.fileError = 'file_multiple';
      return;
    }
    const file = files[0];
    const error = validateUploadFile(file);
    if (error !== null) {
      state.fileError = error;
      return;
    }
    state.draftFile = file;
    state.fileError = null;
    draftChanged();
    if (!state.draftTitleEdited || state.draftTitle.trim() === '') {
      state.draftTitle = suggestDocumentTitle(file.name);
      state.draftTitleEdited = false;
      state.titleError = null;
    }
  }

  function setTitle(title: string) {
    if (disposed || state.uploadPhase === 'sending') return;
    state.draftTitle = title;
    state.draftTitleEdited = true;
    state.titleError = null;
    draftChanged();
  }

  function removeFile() {
    if (disposed || state.uploadPhase === 'sending') return;
    state.draftFile = null;
    state.fileError = null;
    draftChanged();
  }

  function validateDraft(): boolean {
    if (disposed) return false;
    state.fileError =
      state.draftFile === null ? 'file_required' : validateUploadFile(state.draftFile);
    state.titleError = validateDocumentTitle(state.draftTitle);
    return state.fileError === null && state.titleError === null;
  }

  function resetDraft() {
    state.uploadOpen = false;
    state.draftFile = null;
    state.draftTarget = null;
    state.draftTitle = '';
    state.draftTitleEdited = false;
    state.fileError = null;
    state.titleError = null;
  }

  /**
   * Send the draft once and record what the server answered.
   *
   * Only one request runs at a time. The request is never retried automatically: a
   * network error, a timeout, a 5xx or an unreadable answer leaves the phase 'unknown'
   * and keeps the draft, because the server may already have stored the file.
   */
  async function submitUpload() {
    if (disposed || state.uploadLocked || state.uploadPhase === 'sending') return;
    state.formError = null;
    const file = state.draftFile;
    const target = state.draftTarget;
    if (!validateDraft() || file === null || target === null) return;
    const requestId = (draftRequestId ??= crypto.randomUUID());
    const request = new AbortController();
    uploadController = request;
    const timer = setTimeout(() => request.abort(), UPLOAD_TIMEOUT_MS);
    state.uploadPhase = 'sending';
    try {
      const receipt = await uploadDocument(
        target.type === 'company'
          ? { type: 'company' }
          : { type: 'project', projectId: target.project.id },
        { file, title: state.draftTitle, request_id: requestId },
        csrfToken,
        request.signal,
      );
      if (disposed || uploadController !== request) return;
      acceptReceipt(receipt.document, target);
    } catch (error) {
      if (disposed || uploadController !== request) return;
      if (error instanceof DocumentsApiError && error.status === 401) {
        dispose();
        onexpired();
        return;
      }
      applyUploadError(error);
    } finally {
      clearTimeout(timer);
      if (!disposed && uploadController === request) uploadController = null;
    }
  }

  function applyUploadError(error: unknown) {
    state.uploadPhase = 'idle';
    // The draft was discarded while the request ran (access lost): nothing to report on.
    if (!state.uploadOpen && state.draftFile === null) return;
    const status =
      error instanceof DocumentsApiError && error.kind === 'http' ? error.status : undefined;
    const code = error instanceof DocumentsApiError ? error.code : undefined;
    if (status === 403 && code === 'admin_required') {
      // Lock first, so nothing can be sent again before the caller checks the role.
      state.uploadLocked = true;
      discardUpload();
      onadminrequired();
      return;
    }
    // The chosen project is gone or archived: keep file and title, ask for another library.
    if (
      (status === 404 && code === 'project_not_found') ||
      (status === 409 && code === 'project_archived')
    ) {
      state.formError = status === 404 ? 'target_unavailable' : 'target_archived';
      state.draftTarget = null;
      draftRequestId = null;
      onprojectsstale();
      return;
    }
    // 404/405/501: the upload API is missing; never fall back to another route.
    if (status === 404 || status === 405 || status === 501) {
      state.formError = 'service_unavailable';
    } else if (status === undefined || status === 408 || status >= 500) {
      state.uploadPhase = 'unknown';
    } else if (status === 422) {
      if (code === 'title_required' || code === 'title_too_long') state.titleError = code;
      else if (
        code === 'file_required' ||
        code === 'file_empty' ||
        code === 'file_too_large' ||
        code === 'file_type_unsupported'
      )
        state.fileError = code;
      else state.formError = 'validation_error';
    } else if (status === 403 && (code === 'csrf_invalid' || code === 'origin_not_allowed')) {
      // A session problem, not a role change: keep the draft and the admin role.
      state.formError = 'session_check';
    } else {
      state.formError = 'upload_failed';
    }
  }

  /**
   * Show the accepted document, drop the draft and close the dialog.
   *
   * The document is in `library`, the target the request was sent to. It is added to
   * the list only when the listed library includes it.
   */
  function acceptReceipt(receipt: DocumentSummary, library: LibraryRef) {
    const document: LibraryDocument = { ...receipt, library };
    acceptedDocuments.set(document.document_id, document);
    const hiddenByFilter = isFiltered() || !listsLibrary(library);
    if (!hiddenByFilter) {
      const index = state.items.findIndex((item) => item.document_id === document.document_id);
      state.items =
        index === -1
          ? [document, ...state.items]
          : state.items.map((item, i) => (i === index ? document : item));
    }
    state.receiptNotice = { title: document.title, hiddenByFilter, library };
    state.uploadPhase = 'idle';
    draftRequestId = null;
    applyStatus(document.document_id, {
      status: document.status,
      error_code: document.error_code,
    });
    if (!isTerminal(document.status)) track(document.document_id);
    resetDraft();
    ondocumentschanged(library);
  }

  /**
   * Drop one deleted document from the list and every local cache, without a request.
   *
   * Also used for a document deleted through another documents owner, so a cached
   * receipt or a status poll cannot bring the row back.
   */
  function forgetDocument(id: string) {
    if (disposed) return;
    deletedIds.add(id);
    acceptedDocuments.delete(id);
    knownStatuses.delete(id);
    tracked.delete(id);
    timedOutIds.delete(id);
    state.processingTimedOut = timedOutIds.size > 0;
    state.items = state.items.filter((item) => item.document_id !== id);
  }

  /**
   * Delete one document as an administrator, then reload the list.
   *
   * A 404 document_not_found means it is already gone, which is reported as success
   * with `gone`. A 403 admin_required locks admin actions and calls `onadminrequired`;
   * a 401 ends the session. Other failures leave the list unchanged.
   *
   * Args:
   *   document: The listed row to delete; its library tells callers what changed.
   *
   * Returns:
   *   The outcome for the confirm dialog, which shows the error or closes.
   */
  async function deleteDocument(document: LibraryDocument): Promise<DeleteDocumentResult> {
    if (disposed || state.uploadLocked) return { ok: false, code: 'admin_required' };
    const request = new AbortController();
    deleteController = request;
    let gone = false;
    try {
      await deleteDocumentRequest(document.document_id, csrfToken, request.signal);
    } catch (error) {
      if (disposed) return { ok: false, code: 'delete_failed' };
      const status =
        error instanceof DocumentsApiError && error.kind === 'http' ? error.status : undefined;
      const code = error instanceof DocumentsApiError ? error.code : undefined;
      if (status === 401) {
        dispose();
        onexpired();
        return { ok: false, code: 'delete_failed' };
      }
      if (status === 403 && code === 'admin_required') {
        state.uploadLocked = true;
        discardUpload();
        onadminrequired();
        return { ok: false, code: 'admin_required' };
      }
      if (status === 403 && (code === 'csrf_invalid' || code === 'origin_not_allowed')) {
        return { ok: false, code: 'session_check' };
      }
      if (status !== 404 || code !== 'document_not_found') {
        return { ok: false, code: 'delete_failed' };
      }
      gone = true;
    } finally {
      if (deleteController === request) deleteController = null;
    }
    if (disposed) return { ok: true, gone };
    forgetDocument(document.document_id);
    ondocumentdeleted(document.document_id, document.library);
    ondocumentschanged(document.library);
    void reload();
    return { ok: true, gone };
  }

  function dispose() {
    disposed = true;
    clearTimeout(searchTimer);
    searchTimer = undefined;
    state.query = '';
    state.status = undefined;
    controller?.abort();
    controller = null;
    state.items = [];
    state.nextCursor = null;
    state.loading = false;
    state.loadingMore = false;
    state.loaded = false;
    state.error = null;
    uploadController?.abort();
    uploadController = null;
    draftRequestId = null;
    acceptedDocuments.clear();
    state.uploadPhase = 'idle';
    state.formError = null;
    state.receiptNotice = null;
    clearTimeout(pollTimer);
    pollTimer = undefined;
    pollController.abort();
    deleteController?.abort();
    deleteController = null;
    deletedIds.clear();
    knownStatuses.clear();
    tracked.clear();
    timedOutIds.clear();
    state.processingTimedOut = false;
    state.uploadLocked = false;
    state.statusAnnouncement = null;
    resetDraft();
  }
  return Object.assign(state, {
    reload,
    loadMore,
    setLibrary,
    setQuery,
    setStatus,
    openUpload,
    closeUpload,
    discardUpload,
    restoreUpload,
    selectFiles,
    setTitle,
    setUploadTarget,
    removeFile,
    validateDraft,
    submitUpload,
    refreshStatuses,
    dismissReceipt,
    forgetDocument,
    deleteDocument,
    dispose,
  });
}
