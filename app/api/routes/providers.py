from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends

from app.api.dependencies import get_app_settings, get_provider_registry, require_admin_access
from app.core.config import Settings
from app.providers.registry import ProviderRegistry
from app.schemas.provider import ProviderCapabilitiesResponse, ProviderCapability

router = APIRouter(
    prefix="/internal",
    tags=["Internal (Admin / Development)"],
    dependencies=[Depends(require_admin_access)],
)


@router.get("/providers", response_model=ProviderCapabilitiesResponse)
async def list_provider_capabilities(
    settings: Annotated[Settings, Depends(get_app_settings)],
    registry: Annotated[ProviderRegistry, Depends(get_provider_registry)],
) -> ProviderCapabilitiesResponse:
    """Report provider configuration and capabilities without exposing credentials.

    Mounted only when ENVIRONMENT=development.
    """
    registered = set(registry.list_providers())

    providers = [
        ProviderCapability(
            name="openai",
            configured=bool(settings.openai_api_key.strip()),
            registered="openai" in registered,
            default_model=settings.openai_model.strip() or None,
            streaming_supported=True,
            base_url=settings.openai_base_url,
        ),
        ProviderCapability(
            name="gemini",
            configured=bool(settings.gemini_api_key.strip()),
            registered="gemini" in registered,
            default_model=settings.gemini_model.strip() or None,
            streaming_supported=True,
            base_url=settings.gemini_base_url,
        ),
        ProviderCapability(
            name="groq",
            configured=settings.groq_configured,
            registered="groq" in registered,
            default_model=settings.groq_model.strip() or None,
            streaming_supported=True,
            base_url=settings.groq_base_url,
        ),
    ]
    return ProviderCapabilitiesResponse(
        environment=settings.environment,
        registered_providers=registry.list_providers(),
        providers=providers,
    )
