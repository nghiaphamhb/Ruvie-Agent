# Ruvie Agent architecture

Section 1 describes the active application and must stay aligned with code.
Section 2 is a target proposal, not implemented functionality. Commands are in
[README](../README.md); database operations are in [database setup](database-setup.md).

## 1. Current architecture

Updated 2026-12-09 (through BE023).

### Runtime components

| Component | Responsibility |
| --- | --- |
| Frontend | Svelte 5, Vite, TypeScript in `frontend/`; desktop web only |
| HTTP API | FastAPI in `backend/ruvie/`; authenticates, calls services, serializes HTTP/SSE |
| Ingestion worker | `ruvie.worker_cli`; claims PostgreSQL jobs, reads private uploads, extracts, chunks and embeds text |
| Database | PostgreSQL with pgvector; system of record for identity, permissions, documents, vectors, jobs, settings and audit |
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
| `api/`, `contracts/` | Request validation, Origin/CSRF checks, service calls, response contracts, HTTP/SSE |
| `services/auth.py`, `services/accounts.py` | Sessions, passwords, bootstrap; admin account management |
| `services/projects.py`, `services/documents/access.py` | Project membership; the shared readable-document SQL predicate |
| `services/documents/` | Upload, ingestion, status, citations |
| `services/documents/upload.py` | Admin-only, idempotent upload to the company library or a project |
| `services/documents/library_view.py`, `company_library.py` | Public document view, status mapping; company list/search/status |
| `services/documents/retrieval.py` | Authorized retrieval, cosine search over READY content, citations, retrieval audit |
| `services/documents/content.py` | Authorized file read for the content route, view/download audit |
| `services/chat/` | Chat orchestration, context, conversation history, durable stream events |
| `services/ai/` | LLM/embedding connections, encrypted credentials, policy, model preferences |
| `services/audit.py` | Audit records |
| `adapters/` | Provider transports and blob storage |
| `models/`, `database.py`, `config.py` | SQLAlchemy model, session setup, server configuration |

Chat gets document context only through `AuthorizedRetrievalService`. `ChatService`
returns `ChatStreamEvent` values; `api/chat.py` encodes SSE. Do not add layers or
move modules for convention alone.

### Data model

| Tables | State |
| --- | --- |
| `users`, `auth_sessions` | Accounts (`system_role` `user`/`admin`, `is_active`), password hashes, sessions, presence |
| `projects`, `memberships` | Projects; one membership row per user and project, no roles |
| `documents` | One uploaded file: scope (`project`/`company`), title, filename, MIME type, size, hash, private blob URI, uploader, upload request ID, embedding model |
| `ingestion_jobs` | One per document; the only status (`pending`/`running`/`ready`/`failed`), attempts, heartbeat, safe error code |
| `document_chunks` | Immutable text, offsets, PDF `page_start`/`page_end`, 1024-dimension vectors (HNSW cosine) |
| `organization_llm_settings`, `organization_embedding_settings`, `user_llm_settings` | Reply and embedding connections (encrypted key, allowlist, network route); per-user model choice |
| `chat_*` tables | Conversations, turns, generation attempts, citations, context checkpoints |
| `audit_events` | Append-only decisions; update/delete blocked in the database |

- Schema changes use Alembic in `backend/migrations/`; never alter an applied migration.
- Embedding profile: `baai/bge-m3`, 1024 dimensions, cosine. Settings and schema must agree.
- Each upload creates a new document; file and chunks never change, only the job state.
- A `company` document has no project (`ck_documents_scope_project`); a project
  with documents cannot be deleted (`RESTRICT`). `(uploaded_by_user_id, upload_request_id)` is unique.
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
admin, writes audit in the same transaction and forbids caching. Deactivation
revokes the target's sessions and cannot remove the last active admin or self.
Creating accounts adds no memberships.

**Password change.** `POST /auth/password` validates the old password and a 12–128
character new one, updates the hash, revokes the user's other sessions and audits
in one transaction; the current session stays.

**Presence.** The workspace sends `POST /auth/presence` every 30 s (60 s hidden),
throttled per session to 25 s. A session seen within 180 s makes the account online;
`users.last_active_at` keeps the last observation. Client timestamps are never trusted.

