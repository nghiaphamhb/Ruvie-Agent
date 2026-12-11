from contextlib import asynccontextmanager
from fastapi import FastAPI

from ruvie.adapters.blob_storage import DEFAULT_BLOB_ROOT, LocalBlobStore
from ruvie.api.conversations import router as conversations_router
from ruvie.api.chat import router as chat_router
from ruvie.api.auth import router as auth_router
from ruvie.api.admin import router as admin_router
from ruvie.api.admin_projects import router as admin_projects_router
from ruvie.api.documents import router as document_router
from ruvie.api.library_documents import router as library_documents_router
from ruvie.api.projects import router as projects_router
from ruvie.api.llm import router as llm_router
from ruvie.api.embedding import router as embedding_router
from ruvie.config import load_settings
from ruvie.database import create_database_engine, create_session_factory


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Create shared database resources at startup and release them on shutdown."""
    settings = load_settings()
    engine = create_database_engine(settings.database_url)
    try:
        app.state.settings = settings
        app.state.engine = engine
        # Provider adapters own guarded clients for each immutable operation snapshot.
        app.state.session_factory = create_session_factory(engine)
        app.state.blob_store = LocalBlobStore(DEFAULT_BLOB_ROOT)
        app.state.query_embedder = None  # Resolve PostgreSQL settings for each operation.
        yield
    finally:
        engine.dispose()


app = FastAPI(title="Ruvie Agent", lifespan=lifespan)
app.include_router(chat_router)
app.include_router(conversations_router)
app.include_router(auth_router)
app.include_router(admin_router)
app.include_router(admin_projects_router)
app.include_router(document_router)
app.include_router(library_documents_router)
app.include_router(projects_router)
app.include_router(llm_router)
app.include_router(embedding_router)


@app.get("/health")
@app.get("/ready")
def service_status() -> dict[str, str]:
    """GET /health or /ready returns {"status": "ok"}; this is not a DB probe."""
    return {"status": "ok"}
