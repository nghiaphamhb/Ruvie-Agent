"""End-to-end F005 coverage using disposable PostgreSQL and local fake providers."""

import atexit
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from uuid import uuid4
import unittest
from unittest.mock import patch

import httpx
import psycopg
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session


ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
sys.path.insert(0, str(BACKEND))

from ruvie.config import (
    EmbeddingProfile,
    EmbeddingProviderSettings,
    LlmProviderSettings,
    Settings,
)
from ruvie.models import Document, DocumentChunk, IngestionJob, Membership, Project, User
from ruvie.services.documents.ingestion import DocumentIngestionWorker
from ruvie.services.documents.upload import DocumentUploadService, DocumentUploadRequest, UploadTarget
from ruvie.services.auth import hash_password
from ruvie.models import OrganizationLlmSettings, OrganizationEmbeddingSettings
from ruvie.services.ai.secrets import LlmSecretStore
from ruvie.services.ai.embedding import EmbeddingConnectionService
from cryptography.fernet import Fernet


POSTGRES_IMAGE = "pgvector/pgvector:0.8.6-pg16-bookworm"
POSTGRES_USER = "f005_test"
POSTGRES_PASSWORD = "f005_test_only_password"
TEST_PASSWORD = "f005-test-password"
ORIGIN = "https://f005.test"
MIGRATION_ENV = {
    "EMBEDDING_MODEL_ID": "fake-embedding-model",
    "EMBEDDING_DIMENSION": "1024",
    "EMBEDDING_DISTANCE_METRIC": "cosine",
}


class _SharedPostgres:
    """Hold the process-wide disposable container and its migrated template database."""

    lock = threading.RLock()
    docker = ""
    container_id = ""
    port = 0
    template = ""


def _admin_connection(port: int) -> psycopg.Connection:
    """Open an autocommit connection to the maintenance database of the test container."""
    return psycopg.connect(
        host="127.0.0.1", port=port, dbname=POSTGRES_USER,
        user=POSTGRES_USER, password=POSTGRES_PASSWORD, autocommit=True,
    )


def _remove_shared_postgres() -> None:
    """Force-remove the shared container and forget its state.

    Registered with ``atexit``; the container is disposable, so it is killed
    without Docker's stop grace period.
    """
    with _SharedPostgres.lock:
        if _SharedPostgres.container_id and _SharedPostgres.docker:
            subprocess.run(
                [_SharedPostgres.docker, "rm", "--force", _SharedPostgres.container_id],
                capture_output=True, timeout=30,
            )
        _SharedPostgres.container_id = ""
        _SharedPostgres.port = 0
        _SharedPostgres.template = ""


def shared_postgres() -> tuple[str, str, int]:
    """Return the disposable pgvector container shared by this test process.

    The container is started on first use and force-removed when the process
    exits. Tests isolate themselves with one database each, never by container.

    The data directory is a tmpfs and durability is turned off (``fsync``,
    ``synchronous_commit``, ``full_page_writes``). The container is disposable,
    so losing data on a crash is acceptable; with durability on, Docker Desktop
    makes each per-test ``CREATE``/``DROP DATABASE`` take about a second.

    Returns:
        The Docker executable, the container ID and the mapped host port.

    Raises:
        unittest.SkipTest: Docker is not installed.
        RuntimeError: The container could not start or did not accept connections.
    """
    with _SharedPostgres.lock:
        if _SharedPostgres.container_id:
            return _SharedPostgres.docker, _SharedPostgres.container_id, _SharedPostgres.port
        docker = shutil.which("docker")
        if docker is None:
            raise unittest.SkipTest("Docker is required for the disposable PostgreSQL E2E test")
        name = f"ruvie-f005-007-{uuid4().hex[:10]}"
        started = subprocess.run(
            [docker, "run", "--detach", "--rm", "--name", name,
             "--publish", "127.0.0.1::5432",
             "--tmpfs", "/var/lib/postgresql/data:rw",
             "--env", f"POSTGRES_USER={POSTGRES_USER}",
             "--env", f"POSTGRES_PASSWORD={POSTGRES_PASSWORD}",
             "--env", f"POSTGRES_DB={POSTGRES_USER}", POSTGRES_IMAGE,
             "-c", "fsync=off", "-c", "synchronous_commit=off", "-c", "full_page_writes=off"],
            capture_output=True, text=True, timeout=90,
        )
        if started.returncode != 0:
            raise RuntimeError(f"Could not start disposable pgvector container: {started.stderr.strip()}")
        _SharedPostgres.docker = docker
        _SharedPostgres.container_id = started.stdout.strip()
        atexit.register(_remove_shared_postgres)
        mapped = subprocess.run(
            [docker, "port", _SharedPostgres.container_id, "5432/tcp"],
            capture_output=True, text=True, check=True, timeout=10,
        ).stdout.strip().splitlines()[0]
        _SharedPostgres.port = int(mapped.rsplit(":", 1)[1])
        deadline = time.monotonic() + 45
        while time.monotonic() < deadline:
            try:
                with _admin_connection(_SharedPostgres.port):
                    return docker, _SharedPostgres.container_id, _SharedPostgres.port
            except psycopg.OperationalError:
                time.sleep(0.5)
        _remove_shared_postgres()
        raise RuntimeError("Disposable PostgreSQL did not become ready within 45 seconds")


