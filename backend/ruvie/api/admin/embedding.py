"""Administrator-only embedding HTTP boundaries with secret-safe errors."""
import httpx
from fastapi import APIRouter, Depends
from fastapi.exceptions import RequestValidationError
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError
from ruvie.api.errors import SafeRoute
from ruvie.api.llm import allowlisted_code, validation_code
from ruvie.api.security import require_admin_write_access
from ruvie.dependencies import get_admin_user_id, get_session, get_settings
from ruvie.contracts.embedding import (
    EmbeddingConnectionDraft, EmbeddingConnectionRequest, EmbeddingConnectionResponse,
    EmbeddingCatalogResponse, EmbeddingVerificationResponse,
)
from ruvie.services.ai.embedding import EmbeddingConnectionService, EmbeddingUnavailableError
from ruvie.services.accounts import AdminRequired, AuthenticationRequired
from ruvie.services.ai.llm import LlmConfigurationConflict
from ruvie.services.ai.secrets import LlmSecretError
from ruvie.adapters.network import InvalidNetworkConfiguration, ProxyUnavailableError, NetworkConfigurationPendingError
from ruvie.adapters.llm import InvalidLlmUrl


_KNOWN_CODES = frozenset({'origin_invalid', 'csrf_invalid', 'authentication_required', 'admin_required'})


def _upstream_code(error: httpx.HTTPStatusError, request) -> str:
    """Name a provider HTTP failure by its status, without the provider's body."""
    upstream_status = error.response.status_code
    if upstream_status in (401, 403):
        return 'embedding_authentication_failed'
    if upstream_status == 429:
        return 'embedding_rate_limited'
    if request.url.path.endswith('/catalog') and upstream_status in (404, 405):
        return 'embedding_catalog_unavailable'
    return 'embedding_provider_unavailable'


def _value_code(error: ValueError, request) -> str:
    """Pass the two known model codes; any other value error is a generic invalid request."""
    if str(error) in {'embedding_model_unsupported', 'embedding_dimension_unsupported'}:
        return str(error)
    return 'invalid_embedding_request'


class EmbeddingRoute(SafeRoute):
    """Never reflect request validation inputs, upstream bodies, SQL or credential errors."""

    origin_code = 'origin_invalid'
    validation_types = (RequestValidationError, ValidationError)
    # Order matters, like an except chain: specific httpx errors before httpx.HTTPError.
    errors = (
        (AuthenticationRequired, 401, 'authentication_required'),
        (AdminRequired, 403, 'admin_required'),
        (LlmConfigurationConflict, 409, 'configuration_conflict'),
        (NetworkConfigurationPendingError, 503, 'network_configuration_pending'),
        ((ProxyUnavailableError, httpx.ProxyError), 503, 'proxy_unavailable'),
        (InvalidNetworkConfiguration, 422, 'invalid_network_configuration'),
        (EmbeddingUnavailableError, 503, lambda error, request: error.code),
        ((LlmSecretError, SQLAlchemyError), 503, 'embedding_settings_unavailable'),
        (httpx.TimeoutException, 503, 'embedding_timeout'),
        (httpx.HTTPStatusError, 503, _upstream_code),
        (httpx.HTTPError, 503, 'embedding_provider_unavailable'),
        ((InvalidLlmUrl, ValueError), 422, _value_code),
    )

    def validation_detail(self, error, request):
        return validation_code(error, 'invalid_embedding_request')

    def http_detail(self, error, request):
        return {'code': allowlisted_code(error, _KNOWN_CODES)}

    def fallback(self, request):
        return (503, 'embedding_settings_unavailable')


router = APIRouter(prefix='/admin/embedding/connection', tags=['embedding'],route_class=EmbeddingRoute)


def get_service(db=Depends(get_session), settings=Depends(get_settings)):
    return EmbeddingConnectionService(db,settings)


@router.get('', response_model=EmbeddingConnectionResponse)
def metadata(actor=Depends(get_admin_user_id),service=Depends(get_service)):
    """GET safe saved metadata, without probing a provider."""
    return service.get_organization(actor)


@router.post('/catalog', response_model=EmbeddingCatalogResponse)
def catalog(body: EmbeddingConnectionDraft, actor=Depends(require_admin_write_access),service=Depends(get_service)):
    """POST a draft -> embedding catalog, without saving."""
    return service.catalog(actor,body)


@router.post('/verify', response_model=EmbeddingVerificationResponse)
def verify(body: EmbeddingConnectionRequest, actor=Depends(require_admin_write_access),service=Depends(get_service)):
    """POST a draft/model -> real vector compatibility, without saving."""
    return service.verify_organization(actor,body)


@router.put('', response_model=EmbeddingConnectionResponse)
def apply(body: EmbeddingConnectionRequest, actor=Depends(require_admin_write_access),service=Depends(get_service)):
    """PUT re-probes then atomically saves the versioned connection and audit."""
    return service.apply_organization(actor,body)
