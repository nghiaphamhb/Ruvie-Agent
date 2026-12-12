# Ruvie Agent architecture

Section 1 describes the active application and must stay aligned with code.
Section 2 is a target proposal, not implemented functionality. Commands are in
[README](../README.md); database operations are in [database setup](database-setup.md).

## 1. Current architecture

Updated 2026-12-11 (through F025: project document upload, after BE024/FE024 project management, lifecycle, document library and project conversations).

### Runtime components

| Component | Responsibility |
| --- | --- |
| Frontend | Svelte 5, Vite, TypeScript in `frontend/`; desktop web only |
| HTTP API | FastAPI in `backend/ruvie/`; authenticates, calls services, serializes HTTP/SSE |
| Document worker | `ruvie.worker_cli`; one loop that claims ingestion jobs (read private upload, extract, chunk, embed) and deletes queued blobs of deleted documents and purged projects |
| Database | PostgreSQL with pgvector; system of record for identity, permissions, documents, vectors, jobs and settings |
| Blob storage | `LocalBlobStore` at repository-root `data/uploads/`, shared by API and worker; never public |
| Embedding / LLM providers | Server-configured connections stored in PostgreSQL |

In development Vite proxies `/auth`, `/admin`, `/projects`, `/documents`, `/llm`,
`/models`, `/conversations` and `/chat` to `127.0.0.1:8000`. Docker runs PostgreSQL only; there is no
separate vector database, queue or agent orchestrator. `main.py` owns the engine,
session factory, embedding client, query embedder and blob store; the worker builds
its own with the same settings. `/health` and `/ready` do not probe the database.

### Backend modules

Paths are under `backend/ruvie/`.

| Module | Responsibility |
| --- | --- |
| `main.py`, `dependencies.py` | Resource lifecycle, router registration, trusted identity |
| `api/`, `contracts/` | Request validation, Origin/CSRF checks, service calls, response contracts, HTTP/SSE; one module per URL resource |
| `api/admin/` | Administrator routes: `/admin/users`, `/admin/projects`, `/admin/documents/company`, `/admin/documents/projects/{project_id}`, `DELETE /admin/documents/{document_id}`, `/admin/llm/connection`, `/admin/embedding/connection` |
| `api/errors.py`, `api/security.py` | `SafeRoute`, the shared error boundary; Origin and CSRF checks, write-access dependencies |
| `services/auth.py`, `services/accounts.py` | Sessions, passwords, bootstrap; admin account management |
| `services/projects.py` | Project reads for users (list, overview, members); admin project and member management, archive/restore, purge |
| `services/documents/access.py` | The document read and chat SQL rules; the readable-project predicate |
| `services/documents/` | Upload, ingestion, status, citations |
| `services/documents/upload.py` | Admin-only, idempotent upload to the company library or a project |
| `services/documents/deletion.py` | Admin-only deletion of one whole document; queues its blob |
| `services/documents/library_view.py`, `library.py` | Public document view, status mapping; library list (all/company/project), search, status |
| `services/documents/blob_deletion.py` | Worker step that deletes queued blobs, retrying with backoff |
| `services/documents/retrieval.py` | Authorized retrieval, cosine search over READY content, citations |
| `services/documents/content.py` | Authorized file read for the content route |
| `services/chat/` | Chat orchestration, context, conversation history, durable stream events |
| `services/ai/` | LLM/embedding connections, encrypted credentials, policy, model preferences |
| `adapters/` | Provider transports and blob storage |
| `models/`, `database.py`, `config.py` | SQLAlchemy model, session setup, server configuration |

Chat gets document context only through `AuthorizedRetrievalService`. `ChatService`
returns `ChatStreamEvent` values; `api/chat.py` encodes SSE. Do not add layers or
move modules for convention alone.

Every router uses a route class derived from `SafeRoute` (`api/errors.py`). A route
class only declares its Origin code, an ordered table of exception → status and code,
and its answer to an unexpected failure. `SafeRoute` checks Origin before the body is
read, answers `{"detail": {"code": …}}` without exception text or request input, and
adds `Cache-Control: no-store` unless the handler set its own policy. Do not write a
separate try/except boundary in a router.

