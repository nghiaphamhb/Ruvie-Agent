"""Build complete document rows for tests that do not exercise the upload service."""
from sqlalchemy import select
from sqlalchemy.orm import Session

from ruvie.models import Document, DocumentChunk, IngestionJob, IngestionJobState

EMBEDDING_MODEL_ID = "baai/bge-m3"


def make_document(id: str, project_id: str | None = None, title: str = "Guide", **fields) -> Document:
    """Return a document with valid file columns; ``scope`` follows ``project_id`` unless given.

    Args:
        id: Document ID.
        project_id: Project of a ``project`` document; ``None`` makes a company document.
        title: Display title.
        **fields: Column overrides such as ``mime_type`` or ``uploaded_by_user_id``.
    """
    values = dict(
        scope="project" if project_id is not None else "company",
        original_filename=f"{id}.txt",
        mime_type="text/plain",
        size_bytes=5,
        content_hash="a" * 64,
        blob_uri=f"file:///private/{id}.txt",
        embedding_model_id=EMBEDDING_MODEL_ID,
    )
    values.update(fields)
    return Document(id=id, project_id=project_id, title=title, **values)


def add_job(session: Session, document_id: str, state: IngestionJobState = IngestionJobState.READY,
            **fields) -> IngestionJob:
    """Add the ingestion job of one document, ready by default."""
    job = IngestionJob(id=f"job-{document_id}", document_id=document_id, state=state, **fields)
    session.add(job)
    return job


def add_chunk(session: Session, document_id: str, *, chunk_id: str | None = None, ordinal: int = 0,
              text: str = "guide", vector: list[float] | None = None, **fields) -> DocumentChunk:
    """Add one chunk of a document with a constant 1024-dimension vector by default."""
    chunk = DocumentChunk(
        id=chunk_id or f"chunk-{document_id}", document_id=document_id, ordinal=ordinal, text=text,
        start_offset=0, end_offset=len(text), embedding=vector or [0.1] * 1024, **fields,
    )
    session.add(chunk)
    return chunk


def seed_ready_chunks(session: Session) -> None:
    """Give every document without a job a ready job and one searchable chunk."""
    with_job = set(session.scalars(select(IngestionJob.document_id)))
    documents = [document for document in session.scalars(select(Document)) if document.id not in with_job]
    for document in documents:
        add_job(session, document.id)
        add_chunk(session, document.id)
    session.commit()
