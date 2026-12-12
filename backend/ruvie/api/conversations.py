"""Thin HTTP boundaries for owned conversation history and generation control."""
from typing import Literal
from uuid import UUID
from fastapi import APIRouter, Depends, Request, Response, Query
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from ruvie.api.errors import SafeRoute
from ruvie.api.security import check_origin, verify_csrf
from ruvie.dependencies import get_authenticated_user_id, get_session
from ruvie.contracts.conversations import RenameConversation, RetryTurn, StopTurn
from ruvie.services.chat.conversations import ConversationService, ConversationError
from ruvie.services.chat.service import ChatService, ProviderUnavailableError


class HistoryRoute(SafeRoute):
    """Sanitize failures and forbid caching on successes and errors alike.

    Endpoints check Origin and CSRF themselves. Unexpected failures propagate (no fallback).
    """

    errors = (
        (ConversationError, lambda error: error.status,
         lambda error, request: {'code': error.code, **error.resources}),
        (ProviderUnavailableError, 503, 'provider_unavailable'),
        (SQLAlchemyError, 503, 'history_unavailable'),
        (ValueError, 422, 'model_unavailable'),
    )

    def validation_detail(self, error, request):
        return 'invalid_chat_request'

    def http_detail(self, error, request):
        return {'code': 'authentication_required' if error.status_code == 401 else 'csrf_or_origin_invalid'}

    def fallback(self, request):
        return None


router = APIRouter(prefix='/conversations', tags=['conversations'], route_class=HistoryRoute)

@router.get('')
def list_conversations(limit: int = Query(30, ge=1, le=100), cursor: str | None = None,
                       project_id: str | None = Query(None, min_length=1, max_length=36),
                       scope: Literal['general'] | None = None,
                       user: str = Depends(get_authenticated_user_id), db: Session = Depends(get_session)):
    """GET /conversations[?project_id= | ?scope=general] returns owned metadata and a cursor.

    Each item has ``project: {id, name, archived} | null`` and ``general``.
    ``project_id`` keeps only the caller's conversations in that project;
    ``scope=general`` keeps only the caller's general (company library) conversations.
    Giving both is a 422 ``invalid_filter``.
    """
    return ConversationService(db).list(user, limit=limit, cursor=cursor, project_id=project_id,
                                        general=scope == 'general')

@router.get('/{conversation_id}')
def detail(conversation_id: UUID, limit: int = Query(50, ge=1, le=100), before: str | None = None,
           user: str = Depends(get_authenticated_user_id), db: Session = Depends(get_session)):
    """GET /conversations/{id} returns the newest page with authorized assistant content."""
    return ConversationService(db).detail(user, str(conversation_id), limit=limit, before=before)

@router.patch('/{conversation_id}')
def rename(conversation_id: UUID, body: RenameConversation, request: Request,
           user: str = Depends(get_authenticated_user_id), db: Session = Depends(get_session)):
    check_origin(request, request.app.state.settings)
    verify_csrf(request, user, db)
    return ConversationService(db).rename(user, str(conversation_id), body.title, body.expected_version)

@router.delete('/{conversation_id}', status_code=204)
def delete(conversation_id: UUID, request: Request,
           user: str = Depends(get_authenticated_user_id), db: Session = Depends(get_session)):
    check_origin(request, request.app.state.settings)
    verify_csrf(request, user, db)
    ConversationService(db).delete(user, str(conversation_id))
    return Response(status_code=204)

@router.post('/{conversation_id}/turns/{turn_id}/stop')
def stop(conversation_id: UUID, turn_id: UUID, body: StopTurn, request: Request,
         user: str = Depends(get_authenticated_user_id), db: Session = Depends(get_session)):
    check_origin(request, request.app.state.settings)
    verify_csrf(request, user, db)
    return ConversationService(db).stop(user, str(conversation_id), str(turn_id), str(body.attempt_id))

@router.post('/{conversation_id}/turns/{turn_id}/retry')
def retry(conversation_id: UUID, turn_id: UUID, body: RetryTurn, request: Request,
          user: str = Depends(get_authenticated_user_id)):
    from ruvie.api.chat import _sse_response
    from threading import Event
    check_origin(request, request.app.state.settings)
    with request.app.state.session_factory() as db:
        verify_csrf(request, user, db)
    service = ChatService(request.app.state.query_embedder, request.app.state.settings, request.app.state.session_factory)
    disconnected = Event()
    return _sse_response(service.start(user, None, str(body.request_id), body.model_id,
        str(conversation_id), str(turn_id), disconnected=disconnected.is_set), disconnected)