### Data model

| Tables | State |
| --- | --- |
| `users`, `auth_sessions` | Accounts (`system_role` `user`/`admin`, `is_active`), password hashes, sessions, presence |
| `projects`, `memberships` | Projects (`code` unique ignoring case, fixed after creation and reserved after purge; `name` unique among projects that are not purged; `description`, `archived_at`, `deleted_at`); one membership row per user and project, no roles |
| `blob_deletions` | Blob URIs of deleted or purged documents waiting for deletion: attempts, next attempt, safe error code |
| `documents` | One uploaded file: scope (`project`/`company`), title, filename, MIME type, size, hash, private blob URI, uploader, upload request ID, embedding model |
| `ingestion_jobs` | One per document; the only status (`pending`/`running`/`ready`/`failed`), attempts, heartbeat, safe error code |
| `document_chunks` | Immutable text, offsets, PDF page or PPTX slide `page_start`/`page_end`, 1024-dimension vectors (HNSW cosine) |
| `organization_llm_settings`, `organization_embedding_settings`, `user_llm_settings` | Reply and embedding connections (encrypted key, allowlist, network route); per-user model choice |
| `chat_*` tables | Conversations (optional `project_id`, fixed at creation; NULL = general), turns, generation attempts, citations, context checkpoints |

- Schema changes use Alembic in `backend/migrations/`; never alter an applied migration.
- Embedding profile: `baai/bge-m3`, 1024 dimensions, cosine. Settings and schema must agree.
- Each upload creates a new document; file and chunks never change, only the job state.
- A `company` document has no project (`ck_documents_scope_project`); a project
  with documents cannot be deleted (`RESTRICT`). `(uploaded_by_user_id, upload_request_id)` is unique.
- Project rows are never deleted, so a purged code is never reused. `ck_projects_lifecycle`
  allows `deleted_at` (purged) only after `archived_at`. `chat_conversations.project_id`
  references the project with `RESTRICT`; purge deletes those conversations explicitly.
- Chat sources and citations are identified by `document:chunk`; history saved with the
  older `document:revision:chunk` form is converted when read.

### Identity and authorization

**Sessions.** Login and first-admin bootstrap set a Secure HttpOnly cookie session
with a CSRF token. State-changing requests check Origin, session and CSRF. Emails
are lowercase and unique. Bootstrap is allowed only with zero users, under a
PostgreSQL advisory lock. A disabled account with a correct password gets 403
`account_disabled` and no session; wrong credentials get a generic 401.

**Accounts (admin).** `/admin/users` creates accounts, looks up by exact email, lists
with presence, edits and (de)activates. Every write reloads and locks the active
admin and forbids caching. Deactivation
revokes the target's sessions and cannot remove the last active admin or self.
Creating accounts adds no memberships.

**Password change.** `POST /auth/password` validates the old password and a 12–128
character new one, updates the hash and revokes the user's other sessions
in one transaction; the current session stays.

**Presence.** The workspace sends `POST /auth/presence` every 30 s (60 s hidden),
throttled per session to 25 s. A session seen within 180 s makes the account online;
`users.last_active_at` keeps the last observation. Client timestamps are never trusted.

**Projects.** Only administrators create, edit, archive, restore and purge projects
and add or remove members (`/admin/projects`, Origin → session → CSRF → admin in the
database). Administrators read every project but are
not members. `ProjectReadAccess.readable_project_predicate` lets an active user read a
project that is not purged when they are an administrator or a member of it while it
is open (not archived). Every project that cannot be read (missing, not a member,
archived for a member, purged) gives the same 404 `project_not_found`. Members see each
other's display name only; only administrators see email.

**Documents.** Access is default-deny. There are two SQL rules in
`DocumentAccessService`; there are no direct grants.
- **Read** (`readable_documents_statement`): a `company` document for any active user,
  a `project` document for an active member of its open project, and any document
  for an active administrator (document deletion and purge remove documents). Used for lists, status,
  view/download and conversation history.
- **Chat** (`chat_documents_statement`): read ∩ (company ∪ open project). Used by
  passage search. An archived project's documents are never used in chat, not even
  by an administrator.