def _migrated_template(port: int) -> str:
    """Return a template database migrated once from empty to Alembic head.

    Connections to the template are disabled after migration so that
    ``CREATE DATABASE ... TEMPLATE`` can always copy it.
    """
    with _SharedPostgres.lock:
        if _SharedPostgres.template:
            return _SharedPostgres.template
        name = f"template_{uuid4().hex[:12]}"
        with _admin_connection(port) as admin:
            admin.execute(f'CREATE DATABASE "{name}"')
        try:
            url = (f"postgresql+psycopg://{POSTGRES_USER}:{POSTGRES_PASSWORD}"
                   f"@127.0.0.1:{port}/{name}")
            # Existing revision IDs exceed Alembic's default VARCHAR(32) bookkeeping column.
            with psycopg.connect(
                host="127.0.0.1", port=port, dbname=name,
                user=POSTGRES_USER, password=POSTGRES_PASSWORD,
            ) as connection:
                connection.execute(
                    "CREATE TABLE alembic_version (version_num VARCHAR(128) NOT NULL PRIMARY KEY)"
                )
            with patch.dict(os.environ, {**MIGRATION_ENV, "DATABASE_URL": url}):
                command.upgrade(Config(str(BACKEND / "alembic.ini")), "head")
            with _admin_connection(port) as admin:
                admin.execute(f'ALTER DATABASE "{name}" WITH ALLOW_CONNECTIONS false')
        except BaseException:
            with _admin_connection(port) as admin:
                admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
            raise
        _SharedPostgres.template = name
        return name


def create_migrated_database(prefix: str = "e2e") -> str:
    """Create an isolated database already at Alembic head in the shared container.

    The schema is copied from a template migrated once per process, which is
    equivalent to migrating an empty database but much faster. Tests that
    exercise migrations still run Alembic against their own copy. ``FILE_COPY``
    is faster than the default ``WAL_LOG`` strategy for this small template on
    the tmpfs, durability-off container.

    Args:
        prefix: Leading part of the generated database name.

    Returns:
        The new database name; the caller drops it when the test ends.
    """
    _, _, port = shared_postgres()
    template = _migrated_template(port)
    name = f"{prefix}_{uuid4().hex[:12]}"
    with _admin_connection(port) as admin:
        admin.execute(f'CREATE DATABASE "{name}" TEMPLATE "{template}" STRATEGY FILE_COPY')
    return name


class FakeProviderState:
    def __init__(self) -> None:
        self.embedding_status = 200
        self.llm_status = 200
        self.models_status = 200
        self.models = [{"id": "a", "name": "A"}, {"id": "b", "name": "B"}]
        self.model_headers = []
        self.embedding_inputs: list[object] = []
        self.prompts: list[object] = []
        self.chat_requests: list[tuple[dict, dict]] = []


