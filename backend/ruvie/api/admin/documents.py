"""Document upload and deletion HTTP boundary for administrators.

Routes: ``POST /admin/documents/company``, ``POST /admin/documents/projects/{project_id}``
and ``DELETE /admin/documents/{document_id}``.

Upload and deletion rules live in the services; errors use the library route class in ``ruvie.api.documents``.
"""
from fastapi import APIRouter, Depends, Request, Response
from fastapi.concurrency import run_in_threadpool
from sqlalchemy.orm import Session
from starlette.datastructures import UploadFile

from ruvie.adapters.blob_storage import BlobStore
from ruvie.api.documents import DocumentLibraryRoute, to_document_summary
from ruvie.api.security import verify_csrf
from ruvie.config import Settings
from ruvie.contracts.documents import DocumentUploadReceipt
from ruvie.dependencies import get_authenticated_user_id, get_blob_store, get_session, get_settings
from ruvie.services.accounts import AdminAccountService
from ruvie.services.documents.deletion import DocumentDeletionService
from ruvie.services.documents.upload import (
    MAX_DOCUMENT_BYTES,
    DocumentUploadError,
    DocumentUploadRequest,
    DocumentUploadService,
    UploadTarget,
)

# Room for the multipart boundary and the small text fields around the file.
_MULTIPART_OVERHEAD_BYTES = 64 * 1024


router = APIRouter(tags=["documents"], route_class=DocumentLibraryRoute)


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


async def _upload_to(
    request: Request,
    user_id: str,
    session: Session,
    blob_store: BlobStore,
    settings: Settings,
    target: UploadTarget,
) -> DocumentUploadReceipt:
    """Check CSRF and the admin role, read the form, then upload to ``target``.

    The role is checked before the body is read; the service decides whether the
    target accepts documents.

    Returns:
        The 202 receipt; a repeated ``request_id`` returns the first document.
    """
    verify_csrf(request, user_id, session)
    AdminAccountService(session).require_admin(user_id)
    session.rollback()  # End the read transaction before the potentially slow body read.
    request_id, title, filename, content = await _read_form(request)
    service = DocumentUploadService(session, blob_store, settings.embedding_profile)
    view = await run_in_threadpool(
        service.upload,
        DocumentUploadRequest(user_id, target, request_id, title, filename, content),
    )
    return DocumentUploadReceipt(request_id=request_id or "", document=to_document_summary(view))


@router.post("/admin/documents/company", status_code=202, response_model=DocumentUploadReceipt)
async def upload_company_document(
    request: Request,
    user_id: str = Depends(get_authenticated_user_id),
    session: Session = Depends(get_session),
    blob_store: BlobStore = Depends(get_blob_store),
    settings: Settings = Depends(get_settings),
) -> DocumentUploadReceipt:
    """POST multipart ``file``, ``title``, ``request_id`` -> 202 receipt for the company library.

    Origin, session, CSRF and the current admin role are checked before the body is read.
    """
    return await _upload_to(request, user_id, session, blob_store, settings, UploadTarget.company())


@router.post(
    "/admin/documents/projects/{project_id}", status_code=202, response_model=DocumentUploadReceipt
)
async def upload_project_document(
    project_id: str,
    request: Request,
    user_id: str = Depends(get_authenticated_user_id),
    session: Session = Depends(get_session),
    blob_store: BlobStore = Depends(get_blob_store),
    settings: Settings = Depends(get_settings),
) -> DocumentUploadReceipt:
    """POST multipart ``file``, ``title``, ``request_id`` -> 202 receipt for one project library.

    Same checks and form as the company upload. A missing or purged project answers
    404 ``project_not_found``; an archived project answers 409 ``project_archived``.
    """
    return await _upload_to(request, user_id, session, blob_store, settings, UploadTarget.project(project_id))


@router.delete("/admin/documents/{document_id}", status_code=204)
def delete_document(
    document_id: str,
    request: Request,
    user_id: str = Depends(get_authenticated_user_id),
    session: Session = Depends(get_session),
) -> Response:
    """DELETE one document of any library -> 204.

    Origin, session and CSRF are checked here; the service checks the admin role.
    An unknown or already deleted document answers 404 ``document_not_found``.
    """
    verify_csrf(request, user_id, session)
    DocumentDeletionService(session).delete(user_id, document_id)
    return Response(status_code=204)
