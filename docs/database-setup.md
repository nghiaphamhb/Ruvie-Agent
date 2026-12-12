# Ruvie Agent database setup

[Back to README](../README.md).

## Start PostgreSQL

Start Docker Desktop with Linux containers. Run these PowerShell commands from
the repository root. Replace the password placeholder with a local password.

The [pgvector image](https://github.com/pgvector/pgvector#docker) includes the
vector extension; Docker downloads it automatically when needed.

~~~powershell
docker volume create ruvie-postgres-data
docker run --detach --name ruvie-postgres --restart unless-stopped --publish 127.0.0.1:5432:5432 --env POSTGRES_USER=ruvie --env POSTGRES_PASSWORD=replace-with-local-password --env POSTGRES_DB=ruvie --mount source=ruvie-postgres-data,target=/var/lib/postgresql/data pgvector/pgvector:0.8.6-pg16-bookworm
~~~

The database is reachable through the host's loopback interface. The named
volume preserves data across container stops and replacement. These credentials
are for local development: POSTGRES_USER creates a PostgreSQL superuser, so
use a separate restricted application role for production.

Set the connection string in .env:

~~~dotenv
DATABASE_URL=postgresql+psycopg://ruvie:replace-with-local-password@127.0.0.1:5432/ruvie
~~~

URL-encode special characters in the password when placing it in DATABASE_URL;
keep the actual password in POSTGRES_PASSWORD. The backend and Alembic load
this .env automatically. An existing shell DATABASE_URL takes precedence.

Wait until PostgreSQL accepts connections; rerun the readiness command if
startup is still in progress:

~~~powershell
docker exec ruvie-postgres pg_isready -U ruvie -d ruvie
docker exec ruvie-postgres psql -U ruvie -d ruvie -c "SELECT current_database(), current_user;"
~~~

## Apply migrations

On a fresh Docker database, initialize Alembic's bookkeeping table before
the first upgrade. Existing migration identifiers exceed Alembic's default
32-character version column; this matches the end-to-end test setup:

~~~powershell
docker exec ruvie-postgres psql -U ruvie -d ruvie -v ON_ERROR_STOP=1 -c "CREATE TABLE IF NOT EXISTS alembic_version (version_num VARCHAR(128) NOT NULL PRIMARY KEY);"
~~~

Review the SQL, apply migrations to the database in `DATABASE_URL`, then check
the active revision:

~~~powershell
.\.venv\Scripts\python.exe -m alembic -c backend\alembic.ini upgrade head --sql
.\.venv\Scripts\python.exe -m alembic -c backend\alembic.ini upgrade head
.\.venv\Scripts\python.exe -m alembic -c backend\alembic.ini current
~~~

## Operate the database

Inspect the container and recent logs:

~~~powershell
docker ps --all --filter name=ruvie-postgres
docker logs --tail 100 ruvie-postgres
~~~

Use `docker stop ruvie-postgres` and `docker start ruvie-postgres` to stop and
start the container. Wait for readiness before starting the backend or worker.

Open an interactive SQL session (\q exits):

~~~powershell
docker exec -it ruvie-postgres psql -U ruvie -d ruvie
~~~

Changing `POSTGRES_USER`, `POSTGRES_PASSWORD`, or `POSTGRES_DB` does not update
an initialized volume. Reuse `ruvie-postgres-data` when replacing the container;
deleting it permanently deletes the database.

## Troubleshooting

- **Docker is not recognized or the daemon is unavailable:** install/start
  Docker Desktop, use Linux containers, and reopen the terminal.
- **Port 5432 is already in use:** choose another host port, such as
  --publish 127.0.0.1:5433:5432, when creating the container and update
  DATABASE_URL to use port 5433.
- **The container name is already in use:** inspect it with docker ps --all
  and start the existing container with docker start ruvie-postgres.
- **Connection refused:** check container logs and pg_isready, then confirm
  the host port in DATABASE_URL matches the published port.
- **Password authentication failed:** check .env against the password used
  when the volume was first initialized. Editing container environment
  variables does not reset an existing database password.




## F017 embedding connection cutover

Schedule a maintenance window and pause chat, uploads and the ingestion worker.
Back up PostgreSQL with your normal `pg_dump` procedure and verify the backup can
be restored to an isolated database. Back up the server's
`LLM_SETTINGS_ENCRYPTION_KEY` separately and securely; database ciphertext is
unreadable without that key. Never place plaintext provider credentials in backups
of operational instructions, screenshots or command history.

Review migration SQL and upgrade using the commands above. Migration 0013 creates
an unconfigured embedding singleton. It does not import environment variables or
chat credentials and does not change document revisions, vectors or reply policy.
Start the backend, sign in as an administrator and open System settings > AI
connections > Embedding model. Enter the provider URL and explicit key action,
load the embedding catalog, select `baai/bge-m3`, test the model and apply. Only
1024-dimensional cosine vectors are accepted. The catalog must expose
`/embeddings/models`; `/models` is not an embedding catalog.

Start the worker with the same database and encryption key, then reopen traffic.
New requests and claimed jobs read committed configuration without restart;
running operations keep their original connection through completion. No
`EMBEDDING_BASE_URL` or `EMBEDDING_API_KEY` fallback is available. Proxy and
local-origin permissions remain server settings and require process restart when
changed. Verify with a test document readable by the signed-in account.

To roll back, stop traffic and workers first, preserve a recoverable backup and
use the Alembic downgrade command with target `0012_organization_llm_settings`.
This drops only the embedding connection table, including its encrypted key.
It does not export plaintext credentials or restore environment configuration.
Run a compatible prior application version and explicitly configure its connection
using that version's instructions before reopening traffic. A subsequent upgrade
creates an empty singleton again. Do not downgrade a live process that expects
F017's table.

## BE023 single-document migration

Migration `0020_document_single_revision` changes data, not only schema. Stop the
API and workers, back up the database and review the SQL before upgrading:

~~~powershell
docker exec ruvie-postgres pg_dump -U ruvie -d ruvie -Fc -f /tmp/ruvie-before-0020.dump
docker cp ruvie-postgres:/tmp/ruvie-before-0020.dump .\ruvie-before-0020.dump
~~~

- Each upload becomes one document. A revision older than the latest of its
  document becomes a separate document with the revision ID; its chunks and chat
  sources move with it. Documents without any revision are deleted.
- File columns move to `documents`; processing state stays only in `ingestion_jobs`
  (`completed` becomes `ready`). Unsafe stored job error codes become `NULL`.
- Chunks lose project, hash and software columns and gain empty `page_start`/
  `page_end`; re-ingest is not needed. Chat sources keep `(document_id, chunk_id)`.

Downgrading to `0019_document_access_simplify` rebuilds one revision per document
(revision ID = document ID, software `''` for project documents). Split documents
stay separate, so a downgrade does not restore the original revision grouping;
restore the backup if that grouping is needed.

## BE024 project lifecycle migration

Migration `0021_project_lifecycle` adds `projects.description`, `archived_at`,
`deleted_at` (CHECK: purged only after archived), a unique index on `lower(code)` and
the `blob_deletions` queue. Existing projects stay active with an empty description.

- The upgrade stops with `cannot upgrade: project codes differ only by letter case`
  when two codes match ignoring case. Rename one of them, then upgrade again.
- The downgrade to `0020_document_single_revision` stops when any project is archived
  or purged (`cannot downgrade: archived or purged projects exist`) or when blobs are
  still queued (`cannot downgrade: blob deletions are still queued`). Restore archived
  projects and let the worker empty the queue first. A purged project keeps its row,
  so after the first purge only a backup restore returns to `0020`.
- Run the worker after the upgrade: it deletes the blobs of purged projects in the
  same loop as ingestion.

## BE024 conversation project migration

Migration `0022_conversation_project` adds `chat_conversations.project_id` (NULL,
foreign key to `projects.id` with `RESTRICT`) and the index
`ix_chat_owner_project_activity` (`owner_user_id`, `project_id`, `updated_at DESC`, `id DESC`).
Existing conversations stay general (`project_id` NULL). It also replaces the unique key
`projects_name_key` with `uq_projects_name_active` (`name` unique where `deleted_at IS NULL`),
so a purged project frees its name; its code stays reserved.

- The downgrade to `0021_project_lifecycle` stops when a conversation belongs to a
  project (`cannot downgrade: project conversations exist`) or when a new project reuses
  the name of a purged one (`cannot downgrade: a purged project shares its name`). Rename
  that project first; project conversations can only be removed by purging their project.
## F027 document formats and size migration

Migration `0024_document_formats_and_size` replaces two check constraints on
`documents`: `ck_documents_mime_type` also accepts `text/csv`, `text/markdown` and the
DOCX, XLSX and PPTX types (`application/vnd.openxmlformats-officedocument.*`), and
`ck_documents_size` allows up to 104 857 600 bytes (100 MiB) instead of 25 MiB. Stored
documents are not changed. Which formats an upload accepts is decided by the
application, not by this migration.

- The downgrade to `0023_drop_audit_events` stops without changing anything when a
  document uses a format added here (`cannot downgrade: documents use formats added in
  0024`) or is larger than 25 MiB (`cannot downgrade: documents larger than 25 MiB exist`).
  An administrator must delete those documents first.
