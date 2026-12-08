from dataclasses import dataclass
from uuid import uuid4

import httpx

from sqlalchemy import select
from sqlalchemy.orm import Session

from ruvie.models import Document, DocumentChunk, DocumentRevision, RevisionIngestionState
from ruvie.services.documents.citation import Citation, CitationBuilder
from ruvie.services.documents.access import DocumentAccessService
from ruvie.services.audit import DocumentRetrievalAuditWriter
from ruvie.services.ai.embedding import EmbeddingUnavailableError


@dataclass(frozen=True)
class AuthorizedScope:
    """Search identity built by the server, not an ACL scope supplied by clients."""
    user_id: str

    @classmethod
    def for_user(cls, user_id: str) -> "AuthorizedScope":
        return cls(user_id)


class PgvectorChunkRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def search(
        self,
        scope: AuthorizedScope,
        query_embedding: list[float],
        *,
        limit: int = 10,
    ) -> list[DocumentChunk]:
        """Apply document access/ready status before ranking 1024-dimensional vectors."""
        if len(query_embedding) != 1024 or limit <= 0:
            raise ValueError("query embedding must have 1024 dimensions and limit must be positive")
        # Filter document access in SQL before similarity ranking or exposing chunk text.
        readable = DocumentAccessService.readable_documents_statement(
            self.session, scope.user_id
        ).with_only_columns(Document.id)
        statement = select(DocumentChunk).join(
            DocumentRevision, DocumentChunk.document_revision_id == DocumentRevision.id
        ).where(
            DocumentChunk.document_id.in_(readable),
            DocumentRevision.ingestion_state == RevisionIngestionState.READY,
        )
        if self.session.get_bind().dialect.name == "postgresql":
            statement = statement.order_by(DocumentChunk.embedding.cosine_distance(query_embedding))
        else:
            # SQLite test fallback is deterministic; production ranking uses pgvector cosine.
            statement = statement.order_by(DocumentChunk.ordinal)
        return list(self.session.scalars(statement.limit(limit)))


@dataclass(frozen=True)
class RetrievalHit:
    """Authorized chunk text and stable citation metadata; never contains a blob URI."""
    chunk_id: str
    document_id: str
    text: str
    citation: Citation


class AuthorizedRetrievalService:
    def __init__(self, session: Session) -> None:
        self.session = session

    def retrieve(
        self,
        user_id: str,
        query_embedding: list[float],
        *,
        limit: int = 10,
    ) -> list[RetrievalHit]:
        """Retrieve allowed chunks, attach citations, commit the audit, and return hits."""
        chunks = PgvectorChunkRepository(self.session).search(
            AuthorizedScope.for_user(user_id), query_embedding, limit=limit
        )
        hits = [self._build_hit(chunk) for chunk in chunks]
        self._append_audit(user_id, hits)
        self.session.commit()
        return hits

    def _build_hit(self, chunk: DocumentChunk) -> RetrievalHit:
        """Build a citation from the authorized chunk and its original document revision."""
        document = self.session.get(Document, chunk.document_id)
        revision = self.session.get(DocumentRevision, chunk.document_revision_id)
        if document is None or revision is None:
            raise RuntimeError("retrieved chunk is missing its document revision")
        citation = CitationBuilder.build(
            document.id, revision.id, chunk.id, chunk.ordinal, chunk.start_offset,
            chunk.end_offset, document.title, revision.content_hash, chunk.software,
            chunk.software_version,
        )
        return RetrievalHit(chunk.id, chunk.document_id, chunk.text, citation)

    def _append_audit(self, user_id: str, hits: list[RetrievalHit]) -> None:
        """Record an allowed result or a denial for no readable matches."""
        if hits:
            document = self.session.get(Document, hits[0].document_id)
            if document is None:
                raise RuntimeError("retrieved chunk is missing its document")
            DocumentRetrievalAuditWriter.append(
                self.session, user_id, document.id, "allow", "authorized results", document.project_id
            )
            return
        DocumentRetrievalAuditWriter.append(
            self.session, user_id, str(uuid4()), "deny", "no authorized results"
        )


class DocumentQueryService:
    """Return only readable hits; the API owns response serialization."""
    def __init__(self, session, embedder):
        self.session, self.embedder = session, embedder

    def retrieve(self, user_id, query, limit):
        """Embed one query using the operation snapshot and enforce document ACLs in SQL."""
        try:
            vector = self.embedder.embed_query(query)
        except (httpx.HTTPError, ValueError):
            raise EmbeddingUnavailableError('embedding_provider_unavailable') from None
        return AuthorizedRetrievalService(self.session).retrieve(user_id, vector, limit=limit)
