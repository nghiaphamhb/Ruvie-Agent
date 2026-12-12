"""Document HTTP boundary: library list, processing status and file content.

Two routers, two error tables: ``router`` (content) uses the default ``SafeRoute``;
``library_router`` (list, status) uses ``DocumentLibraryRoute``, shared with the admin upload routes.
"""
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import JSONResponse, Response
from sqlalchemy.orm import Session

from ruvie.adapters.blob_storage import BlobStore
from ruvie.api.errors import SafeRoute
from ruvie.contracts.documents import (
    DocumentSummary,
    DocumentProcessingStatus,
    CompanyDocumentUploader,
    LibraryDocument,
    LibraryDocumentsPage,
    LibraryProject,
    LibraryRef,
)
from ruvie.dependencies import get_authenticated_user_id, get_blob_store, get_session
from ruvie.services.accounts import AdminRequired, AuthenticationRequired
from ruvie.services.documents.content import DocumentContentService, DocumentContentUnavailable
from ruvie.services.documents.formats import OFFICE_MIME_TYPES
from ruvie.services.documents.deletion import DocumentNotFoundError
from ruvie.services.documents.library import (
    MAX_PAGE_SIZE,
    CompanyDocumentListService,
    LibraryRequestError,
    LibraryDocumentListService,
    LibraryProjectNotFound,
)
from ruvie.services.documents.library_view import DocumentView, LibraryDocumentView
from ruvie.services.documents.upload import DocumentUploadError, ProjectArchivedError, ProjectNotFoundError


class DocumentLibraryRoute(SafeRoute):
    """Library list, status, upload and deletion: safe ``{detail: {code}}`` bodies, no caching."""

    origin_code = "origin_not_allowed"
    errors = (
        (AuthenticationRequired, 401, "authentication_required"),
        (AdminRequired, 403, "admin_required"),
        ((DocumentUploadError, LibraryRequestError), 422, lambda error, request: error.code),
        # Missing, purged and not-open projects look the same.
        (LibraryProjectNotFound, 404, "project_not_found"),
        # Upload target: missing or purged project, or an archived one.
        (ProjectNotFoundError, 404, "project_not_found"),
        (ProjectArchivedError, 409, "project_archived"),
        (DocumentNotFoundError, 404, "document_not_found"),
    )

    def fallback(self, request):
        # No SQL, path or provider text may leave this boundary.
        if request.method == "GET":
            return 503, "service_unavailable"
        return (500, "document_delete_failed") if request.method == "DELETE" else (500, "upload_failed")


# Content: validation and unexpected failures answer with a code only.
router = APIRouter(prefix="/documents", tags=["documents"], route_class=SafeRoute)
library_router = APIRouter(tags=["documents"], route_class=DocumentLibraryRoute)

_CONTENT_HEADERS = {
    "Cache-Control": "private, no-store",
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": "sandbox",
}


@router.get("/{document_id}/content")
def get_document_content(
    document_id: str,
    download: bool = Query(False),
    user_id: str = Depends(get_authenticated_user_id),
    session: Session = Depends(get_session),
    blob_store: BlobStore = Depends(get_blob_store),
) -> Response:
    """GET one readable document's file; ``?download=1`` returns it as an attachment.

    DOCX, XLSX and PPTX are always attachments; TXT, CSV and Markdown are sent as
    ``text/plain``. Missing and unreadable documents give the same 404; the storage URI is never sent.
    """
    try:
        content = DocumentContentService(session, blob_store).read(user_id, document_id)
    except DocumentContentUnavailable:
        return JSONResponse(status_code=503, content={"detail": {"code": "service_unavailable"}},
                            headers=_CONTENT_HEADERS)
    if content is None:
        return JSONResponse(status_code=404, content={"detail": {"code": "document_not_found"}},
                            headers=_CONTENT_HEADERS)
    # Text of any kind is shown as plain text; browsers cannot show Office files inline.
    media_type = "text/plain; charset=utf-8" if content.mime_type.startswith("text/") else content.mime_type
    disposition = "attachment" if download or content.mime_type in OFFICE_MIME_TYPES else "inline"
    headers = {**_CONTENT_HEADERS,
               "Content-Disposition": f"{disposition}; filename*=UTF-8''{quote(content.filename, safe='')}"}
    return Response(content=content.content, media_type=media_type, headers=headers)


def to_document_summary(view: DocumentView) -> DocumentSummary:
    """Serialize the service view to the public contract."""
    uploader = None
    if view.uploader_id is not None:
        uploader = CompanyDocumentUploader(id=view.uploader_id, display_name=view.uploader_display_name or "")
    return DocumentSummary(
        document_id=view.document_id,
        title=view.title,
        original_filename=view.original_filename,
        mime_type=view.mime_type,
        size_bytes=view.size_bytes,
        status=view.status,
        uploaded_at=view.uploaded_at,
        uploader=uploader,
        error_code=view.error_code,
    )


def to_library_document(view: LibraryDocumentView) -> LibraryDocument:
    """Serialize a library view to the public contract."""
    project = None
    if view.project is not None:
        project = LibraryProject(id=view.project.id, code=view.project.code,
                                 name=view.project.name, archived=view.project.archived)
    return LibraryDocument(
        **to_document_summary(view.document).model_dump(),
        library=LibraryRef(type=view.library_type, project=project),
    )


@library_router.get("/documents", response_model=LibraryDocumentsPage)
def list_library_documents(
    library: str = Query("all"),
    project_id: str | None = Query(None),
    query: str | None = Query(None),
    status: str | None = Query(None),
    cursor: str | None = Query(None),
    limit: int = Query(MAX_PAGE_SIZE),
    user_id: str = Depends(get_authenticated_user_id),
    session: Session = Depends(get_session),
) -> LibraryDocumentsPage:
    """GET /documents?library=all|company|project&project_id=&query=&status=&cursor=&limit=.

    Returns readable documents newest first, each with its library. ``library=project``
    needs ``project_id``; a project the user may not open gives 404 ``project_not_found``.
    """
    page = LibraryDocumentListService(session).list(
        user_id, library=library, project_id=project_id, query=query, status=status,
        cursor=cursor, limit=limit,
    )
    return LibraryDocumentsPage(
        items=[to_library_document(view) for view in page.items], next_cursor=page.next_cursor
    )


@library_router.get("/documents/{document_id}/status", response_model=DocumentProcessingStatus)
def get_company_document_status(
    document_id: str,
    user_id: str = Depends(get_authenticated_user_id),
    session: Session = Depends(get_session),
) -> DocumentProcessingStatus:
    """GET one readable document's state (company or project); 404 when missing or unreadable."""
    view = CompanyDocumentListService(session).get(user_id, document_id)
    if view is None:
        raise HTTPException(status_code=404, detail={"code": "document_not_found"})
    return DocumentProcessingStatus(
        document_id=view.document_id, status=view.status, error_code=view.error_code
    )
