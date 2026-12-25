from __future__ import annotations

from pydantic import BaseModel


class ProviderCapability(BaseModel):
    """Non-secret configuration and capability metadata for a single provider."""

    name: str
    configured: bool
    registered: bool
    default_model: str | None = None
    streaming_supported: bool = True
    base_url: str


class ProviderCapabilitiesResponse(BaseModel):
    """Response schema for the development-only provider status endpoint."""

    environment: str
    registered_providers: list[str]
    providers: list[ProviderCapability]