**Documents.** Access is default-deny. `DocumentAccessService.readable_documents_statement`
allows a `company` document for any active user, a `project` document for an active
member of its project, and any document for an active administrator; there are no
direct grants. Apply it in SQL before selecting passages, building LLM context or
serializing documents. Client-supplied project/document IDs only identify
resources. Responses and citations never expose blob URIs.

### Main flows

**Company library upload** (frontend Documents view):
1. `POST /admin/documents/company` (multipart `file`, `title`, `request_id`): Origin
   before reading the body, then session, CSRF, admin. Content is detected from bytes
   (PDF or UTF-8 text, ≤ 25 MiB). Errors are one safe `{detail: {code}}`.
2. The service locks the admin, returns the earlier receipt for a repeated
   `request_id`, otherwise writes the blob and creates document, job and
   audit in one transaction; on failure the blob is removed. Returns 202.
3. `GET /documents/company` lists readable company documents newest first, with
   title search, status filter and opaque cursor. `GET /documents/{id}/status`
   returns one document's state or one 404 for missing/unreadable. Both `no-store`.
4. Status is the job state (`pending`, `running`, `ready`, `failed`). The browser polls every 2 s for up to 5 min.

**One upload service.** `DocumentUploadService` serves both libraries with an
`UploadTarget` (company, or one existing project); only administrators upload. The
project HTTP route (`POST /admin/documents/projects/{project_id}`) arrives with BE024;
the old `POST /documents/upload` and revision status routes are removed.

**Ingestion.** The worker claims jobs with row locks and `skip_locked`, keeps a
heartbeat, retries stale or failed work within limits, extracts, chunks and embeds.
PDF text is extracted per page to record chunk pages. Only a fully indexed document
becomes `ready`; failures store a safe error code.

**File content.** `GET /documents/{id}/content` (`?download=1` for an attachment) is
the only way to read stored bytes. `DocumentContentService` applies the readable
predicate in any job state, reads the blob, and audits `document.view` or
`document.download` (allow after a successful read, deny otherwise). Missing and
unreadable documents give the same 404. Headers: server `mime_type` (TXT as UTF-8),
`Content-Disposition` with `filename*=UTF-8''…`, `private, no-store`, `nosniff` and
`Content-Security-Policy: sandbox`; no blob URI or signed URL is returned.

**Passage search.** `POST /documents/retrieve` takes `query` and `limit` only. The
query is embedded; `AuthorizedRetrievalService` filters readable documents with a `ready` job in
SQL before cosine ranking, builds citations and audits the access.

**Chat.**
1. `POST /chat` takes the question, request UUID, optional conversation UUID and an
   allowed model ID. Client history, summaries, provider settings and ACL scopes are
   rejected. Retry targets an owned saved turn.
2. `ChatService.start` checks ownership/idempotency, snapshots the provider and
   commits admission before SSE `accepted`.
3. `ChatContextBuilder` loads owned history, re-applies the readable predicate to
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
   turns; a conversation ID never grants document access.

**Provider settings.** Admins read, verify and apply reply and embedding connections
separately (`/admin/llm/connection`, `/admin/embedding/connection`). Apply probes first, then
locks the actor, compares the version and commits settings plus audit. API keys are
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
| `features/chat/`, `chat/rendering/` | Turns, streaming, history, Retry/Stop, citations; safe Markdown |
| `features/documents/` | Company library list, upload dialog, status polling |
| `features/documents/citations/` | Citation contract, validation, source details (chat and search) |
| `features/projects/` | Project list and view |
| `features/ai/models/`, `ai/connections/` | Model catalog/selection; organization connection forms |
| `features/settings/` | Personal Appearance/Account and admin settings composition |
| `shared/`, `i18n/` | Reusable UI; vi-VN/en-US/ru-RU catalogs |

- Feature owners live for one workspace. Navigation keeps drafts and running work;
  logout or a 401 disposes owners and ignores late responses.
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
frontend has no document viewer yet (the content route exists). There is no project
management or project upload/list API (BE024), general system settings, ticket
integration, tool execution or role/software personalization.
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
