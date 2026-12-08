from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import JSONResponse, Response
from sqlalchemy.orm import Session

from ruvie.adapters.blob_storage import BlobStore
from ruvie.adapters.embedding import QueryEmbedder
from ruvie.contracts.documents import RetrievalBody
from ruvie.dependencies import get_authenticated_user_id, get_blob_store, get_query_embedder, get_session
from ruvie.services.documents.content import DocumentContentService, DocumentContentUnavailable
from ruvie.services.documents.retrieval import DocumentQueryService
from ruvie.services.ai.embedding import EmbeddingUnavailableError


router = APIRouter(prefix="/documents", tags=["documents"])

# Sent on every content response, success or error.
_CONTENT_HEADERS = {
    "Cache-Control": "private, no-store",
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": "sandbox",
}


@router.post("/retrieve")
def retrieve_chunks(
    body: RetrievalBody,
    user_id: str = Depends(get_authenticated_user_id),
    session: Session = Depends(get_session),
    embedder: QueryEmbedder = Depends(get_query_embedder),
) -> list[dict[str, object]]:
    """POST /documents/retrieve: {query, limit?} -> readable chunks with citations."""
    if not body.query.strip():
        raise HTTPException(status_code=422, detail="query is required")
    try:
        hits = DocumentQueryService(session, embedder).retrieve(user_id, body.query, body.limit)
    except EmbeddingUnavailableError:
        raise HTTPException(503, detail={'code':'embedding_unavailable'}) from None
    return [
        {"chunk_id": hit.chunk_id, "document_id": hit.document_id, "text": hit.text,
         "citation": hit.citation.to_dict()}
        for hit in hits
    ]


@router.get("/{document_id}/content")
def get_document_content(
    document_id: str,
    download: bool = Query(False),
    user_id: str = Depends(get_authenticated_user_id),
    session: Session = Depends(get_session),
    blob_store: BlobStore = Depends(get_blob_store),
) -> Response:
    """GET one readable document's file; ``?download=1`` returns it as an attachment.

    Missing and unreadable documents give the same 404; the storage URI is never sent.
    """
    try:
        content = DocumentContentService(session, blob_store).read(user_id, document_id, download=download)
    except DocumentContentUnavailable:
        return JSONResponse(status_code=503, content={"detail": {"code": "service_unavailable"}},
                            headers=_CONTENT_HEADERS)
    if content is None:
        return JSONResponse(status_code=404, content={"detail": {"code": "document_not_found"}},
                            headers=_CONTENT_HEADERS)
    media_type = "text/plain; charset=utf-8" if content.mime_type == "text/plain" else content.mime_type
    disposition = "attachment" if download else "inline"
    headers = {**_CONTENT_HEADERS,
               "Content-Disposition": f"{disposition}; filename*=UTF-8''{quote(content.filename, safe='')}"}
    return Response(content=content.content, media_type=media_type, headers=headers)