class FakeProviderHandler(BaseHTTPRequestHandler):
    state: FakeProviderState

    def do_GET(self) -> None:
        if self.path == "/models":
            self.state.model_headers.append(dict(self.headers))
            self._json(self.state.models_status, {"data": self.state.models, "error": "private-provider-error"})
            return
        self._json(404, {"error": "not found"})

    def do_POST(self) -> None:
        size = int(self.headers.get("Content-Length", "0"))
        body = json.loads(self.rfile.read(size))
        if self.path == "/embeddings":
            self.state.embedding_inputs.append(body.get("input"))
            if self.state.embedding_status != 200:
                self._json(self.state.embedding_status, {"error": {"message": "fake provider failure"}})
                return
            inputs = body["input"]
            count = len(inputs) if isinstance(inputs, list) else 1
            self._json(200, {
                "data": [
                    {"object": "embedding", "index": index, "embedding": [1.0] + [0.0] * 1023}
                    for index in range(count)
                ]
            })
            return

        if self.path == "/chat/completions":
            self.state.prompts.append(body["messages"])
            self.state.chat_requests.append((body, dict(self.headers)))
            if self.state.llm_status != 200:
                self._json(self.state.llm_status, {"error": {"message": "fake provider failure"}})
                return
            payload = json.dumps({"choices": [{"delta": {"content": "Answer from Alpha's guide."}}]})
            data = f"data: {payload}\n\ndata: [DONE]\n\n".encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return

        self._json(404, {"error": "not found"})

    def _json(self, status: int, payload: dict[str, object]) -> None:
        data = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, _format: str, *_args: object) -> None:
        return


