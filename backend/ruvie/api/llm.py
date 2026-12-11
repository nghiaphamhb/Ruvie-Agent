"""LLM HTTP boundary for employees: model catalog, own model choice and retired routes.

``LlmRoute`` and ``get_service`` are shared with ``ruvie.api.admin.llm``; ``validation_code``
and ``allowlisted_code`` also serve ``ruvie.api.admin.embedding``.
"""
import httpx
from fastapi import APIRouter, Depends, HTTPException
from fastapi.exceptions import RequestValidationError
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from ruvie.adapters.network import InvalidNetworkConfiguration, ProxyUnavailableError, NetworkConfigurationPendingError
from ruvie.adapters.llm import InvalidLlmUrl, LlmProviderError
from ruvie.api.errors import SafeRoute
from ruvie.api.security import require_write_access, verify_csrf
from ruvie.config import Settings
from ruvie.contracts.llm import ConnectionResponse, ModelSelectionRequest, ModelsResponse
from ruvie.dependencies import get_authenticated_user_id, get_session, get_settings
from ruvie.services.accounts import AdminAccountService, AdminRequired, AuthenticationRequired
from ruvie.services.ai.llm import (LlmConnectionService, LlmNotConfiguredError, LlmStorageError,
                                LlmConfigurationConflict)
from ruvie.services.ai.secrets import LlmSecretError


# HTTPException codes that may pass unchanged; any other becomes a generic auth/CSRF code.
_KNOWN_CODES = frozenset({'origin_invalid', 'csrf_invalid', 'authentication_required', 'admin_required',
                          'personal_llm_configuration_removed'})


def validation_code(error, default: str) -> str:
    """Return ``invalid_network_configuration`` for a network field, else ``default``."""
    if any('network' in str(piece.get('loc', ())) for piece in error.errors()):
        return 'invalid_network_configuration'
    return default


def allowlisted_code(error: HTTPException, known: frozenset[str]) -> str:
    """Keep a known ``HTTPException`` code; hide any other detail behind an auth/CSRF code."""
    code = error.detail.get('code') if isinstance(error.detail, dict) else None
    if code in known:
        return code
    return 'authentication_required' if error.status_code == 401 else 'csrf_invalid'


class LlmRoute(SafeRoute):
    """Never reflect request/provider/SQL errors, including validation failures containing keys."""

    origin_code = 'origin_invalid'
    validation_types = (RequestValidationError, ValidationError)
    errors = (
        (AuthenticationRequired, 401, 'authentication_required'),
        (AdminRequired, 403, 'admin_required'),
        (LlmConfigurationConflict, 409, 'configuration_conflict'),
        (NetworkConfigurationPendingError, 503, 'network_configuration_pending'),
        ((ProxyUnavailableError, httpx.ProxyError), 503, 'proxy_unavailable'),
        (InvalidNetworkConfiguration, 422, 'invalid_network_configuration'),
        (LlmNotConfiguredError, 503, 'llm_not_configured'),
        ((LlmStorageError, LlmSecretError, SQLAlchemyError), 503, 'llm_settings_unavailable'),
        (LlmProviderError, 502, 'llm_provider_unavailable'),
        ((InvalidLlmUrl, ValueError), 422, 'invalid_llm_request'),
    )
    def before(self, request):
        """Require a signed-in user; reject retired personal-connection writes before parsing."""
        user_id = get_authenticated_user_id(request)
        if request.url.path == '/llm/connection' and request.method in {'PUT', 'DELETE'}:
            # Retired mutation bodies are ignored, never redirected to global settings.
            with request.app.state.session_factory() as db:
                AdminAccountService(db).require_admin(user_id)
                verify_csrf(request, user_id, db)
            raise HTTPException(410, detail={'code': 'personal_llm_configuration_removed'})

    def validation_detail(self, error, request):
        return validation_code(error, 'invalid_llm_request')

    def http_detail(self, error, request):
        return {'code': allowlisted_code(error, _KNOWN_CODES)}

    def fallback(self, request):
        # Do not log bound SQL parameters or raw upstream exceptions here.
        return (503, 'llm_settings_unavailable')


router = APIRouter(tags=['llm'], route_class=LlmRoute)


def get_service(db: Session = Depends(get_session), settings: Settings = Depends(get_settings)):
    return LlmConnectionService(db, settings)


@router.get('/llm/connection', response_model=ConnectionResponse)
def get_connection(user: str = Depends(get_authenticated_user_id), service=Depends(get_service)):
    return service.get_connection(user)


@router.get('/models', response_model=ModelsResponse)
def list_models(user: str = Depends(get_authenticated_user_id), service=Depends(get_service)):
    return service.list_models(user)


@router.patch('/llm/connection/model')
def select_model(body: ModelSelectionRequest, user: str = Depends(require_write_access), service=Depends(get_service)):
    return service.select_model(user, body.model_id)


@router.put('/llm/connection')
@router.delete('/llm/connection')
def retired_connection():
    """The route wrapper rejects legacy mutations before parsing any body."""
    raise HTTPException(410, detail={'code':'personal_llm_configuration_removed'})