- **Conversation** (`conversation_documents_statement`): chat ∩ (company ∪ the
  conversation's project). Used for chat retrieval and for sources carried into a new
  prompt. A general conversation (`project_id` NULL) uses the company library only.
  The project is read from the stored conversation (`AuthorizedScope.for_conversation`),
  never from the request; the scope only narrows the chat rule.

Apply the rule in SQL before selecting passages, building LLM context or serializing
documents. Client-supplied project/document IDs only identify resources. Responses
and citations never expose blob URIs.

### Main flows

**Document upload** (Documents view and the project page Documents tab):
1. `POST /admin/documents/company` or `POST /admin/documents/projects/{project_id}`
   (multipart `file`, `title`, `request_id`): Origin before reading the body, then
   session, CSRF, admin. Content is detected from bytes (PDF, DOCX, XLSX, PPTX or UTF-8 text; CSV and Markdown
   by extension; ≤ 100 MiB). Office packages are checked in `services/documents/formats.py`
   (entry count, uncompressed size, compression ratio, encryption, macros, DOCTYPE).
   Errors are one safe `{detail: {code}}`. The dialog uploads into the library shown;
   under "all" the admin chooses the company library or an open project.
2. The service locks the admin, returns the earlier receipt for a repeated
   `request_id`, then for a project locks the project row: missing or purged gives
   404 `project_not_found`, archived gives 409 `project_archived` (a concurrent archive
   or purge waits). Otherwise it writes the blob and creates document and job
   in one transaction; on failure the blob is removed. Returns 202.
3. `GET /documents?library=all|company|project` (`project_id` only with `project`)
   lists readable documents newest first, with title search, status filter and
   opaque cursor. Each item carries `library: {type, project}`; `library` only narrows
   the readable set, and an unreadable project gives 404 `project_not_found`.
   `GET /documents/{id}/status` returns one readable document's state (company or project)
   or one 404 for missing/unreadable. All are `no-store`.
4. Status is the job state (`pending`, `running`, `ready`, `failed`). The browser polls every 2 s for up to 5 min.

**One upload service.** `DocumentUploadService` serves both libraries with an
`UploadTarget` (company, or one open project); only administrators upload. Both HTTP
routes share one form reader and error table; the old `POST /documents/upload` and
revision status routes are removed.

**Document deletion.** `DELETE /admin/documents/{document_id}`: Origin, session and CSRF
in the route, then `DocumentDeletionService` locks the admin, the document's project (if
any) and the document row, in the same order as upload and purge. In one transaction it
queues the `blob_uri` in `blob_deletions` and deletes the document; its job and chunks
cascade. Stored bytes and chunks are never edited. Documents of archived projects can be
deleted. Returns 204; a missing or already deleted document gives 404
`document_not_found`, a database failure 500 `document_delete_failed`. Chat history keeps
its source rows and shows them as `content_unavailable`. A repeated upload `request_id`
after deletion creates a new document.

**Project lifecycle.**
1. Archive (`POST /admin/projects/{id}/archive`) sets `archived_at`; restore clears
   it. Both are idempotent. An archived project cannot be edited or gain members;
   members lose read access, administrators keep it, and nobody uses its documents in chat.
2. Purge (`POST /admin/projects/{id}/purge` with `confirm_code` equal to the code,
   only after archive) runs in one transaction under a row lock: queue each document
   `blob_uri` in `blob_deletions`, delete the documents (jobs and chunks cascade), every
   member's conversations in the project (turns, attempts, sources and checkpoints cascade;
   a running generation finds its attempt gone and stops writing) and the memberships,
   set `deleted_at`. Returns 202. It cannot be undone. The code
   stays reserved; the name can be used again.
3. The worker deletes one due blob per loop with `skip_locked`; deleting a missing
   file counts as success. A failure is retried after 1 minute, doubling up to 24
   hours, and is never dropped. A document that disappears during ingestion ends the
   job quietly; the cascade has already removed its job and chunks.

**Ingestion.** The worker claims jobs with row locks and `skip_locked`, keeps a
heartbeat, retries stale or failed work within limits, extracts, chunks and embeds.
PDF text is extracted per page and PPTX text per slide to record chunk pages; DOCX and
XLSX have no pages. A document of more than 5 000 chunks fails as `document_too_long`
before any embedding request. Only a fully indexed document becomes `ready`; failures
store a safe error code.