class F005007EndToEndTests(unittest.TestCase):
    container_id: str
    postgres_port: int

    @classmethod
    def setUpClass(cls) -> None:
        """Attach the class to the process-wide disposable PostgreSQL container."""
        cls.docker, cls.container_id, cls.postgres_port = shared_postgres()

    @classmethod
    def tearDownClass(cls) -> None:
        """Keep the shared container for later classes; it is removed at process exit."""

    @classmethod
    def _stop_container(cls) -> None:
        """Force-remove the shared container now; the next use starts a new one."""
        _remove_shared_postgres()
        cls.container_id = ""

    def setUp(self) -> None:
        self.database = create_migrated_database("e2e")
        self.database_url = (
            f"postgresql+psycopg://{POSTGRES_USER}:{POSTGRES_PASSWORD}"
            f"@127.0.0.1:{self.postgres_port}/{self.database}"
        )

        self.provider_state = FakeProviderState()
        FakeProviderHandler.state = self.provider_state
        self.provider = ThreadingHTTPServer(("127.0.0.1", 0), FakeProviderHandler)
        self.provider_thread = threading.Thread(target=self.provider.serve_forever, daemon=True)
        self.provider_thread.start()
        provider_url = f"http://127.0.0.1:{self.provider.server_port}"
        self.settings = Settings(
            database_url=self.database_url,
            embedding_profile=EmbeddingProfile("baai/bge-m3", 1024, "cosine"),
            embedding_provider=EmbeddingProviderSettings(provider_url, "e2e-embedding-key"),
            llm=LlmProviderSettings(provider_url, "fake-chat-model", "e2e-llm-key"),
            auth_allowed_origins=(ORIGIN,),
            llm_allowed_local_origins=(provider_url,),
            llm_settings_encryption_key=Fernet.generate_key().decode(),
        )
        self.blob_directory = TemporaryDirectory()

        from ruvie import main

        self.load_settings_patch = patch("ruvie.main.load_settings", return_value=self.settings)
        self.blob_root_patch = patch("ruvie.main.DEFAULT_BLOB_ROOT", Path(self.blob_directory.name))
        self.load_settings_patch.start()
        self.blob_root_patch.start()
        self.local_provider_proxy_patch = patch.dict(
            os.environ,
            {"NO_PROXY": "127.0.0.1,localhost", "no_proxy": "127.0.0.1,localhost"},
        )
        self.local_provider_proxy_patch.start()
        self.client = TestClient(main.app, base_url=ORIGIN)
        self.client.__enter__()
        self._seed_accounts()

    def tearDown(self) -> None:
        self.client.__exit__(None, None, None)
        self.local_provider_proxy_patch.stop()
        self.load_settings_patch.stop()
        self.blob_root_patch.stop()
        self.blob_directory.cleanup()
        self.provider.shutdown()
        self.provider.server_close()
        self.provider_thread.join(timeout=5)
        admin = psycopg.connect(
            host="127.0.0.1", port=self.postgres_port, dbname=POSTGRES_USER,
            user=POSTGRES_USER, password=POSTGRES_PASSWORD, autocommit=True,
        )
        with admin.cursor() as cursor:
            cursor.execute(f'DROP DATABASE "{self.database}" WITH (FORCE)')
        admin.close()

    def test_user_llm_preferences_persist_and_enforce_account_constraints(self):
        from sqlalchemy.exc import IntegrityError
        from ruvie.models import UserLlmSettings
        factory = self.client.app.state.session_factory
        with factory() as db:
            db.add_all([UserLlmSettings(user_id="alpha", selected_model_id="a"),
                        UserLlmSettings(user_id="beta", selected_model_id="b")])
            db.commit()
            db.get(UserLlmSettings,"alpha").selected_model_id="b"
            db.commit()
        for actor in ("alpha","missing-user"):
            with factory() as db:
                db.add(UserLlmSettings(user_id=actor))
                with self.assertRaises(IntegrityError):
                    db.commit()
        with factory() as db:
            self.assertEqual(db.get(UserLlmSettings,"alpha").selected_model_id,"b")
            self.assertEqual(db.get(UserLlmSettings,"beta").selected_model_id,"b")
            self.assertFalse(hasattr(db.get(UserLlmSettings,"alpha"),"api_key"))

    def test_organization_api_shares_provider_but_preserves_preferences_on_errors(self):
        from ruvie.models import UserLlmSettings
        from sqlalchemy.exc import SQLAlchemyError
        with self.client.app.state.session_factory() as db:
            db.get(User,"alpha").system_role="admin"
            db.commit()
        alpha_csrf, alpha_token = self._login("alpha@example.test")
        alpha = {"Origin":ORIGIN,"X-CSRF-Token":alpha_csrf,"Cookie":"ruvie_session="+alpha_token}
        beta_csrf, beta_token = self._login("beta@example.test")
        beta = {"Origin":ORIGIN,"X-CSRF-Token":beta_csrf,"Cookie":"ruvie_session="+beta_token}
        body = dict(network={'mode':'direct','proxy_url':None}, base_url=self.settings.llm.base_url,key_action="replace",api_key="organization-key",
                    expected_version=1,allowed_model_ids=["a","b"],default_model_id="a")
        self.assertEqual(self.client.put("/admin/llm/connection",headers=beta,json=body).status_code,403)
        applied=self.client.put("/admin/llm/connection",headers=alpha,json=body)
        self.assertEqual(applied.status_code,200,applied.text)
        self.assertNotIn("organization-key",applied.text)
        self.assertEqual(self.client.patch("/llm/connection/model",headers=alpha,json={"model_id":"b"}).status_code,200)
        for headers in (alpha,beta):
            answer=self.client.post("/chat",headers=headers,json={"request_id": str(uuid4()), "message":"Question"})
            self.assertIn("event: completed",answer.text)
        self.assertEqual([body["model"] for body,_ in self.provider_state.chat_requests],["b","a"])
        self.assertEqual([headers.get("Authorization") for _,headers in self.provider_state.chat_requests],
                         ["Bearer organization-key","Bearer organization-key"])
        self.provider_state.models=[{"id":"a"}]
        before=len(self.provider_state.embedding_inputs)
        self.assertEqual(self.client.post("/chat",headers=alpha,json={"request_id": str(uuid4()), "message":"Question"}).status_code,422)
        self.assertEqual(len(self.provider_state.embedding_inputs),before)
        body.update(expected_version=2,allowed_model_ids=["a"])
        self.provider_state.models_status=401
        failed=self.client.put("/admin/llm/connection",headers=alpha,json=body)
        self.assertEqual(failed.status_code,502)
        self.assertNotIn("private-provider-error",failed.text)
        self.provider_state.models_status=200
        with patch("sqlalchemy.orm.Session.commit",side_effect=SQLAlchemyError("private-db-error")):
            self.assertEqual(self.client.put("/admin/llm/connection",headers=alpha,json=body).status_code,503)
        with self.client.app.state.session_factory() as db:
            self.assertEqual(db.get(OrganizationLlmSettings,1).version,2)
            self.assertEqual(db.get(UserLlmSettings,"alpha").selected_model_id,"b")
        self.assertEqual(self.client.delete("/llm/connection",headers=alpha).status_code,410)
        self.assertEqual(self.client.put("/llm/connection",headers=beta,json=body).status_code,403)

    def _seed_accounts(self) -> None:
        with self.client.app.state.session_factory() as session:
            session.add_all((
                User(id="alpha", email="alpha@example.test", display_name="Alpha", password_hash=hash_password(TEST_PASSWORD)),
                User(id="beta", email="beta@example.test", display_name="Beta", password_hash=hash_password(TEST_PASSWORD)),
                Project(id="project-alpha", code="alpha", name="Alpha project"),
                Project(id="project-beta", code="beta", name="Beta project"),
            ))
            session.commit()
            session.add_all((
                Membership(id="membership-alpha", user_id="alpha", project_id="project-alpha"),
                Membership(id="membership-beta", user_id="beta", project_id="project-beta"),
            ))
            session.commit()

        with self.client.app.state.session_factory() as db:
            embedding=db.get(OrganizationEmbeddingSettings,1)
            embedding.version=1
            embedding.base_url=self.settings.embedding_provider.base_url
            embedding.api_key_ciphertext=LlmSecretStore(self.settings.llm_settings_encryption_key).encrypt('e2e-embedding-key')
            embedding.model_id='baai/bge-m3'
            embedding.dimension=1024
            embedding.distance_metric='cosine'
            org=db.get(OrganizationLlmSettings,1)
            org.version=1
            org.base_url=self.settings.llm.base_url
            org.api_key_ciphertext=LlmSecretStore(self.settings.llm_settings_encryption_key).encrypt("e2e-llm-key")
            org.allowed_model_ids=["a","b"]
            org.default_model_id="a"
            db.commit()

    def _login(self, email: str) -> tuple[str, str]:
        response = self.client.post(
            "/auth/login", json={"email": email, "password": TEST_PASSWORD}, headers={"Origin": ORIGIN}
        )
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["csrf_token"], self.client.cookies.get("ruvie_session")

    def _use_session(self, token: str) -> None:
        self.client.cookies.set("ruvie_session", token, domain="f005.test", path="/")

    def _upload(self, csrf_token: str, project_id: str, title: str, content: bytes):
        """Seed a project upload through the service, then restore the reader's role.

        Temporarily grant the fixture actor admin rights only during data setup.
        Preserve existing callers' receipt fields without calling a removed route.

        Args:
            csrf_token: Compatibility parameter retained for existing fixture callers.
            project_id: Existing project that receives the new document.
            title: Display title to pass to the upload service.
            content: Immutable source bytes to store for ingestion.

        Returns:
            A test-only response containing document and job identifiers.
        """
        del csrf_token
        actor_id = self.client.get("/auth/session").json()["user"]["id"]
        with self.client.app.state.session_factory() as session:
            actor = session.get(User, actor_id)
            original_role = actor.system_role
            actor.system_role = "admin"
            session.commit()
            try:
                view = DocumentUploadService(
                    session, self.client.app.state.blob_store, self.settings.embedding_profile,
                ).upload(DocumentUploadRequest(
                    actor_id, UploadTarget.project(project_id), str(uuid4()), title, "guide.txt", content,
                ))
                job = session.scalar(select(IngestionJob).where(IngestionJob.document_id == view.document_id))
                receipt = {"document_id": view.document_id, "job_id": job.id, "status": view.status}
            finally:
                session.rollback()
                session.get(User, actor_id).system_role = original_role
                session.commit()
        return httpx.Response(202, json=receipt)

    def _run_worker_once(self) -> str | None:
        factory = self.client.app.state.session_factory
        with factory() as session:
            return DocumentIngestionWorker(
                session,
                self.client.app.state.blob_store,
                EmbeddingConnectionService(session,self.settings).resolve_embedder(),
                self.settings.embedding_profile,
                session_factory=factory,
            ).run_next()

    def test_login_upload_worker_and_chat_return_only_alphas_citation(self) -> None:
        alpha_csrf, alpha_token = self._login("alpha@example.test")
        alpha_upload = self._upload(
            alpha_csrf, "project-alpha", "Alpha guide", b"ALPHA_PRIVATE_GUIDE: install from the Alpha portal."
        )
        beta_csrf, beta_token = self._login("beta@example.test")
        beta_upload = self._upload(
            beta_csrf, "project-beta", "Beta guide", b"BETA_PRIVATE_GUIDE: confidential Beta instructions."
        )
        self.assertEqual(alpha_upload.status_code, 202, alpha_upload.text)
        self.assertEqual(beta_upload.status_code, 202, beta_upload.text)
        alpha_document_id = alpha_upload.json()["document_id"]
        beta_document_id = beta_upload.json()["document_id"]

        self.assertEqual(
            {self._run_worker_once(), self._run_worker_once()},
            {alpha_upload.json()["job_id"], beta_upload.json()["job_id"]},
        )
        self._use_session(alpha_token)
        with self.client.app.state.session_factory() as session:
            alpha_job = session.get(IngestionJob, alpha_upload.json()["job_id"])
            diagnostic = (alpha_job.state.value, alpha_job.error_code, alpha_job.attempt_count)
            self.assertEqual(alpha_job.state.value, "ready", (diagnostic, self.provider_state.embedding_inputs))
            beta_job = session.get(IngestionJob, beta_upload.json()["job_id"])
            self.assertEqual(beta_job.state.value, "ready")

        # BE024-010: project documents are used only in a conversation of that project.
        from ruvie.models.chat import ChatConversation
        conversation_id = str(uuid4())
        with self.client.app.state.session_factory() as session:
            session.add(ChatConversation(id=conversation_id, owner_user_id="alpha", title="Chat",
                                         project_id="project-alpha"))
            session.commit()
        response = self.client.post("/chat", headers={"Origin": ORIGIN, "X-CSRF-Token": alpha_csrf}, json={
            "request_id": str(uuid4()), "message": "Where do I install the plugin?",
            "conversation_id": conversation_id})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn("event: citations", response.text)
        self.assertIn("event: completed", response.text)
        self.assertNotIn("BETA_PRIVATE_GUIDE", response.text)

        alpha_document_id = alpha_upload.json()["document_id"]
        beta_document_id = beta_upload.json()["document_id"]
        self.assertIn(alpha_document_id, response.text)
        self.assertNotIn(beta_document_id, response.text)
        self.assertNotIn("revision_id", response.text)
        alpha_prompt = str(self.provider_state.prompts[-1])
        self.assertIn("ALPHA_PRIVATE_GUIDE", alpha_prompt)
        self.assertNotIn("BETA_PRIVATE_GUIDE", alpha_prompt)
        self.assertEqual(self.client.get("/auth/session").status_code, 200)
        retrieved = self.client.post("/documents/retrieve", json={"query": "Where do I install the plugin?"})
        self.assertEqual(retrieved.status_code, 200, retrieved.text)
        self.assertIn(alpha_document_id, retrieved.text)
        self.assertNotIn(beta_document_id, retrieved.text)
        self.assertNotIn("BETA_PRIVATE_GUIDE", retrieved.text)

        with self.client.app.state.session_factory() as session:
            alpha_document = session.get(Document, alpha_document_id)
            alpha_chunk = session.scalar(select(DocumentChunk).where(DocumentChunk.document_id == alpha_document_id))
            self.assertIn(alpha_chunk.id, response.text)
            self.assertIn(alpha_document.content_hash, response.text)
            self.assertIsNotNone(session.get(IngestionJob, alpha_upload.json()["job_id"]))

    def test_chat_hides_llm_http_failure_and_preserves_provider_credentials(self) -> None:
        csrf, _token = self._login("alpha@example.test")
        uploaded = self._upload(csrf, "project-alpha", "Alpha guide", b"ALPHA_PRIVATE_GUIDE")
        self.assertEqual(uploaded.status_code, 202, uploaded.text)
        self._run_worker_once()
        self.provider_state.llm_status = 503

        response = self.client.post("/chat", headers={"Origin": ORIGIN, "X-CSRF-Token": csrf}, json={"request_id": str(uuid4()), "message": "What is in the guide?"})

        self.assertEqual(response.status_code, 200)
        self.assertIn('"code":"provider_unavailable"', response.text)
        self.assertNotIn("fake provider failure", response.text)
        self.assertNotIn("e2e-llm-key", response.text)
        self.assertNotIn("ALPHA_PRIVATE_GUIDE", response.text)

    def test_worker_provider_http_failure_is_recorded_as_safe_retryable_status(self) -> None:
        csrf, _token = self._login("alpha@example.test")
        uploaded = self._upload(csrf, "project-alpha", "Alpha guide", b"ALPHA_PRIVATE_GUIDE")
        self.assertEqual(uploaded.status_code, 202, uploaded.text)
        self.provider_state.embedding_status = 503

        self.assertEqual(self._run_worker_once(), uploaded.json()["job_id"])
        with self.client.app.state.session_factory() as session:
            job = session.get(IngestionJob, uploaded.json()["job_id"])
            self.assertEqual(job.state.value, "pending")
            self.assertEqual(job.error_code, "provider_unavailable")
            self.assertEqual(job.attempt_count, 1)


if __name__ == "__main__":
    unittest.main()
