"""Organization LLM administration HTTP boundary: /admin/llm/connection.

Errors go through ``LlmRoute`` from ``ruvie.api.llm``, shared with the employee routes.
"""
from fastapi import APIRouter, Depends

from ruvie.api.llm import LlmRoute, get_service
from ruvie.api.security import require_admin_write_access
from ruvie.contracts.llm import (OrganizationConnectionDraft, OrganizationConnectionResponse,
    OrganizationConnectionUpdateRequest, OrganizationModelProbeRequest, VerifiedConnectionResponse)
from ruvie.dependencies import get_admin_user_id


router = APIRouter(tags=['llm'], route_class=LlmRoute)


@router.get('/admin/llm/connection', response_model=OrganizationConnectionResponse)
def get_organization(actor: str = Depends(get_admin_user_id), service=Depends(get_service)):
    """GET metadata without probing the provider or returning credentials."""
    return service.get_organization(actor)


@router.post('/admin/llm/connection/verify', response_model=VerifiedConnectionResponse)
def verify_organization(body: OrganizationConnectionDraft,
                        actor: str = Depends(require_admin_write_access), service=Depends(get_service)):
    """POST {base_url,key_action,api_key?,expected_version} -> catalog, unchanged version."""
    return service.verify_organization(actor, body)


@router.put('/admin/llm/connection', response_model=OrganizationConnectionResponse)
def apply_organization(body: OrganizationConnectionUpdateRequest,
                       actor: str = Depends(require_admin_write_access), service=Depends(get_service)):
    """PUT verified draft/policy -> safe committed metadata and the new version."""
    return service.apply_organization(actor, body)


@router.post('/admin/llm/connection/probe')
def probe_organization(body: OrganizationModelProbeRequest,
                       actor: str = Depends(require_admin_write_access), service=Depends(get_service)):
    """POST draft/default model -> fixed-text generation result, without policy changes."""
    return service.probe_organization(actor, body)