**File content.** `GET /documents/{id}/content` (`?download=1` for an attachment) is
the only way to read stored bytes. `DocumentContentService` applies the readable
predicate in any job state, reads the blob and ends the read transaction. Missing and
unreadable documents give the same 404. Headers: server `mime_type` (TXT, CSV and
Markdown as `text/plain; charset=utf-8`; DOCX, XLSX and PPTX always as an attachment),
`Content-Disposition` with `filename*=UTF-8''…`, `private, no-store`, `nosniff` and
`Content-Security-Policy: sandbox`; no blob URI or signed URL is returned.

**Chat.**
1. `POST /chat` takes the question, request UUID, optional conversation UUID and an
   allowed model ID. A new conversation may name a `project_id`; it only chooses the
   target and is refused with an existing conversation (422). The owner must be able
   to open the project (404 `project_not_found`) and it must be open (409
   `project_archived`); the project never changes afterwards. Client history,
   summaries, provider settings and ACL scopes are rejected. Retry targets an owned
   saved turn.
2. `ChatService.start` checks ownership/idempotency and, for a project conversation,
   `ConversationService.require_chat_access` on every turn and retry: the owner must be
   an active member or administrator and the project open, otherwise 403
   `project_access_required` before anything is recorded. It then snapshots the
   provider and commits admission before SSE `accepted`. A turn already running is
   not stopped by a later change.
3. `ChatContextBuilder` loads owned history, re-applies the conversation rule to
   retained sources, uses bounded summary checkpoints and may rewrite one search
   query; the original question is kept. Retrieval goes through
   `AuthorizedRetrievalService`.
4. Citations, context dependencies and metadata are committed before the first
   answer delta. SSE events: `accepted`, `context`, `delta`, `citations`, `completed`,
   `error`. Stop, disconnect and lease fencing reject late writes.
5. Revoked or deleted sources hide dependent answers/citations in history. Context
   budgets come from server `ContextPolicy` (`CHAT_CONTEXT_*` settings). No database
   transaction stays open across provider calls; opening history calls no provider.
6. `/conversations` lists, renames, deletes owned conversations and stops or retries
   turns; a conversation ID never grants document access. `?project_id=` keeps the
   caller's conversations in one project. Every conversation returns
   `project: {id, name, archived} | null`; it is `null` when the owner can no longer
   open the project.

**Provider settings.** Admins read, verify and apply reply and embedding connections
separately (`/admin/llm/connection`, `/admin/embedding/connection`). Apply probes first, then
locks the actor, compares the version and commits the settings. API keys are
write-only, Fernet-encrypted with a server key. Employees see only allowed models
from the fresh provider catalog. Transport rejects redirects and prohibited
destinations, verifies TLS, pins DNS, strips cookies and ignores ambient proxy
variables. Routes are `direct` or SOCKS5 without credentials; proxy failure never
falls back to direct. New settings apply to the next operation without restart.

### Frontend

`App.svelte` owns auth, session and toasts and mounts the workspace per account.
`app/WorkspacePage.svelte` composes layouts and feature owners and handles
navigation and focus; `app/navigation.ts` maps views to URLs. Layouts do not import
pages; features and shared UI do not import app pages; shared UI does not import features.

| Under `frontend/src/lib/` | Responsibility |
| --- | --- |
| `app/`, `app/layout/` | Page composition, navigation, session lifecycle; shell, sidebar, account menu |
| `features/auth/` | Login/registration, session client, presence |
| `features/accounts/` | Account administration |
| `features/chat/`, `chat/rendering/` | Turns, streaming, history lists and project filter, Retry/Stop, citations; safe Markdown |
| `features/documents/` | Library list, upload dialog with target library, status polling |
| `features/documents/citations/` | Citation contract, validation, source details (chat and search) |
| `features/projects/` | Project list and project page (Overview, Documents, My conversations, Members) |
| `features/ai/models/`, `ai/connections/` | Model catalog/selection; organization connection forms |
| `features/settings/` | Personal Appearance/Account and admin settings composition |
| `shared/`, `i18n/` | Reusable UI; vi-VN/en-US/ru-RU catalogs |

