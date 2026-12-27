from __future__ import annotations

from collections.abc import AsyncGenerator
from dataclasses import dataclass
import hmac
from typing import Annotated

from fastapi import Depends, Header, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.cache.semantic_cache import SemanticCacheService
from app.core.config import Settings
from app.core.errors import AuthenticationError, ForbiddenError
from app.core.redis import RedisManager
from app.core.security import extract_bearer_token
from app.database.connection import DatabaseManager
from app.database.models import ApiKey, Team
from app.evaluations.comparison_service import ComparisonService
from app.evaluations.dataset_service import DatasetService
from app.evaluations.evaluation_runner import EvaluationRunner
from app.evaluations.evaluation_service import EvaluationService
from app.gateway.circuit_breaker import CircuitBreaker
from app.gateway.model_catalog import ModelCatalog
from app.gateway.orchestrator import GatewayOrchestrator
from app.gateway.router import GatewayRouter
from app.guardrails.guardrail_engine import GuardrailEngine
from app.observability.trace_analytics import TraceAnalyticsService
from app.observability.trace_publisher import TracePublisher
from app.prompts.prompt_service import PromptService
from app.providers.registry import ProviderRegistry
from app.refund_agent.service import RefundAgentService
from app.services.api_key_service import ApiKeyService
from app.services.budget_service import BudgetService
from app.services.cache_analytics_service import CacheAnalyticsService
from app.services.cost_calculation_service import CostCalculationService
from app.services.gateway_service import GatewayService
from app.services.guardrail_audit_service import GuardrailAuditService
from app.services.rate_limit_service import RateLimitService
from app.services.team_service import TeamService


@dataclass(frozen=True)
class AuthenticatedContext:
    """Identity resolved from a verified Bearer API key."""

    team: Team
    api_key: ApiKey


def get_app_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_db_manager(request: Request) -> DatabaseManager:
    return request.app.state.db_manager


def get_redis_manager(request: Request) -> RedisManager:
    return request.app.state.redis_manager


def get_provider_registry(request: Request) -> ProviderRegistry:
    return request.app.state.provider_registry


def get_model_catalog(request: Request) -> ModelCatalog:
    return request.app.state.model_catalog


def get_circuit_breaker(request: Request) -> CircuitBreaker:
    return request.app.state.circuit_breaker


def get_gateway_router(request: Request) -> GatewayRouter:
    return request.app.state.gateway_router


def get_gateway_orchestrator(request: Request) -> GatewayOrchestrator:
    return request.app.state.gateway_orchestrator


def get_cost_service(request: Request) -> CostCalculationService:
    return request.app.state.cost_service


def get_budget_service(request: Request) -> BudgetService:
    return request.app.state.budget_service


def get_rate_limit_service(request: Request) -> RateLimitService:
    return request.app.state.rate_limit_service


def get_semantic_cache_service(request: Request) -> SemanticCacheService:
    return request.app.state.semantic_cache_service


def get_cache_analytics_service(request: Request) -> CacheAnalyticsService:
    return request.app.state.cache_analytics_service


def get_guardrail_engine(request: Request) -> GuardrailEngine:
    return request.app.state.guardrail_engine


def get_guardrail_audit_service(request: Request) -> GuardrailAuditService:
    return request.app.state.guardrail_audit_service


def get_prompt_service(request: Request) -> PromptService:
    return request.app.state.prompt_service


def get_dataset_service(request: Request) -> DatasetService:
    return request.app.state.dataset_service


def get_evaluation_service(request: Request) -> EvaluationService:
    return request.app.state.evaluation_service


def get_evaluation_runner(request: Request) -> EvaluationRunner:
    return request.app.state.evaluation_runner


def get_comparison_service(request: Request) -> ComparisonService:
    return request.app.state.comparison_service


def get_trace_publisher(request: Request) -> TracePublisher:
    return request.app.state.trace_publisher


def get_trace_analytics_service(request: Request) -> TraceAnalyticsService:
    return request.app.state.trace_analytics_service


def get_refund_agent_service(request: Request) -> RefundAgentService:
    return request.app.state.refund_agent_service


async def get_db_session(
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
) -> AsyncGenerator[AsyncSession, None]:
    async for session in db_manager.session():
        yield session


def get_team_service(
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> TeamService:
    return TeamService(session)


def get_api_key_service(
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> ApiKeyService:
    return ApiKeyService(session, pepper=settings.api_key_pepper)


def get_gateway_service(
    orchestrator: Annotated[GatewayOrchestrator, Depends(get_gateway_orchestrator)],
) -> GatewayService:
    return GatewayService(orchestrator)


async def get_authenticated_context(
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    authorization: Annotated[str | None, Header()] = None,
) -> AuthenticatedContext:
    token = extract_bearer_token(authorization)
    if not token:
        raise AuthenticationError(
            "Missing or malformed Authorization header. Expected: Bearer <api_key>.",
            code="missing_api_key",
        )
    # Use a short-lived session instead of Depends(get_db_session) so StreamingResponse
    # never holds a pooled DB connection open for the lifetime of an SSE stream.
    async with db_manager.session_factory() as session:
        api_key_service = ApiKeyService(session, pepper=settings.api_key_pepper)
        api_key, team = await api_key_service.authenticate(token)
        return AuthenticatedContext(team=team, api_key=api_key)


async def require_admin_access(
    request: Request,
    x_tomato_admin_key: Annotated[str | None, Header(alias="X-Tomato-Admin-Key")] = None,
) -> None:
    """Protect /internal/* endpoints with optional constant-time admin key auth.

    - In development with ADMIN_API_ENABLED=false, local dev access remains open.
    - When ADMIN_API_ENABLED=true (or in non-development environments), a valid
      X-Tomato-Admin-Key matching ADMIN_API_KEY is strictly required.
    """
    settings: Settings = request.app.state.settings
    if settings.is_development and not settings.admin_api_enabled:
        return
    if not settings.admin_api_enabled or not settings.admin_api_key.strip():
        raise ForbiddenError(
            "Admin API is disabled in this environment.",
            code="admin_api_disabled",
        )
    if not x_tomato_admin_key or not x_tomato_admin_key.strip():
        raise AuthenticationError(
            "Missing X-Tomato-Admin-Key header.",
            code="missing_admin_key",
        )
    if not hmac.compare_digest(
        x_tomato_admin_key.strip().encode("utf-8"),
        settings.admin_api_key.strip().encode("utf-8"),
    ):
        raise AuthenticationError(
            "Invalid admin API key.",
            code="invalid_admin_key",
        )
