"""Company document library HTTP boundary; upload rules live in the service."""
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from sqlalchemy.orm import Session
from starlette.datastructures import UploadFile

from ruvie.adapters.blob_storage import BlobStore
from ruvie.api.security import check_origin, verify_csrf
from ruvie.config import Settings
from ruvie.contracts.documents import (
    CompanyDocument,
    CompanyDocumentProcessingStatus,
    CompanyDocumentsPage,
    CompanyDocumentUploader,
    CompanyDocumentUploadReceipt,
)
from ruvie.services.documents.company_library import (
    MAX_PAGE_SIZE,
    CompanyDocumentListService,
    CompanyLibraryRequestError,
)
from ruvie.dependencies import get_authenticated_user_id, get_blob_store, get_session, get_settings
from ruvie.services.accounts import AdminAccountService, AdminRequired, AuthenticationRequired
from ruvie.services.documents.library_view import CompanyDocumentView
from ruvie.services.documents.upload import (
    MAX_DOCUMENT_BYTES,
    DocumentUploadError,
    DocumentUploadRequest,
    DocumentUploadService,
    UploadTarget,
)

# Room for the multipart boundary and the small text fields around the file.
_MULTIPART_OVERHEAD_BYTES = 64 * 1024


def _error(status_code: int, code: str) -> JSONResponse:
    return JSONResponse(status_code=status_code, content={"detail": {"code": code}})


class CompanyDocumentsRoute(APIRoute):
    """Turn every failure into one ``{detail: {code}}`` body and forbid caching."""

    def get_route_handler(self):
        handler = super().get_route_handler()

        async def safe_handler(request: Request):
            try:
                if request.method != "GET":
                    # Checked before the body is read.
                    check_origin(request, request.app.state.settings)
                response = await handler(request)
            except AuthenticationRequired:
                response = _error(401, "authentication_required")
            except AdminRequired:
                response = _error(403, "admin_required")
            except (DocumentUploadError, CompanyLibraryRequestError) as error:
                response = _error(422, error.code)
            except RequestValidationError:
                response = _error(422, "validation_error")
            except HTTPException as error:
                response = JSONResponse(status_code=error.status_code, content={"detail": error.detail})
            except Exception:
                # No SQL, path or provider text may leave this boundary.
                response = (_error(503, "service_unavailable") if request.method == "GET"
                            else _error(500, "upload_failed"))
            response.headers["Cache-Control"] = "no-store"
            return response

        return safe_handler


router = APIRouter(tags=["company-documents"], route_class=CompanyDocumentsRoute)


def to_company_document(view: CompanyDocumentView) -> CompanyDocument:
    """Serialize the service view to the public contract."""
    uploader = None
    if view.uploader_id is not None:
        uploader = CompanyDocumentUploader(id=view.uploader_id, display_name=view.uploader_display_name or "")
    return CompanyDocument(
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


async def _read_form(request: Request) -> tuple[str | None, str | None, str | None, bytes | None]:
    """Read ``request_id``, ``title`` and at most one ``file`` without trusting its type.

    Raises:
        DocumentUploadError: ``file_too_large`` when the request or file is over the
            limit, ``validation_error`` when the body is not usable multipart data.
    """
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > MAX_DOCUMENT_BYTES + _MULTIPART_OVERHEAD_BYTES:
        raise DocumentUploadError("file_too_large")
    try:
        form = await request.form(max_files=1, max_fields=8)
    except Exception:
        raise DocumentUploadError("validation_error") from None
    try:
        request_id, title, file = form.get("request_id"), form.get("title"), form.get("file")
        if (request_id is not None and not isinstance(request_id, str)) or (
            title is not None and not isinstance(title, str)
        ):
            raise DocumentUploadError("validation_error")
        if not isinstance(file, UploadFile):
            return request_id, title, None, None
        # One extra byte shows an oversized file without reading all of it.
        content = await file.read(MAX_DOCUMENT_BYTES + 1)
        return request_id, title, file.filename, content
    finally:
        await form.close()


@router.post("/admin/documents/company", status_code=202, response_model=CompanyDocumentUploadReceipt)
async def upload_company_document(
    request: Request,
    user_id: str = Depends(get_authenticated_user_id),
    session: Session = Depends(get_session),
    blob_store: BlobStore = Depends(get_blob_store),
    settings: Settings = Depends(get_settings),
) -> CompanyDocumentUploadReceipt:
    """POST multipart ``file``, ``title``, ``request_id`` -> 202 receipt for the company library.

    Origin, session, CSRF and the current admin role are checked before the body is read.
    """
    verify_csrf(request, user_id, session)
    AdminAccountService(session).require_admin(user_id)
    session.rollback()  # End the read transaction before the potentially slow body read.
    request_id, title, filename, content = await _read_form(request)
    service = DocumentUploadService(session, blob_store, settings.embedding_profile)
    view = await run_in_threadpool(
        service.upload,
        DocumentUploadRequest(user_id, UploadTarget.company(), request_id, title, filename, content),
    )
    return CompanyDocumentUploadReceipt(request_id=request_id or "", document=to_company_document(view))


@router.get("/documents/company", response_model=CompanyDocumentsPage)
def list_company_documents(
    query: str | None = Query(None),
    status: str | None = Query(None),
    cursor: str | None = Query(None),
    limit: int = Query(MAX_PAGE_SIZE),
    user_id: str = Depends(get_authenticated_user_id),
    session: Session = Depends(get_session),
) -> CompanyDocumentsPage:
    """GET ``query``, ``status``, ``cursor``, ``limit`` -> readable company documents, newest first."""
    page = CompanyDocumentListService(session).list(
        user_id, query=query, status=status, cursor=cursor, limit=limit
    )
    return CompanyDocumentsPage(
        items=[to_company_document(view) for view in page.items], next_cursor=page.next_cursor
    )


@router.get("/documents/{document_id}/status", response_model=CompanyDocumentProcessingStatus)
def get_company_document_status(
    document_id: str,
    user_id: str = Depends(get_authenticated_user_id),
    session: Session = Depends(get_session),
) -> CompanyDocumentProcessingStatus:
    """GET one company document's state; 404 when it is missing or not readable."""
    view = CompanyDocumentListService(session).get(user_id, document_id)
    if view is None:
        raise HTTPException(status_code=404, detail={"code": "document_not_found"})
    return CompanyDocumentProcessingStatus(
        document_id=view.document_id, status=view.status, error_code=view.error_code
    )