- Feature owners live for one workspace. Navigation keeps drafts and running work;
  logout or a 401 disposes owners and ignores late responses.
- Project chat (FE024 wave b): "New chat in project" keeps the target project in
  chat state only (not the URL) and sends `project_id` with the first question; later
  turns send only `conversation_id`. A toolbar chip names the project. A refused send
  (`project_access_required`, `project_not_found`, `project_archived`) keeps the typed
  text, removes the unsaved turn and locks sending with one generic reason; a stored
  conversation whose `project.archived` is true opens locked. History and the project
  page's "My conversations" tab use their own list owners (`conversation-list-state`)
  with `?project_id=`, so filtering never changes the sidebar list.
- Admin views (`?view=admin-users`, `admin-settings`) re-check the server session
  before mounting `app/AdminPage.svelte`. URL state is never authorization.
- Settings → Appearance stores language and theme in the browser per account
  (`ruvie.ui.locale`, `ruvie.ui.theme.<user-id>`); nothing is sent to the backend.
- Chat Markdown uses pinned `marked` with escaping; raw HTML stays text; links
  allow only absolute HTTP/HTTPS.
- Workspace groups use the page background without borders, card radius or
  shadow; settings tabs share `SettingsPanel.svelte`.

### Gaps

Notes, Workspace library tabs, folders and chat Controls are placeholders. The
frontend has no document viewer yet (the content route exists). There are no general
system settings,
ticket integration, tool execution or role/software personalization.
`references/` is read-only legacy source, never a runtime dependency.

## 2. Target architecture (proposal)

Không phải chức năng đã có. Mục tiêu:

- nhiều project, quyền đọc tài liệu theo tài liệu;
- RAG có trích dẫn nguồn;
- Skills và external tools có kiểm soát;
- đánh giá bằng scenario và metrics theo kế hoạch thực nghiệm (tài liệu nội bộ);
- audit cho truy cập bị từ chối và tool call.

Thứ tự bắt buộc: **Authentication → Authorization → Authorized scope → Retrieval →
Personalization → LLM**. Personalization không được mở rộng phạm vi đã được cấp.

| Thành phần | Vai trò mục tiêu |
| --- | --- |
| Frontend | Chat, tài liệu, project context, trích dẫn, trạng thái tool; xác nhận hành động có side effect (chỉ là UX) |
| Authorization Service | Xác định membership, tạo authorized scope cho retrieval, kiểm tra lại tool/object, ghi allow/deny |
| Chat Orchestrator | Nhận query và context đã kiểm, gọi retrieval, chọn tool, gọi LLM với nguồn đã cấp quyền |
| Retrieval | Ingestion (parse, chunk, embed, metadata); truy vấn luôn lọc theo scope trước, không lọc sau |
| Personalization | Xếp hạng/lọc trong tập đã cấp quyền theo project, software, version; không thêm quyền |
| Skills | Workflow đã review với input/output có kiểu (Troubleshooting, Log Analysis, Incident Summary, Ticket Preparation) |
| Typed Tool Adapter | Chỉ các operation khai báo trước; validate tham số, kiểm quyền tool và object, xác nhận side effect, audit |
| External systems | Compatibility registry (mock trước), ticket system; `create_ticket` không bao giờ chạy chỉ từ câu trả lời của model |

Ràng buộc thiết kế:

- Quyền không do LLM hay frontend quyết định; tài nguyên không được phép không vào
  LLM context, tool result hay trích dẫn.
- Vector search nhận filter/scope đã cấp quyền trước khi truy vấn.
- Hành động có side effect cần xác nhận rõ và kiểm quyền lần hai.
- Kết quả RAG và tool giữ nguồn gốc.
- Tích hợp ngoài là adapter để dùng mock cho thực nghiệm.
- Không shell, không tool/filter Python lưu trong database, không tool server do user cung cấp.
- Mỗi lần thực nghiệm ghi lại revision ứng dụng, migration, LLM, embedding model,
  dataset, quyền người dùng, trạng thái tool và tham số sinh để tái lập.
