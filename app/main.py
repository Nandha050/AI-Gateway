from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.routes import chat, health, providers, routing, teams
from app.core.config import Settings, get_settings
from app.core.errors import GatewayError
from app.core.logging import configure_logging
from app.core.redis import RedisManager
from app.database.connection import DatabaseManager
from app.gateway.circuit_breaker import CircuitBreaker, InMemoryCircuitBreakerBackend
from app.gateway.model_catalog import ModelCatalog
from app.gateway.orchestrator import GatewayOrchestrator
from app.gateway.retry import RetryPolicy
from app.gateway.router import GatewayRouter
from app.providers.base import BaseLLMProvider
from app.providers.gemini_provider import GeminiProvider
from app.providers.groq_provider import GroqProvider
from app.providers.openai_provider import OpenAIProvider
from app.providers.registry import ProviderRegistry
from app.services.tool_call_service import ToolCallService

logger = logging.getLogger(__name__)


def build_default_registry(settings: Settings) -> ProviderRegistry:
    """Instantiate and register configured LLM providers."""
    registered: list[BaseLLMProvider] = [
        OpenAIProvider(settings),
        GeminiProvider(settings),
    ]
    if settings.groq_configured:
        registered.append(GroqProvider(settings))
    elif settings.groq_api_key.strip() or settings.groq_model.strip():
        logger.warning(
            "Groq provider not registered: both GROQ_API_KEY and GROQ_MODEL must be set."
        )
    return ProviderRegistry(providers=registered)


def create_app(
    settings: Settings | None = None,
    *,
    db_manager: DatabaseManager | None = None,
    redis_manager: RedisManager | None = None,
    provider_registry: ProviderRegistry | None = None,
    model_catalog: ModelCatalog | None = None,
    circuit_breaker: CircuitBreaker | None = None,
    retry_policy: RetryPolicy | None = None,
) -> FastAPI:
    """Application factory enabling clean configuration and test isolation."""
    resolved_settings = settings or get_settings()
    configure_logging(resolved_settings.log_level)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.settings = resolved_settings
        app.state.db_manager = db_manager or DatabaseManager(resolved_settings)
        app.state.redis_manager = redis_manager or RedisManager(resolved_settings)
        app.state.provider_registry = provider_registry or build_default_registry(
            resolved_settings
        )

        owns_db = db_manager is None
        owns_redis = redis_manager is None
        owns_registry = provider_registry is None

        if not resolved_settings.api_key_pepper:
            logger.warning(
                "API_KEY_PEPPER is empty; configure a strong random value for production."
            )

        db_ok, db_err = await app.state.db_manager.check_connectivity()
        if db_ok:
            logger.info("Connected to database successfully.")
        else:
            logger.warning("Database startup check failed: %s", db_err)

        if owns_redis:
            await app.state.redis_manager.connect()

        if circuit_breaker is not None:
            resolved_cb = circuit_breaker
        elif owns_redis:
            resolved_cb = CircuitBreaker.from_redis(
                app.state.redis_manager,
                resolved_settings,
            )
        else:
            resolved_cb = CircuitBreaker(
                backend=InMemoryCircuitBreakerBackend(),
                failure_threshold=resolved_settings.circuit_breaker_failure_threshold,
                recovery_timeout=resolved_settings.circuit_breaker_recovery_timeout,
                half_open_requests=resolved_settings.circuit_breaker_half_open_requests,
            )

        resolved_catalog = model_catalog or ModelCatalog.from_settings(resolved_settings)
        resolved_retry = retry_policy or RetryPolicy.from_settings(resolved_settings)
        resolved_router = GatewayRouter(
            registry=app.state.provider_registry,
            catalog=resolved_catalog,
            circuit_breaker=resolved_cb,
            default_strategy=resolved_settings.gateway_default_routing_strategy,
        )
        app.state.model_catalog = resolved_catalog
        app.state.circuit_breaker = resolved_cb
        app.state.gateway_router = resolved_router
        app.state.gateway_orchestrator = GatewayOrchestrator(
            registry=app.state.provider_registry,
            catalog=resolved_catalog,
            router=resolved_router,
            retry_policy=resolved_retry,
            circuit_breaker=resolved_cb,
            tool_call_service=ToolCallService(),
            settings=resolved_settings,
        )

        logger.info(
            "Started %s v%s (env=%s, providers=%s, chaos=%s)",
            resolved_settings.app_name,
            resolved_settings.app_version,
            resolved_settings.environment,
            ",".join(app.state.provider_registry.list_providers()),
            resolved_settings.tomato_chaos_enabled,
        )

        try:
            yield
        finally:
            if owns_registry:
                await app.state.provider_registry.close_all()
            if owns_redis:
                await app.state.redis_manager.close()
            if owns_db:
                await app.state.db_manager.close()
            logger.info("Shutdown complete.")

    app = FastAPI(
        title=resolved_settings.app_name,
        version=resolved_settings.app_version,
        description="Enterprise-grade LLM Gateway (Phase 2: Gateway & Routing Engine).",
        lifespan=lifespan,
    )

    if resolved_settings.cors_origin_list:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=resolved_settings.cors_origin_list,
            allow_credentials=False,
            allow_methods=["GET", "POST", "PATCH", "OPTIONS"],
            allow_headers=["Authorization", "Content-Type", "X-Tomato-Strategy", "X-Tomato-Chaos"],
            expose_headers=[
                "X-Tomato-Provider",
                "X-Tomato-Model",
                "X-Tomato-Strategy",
                "X-Tomato-Attempts",
                "X-Tomato-Fallback-Used",
                "X-Tomato-Chaos-Triggered",
            ],
        )

    @app.exception_handler(GatewayError)
    async def handle_gateway_error(
        _request: Request,
        exc: GatewayError,
    ) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content=exc.to_payload(),
        )

    @app.exception_handler(HTTPException)
    async def handle_http_exception(
        _request: Request,
        exc: HTTPException,
    ) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "error": {
                    "message": str(exc.detail),
                    "type": "invalid_request_error" if exc.status_code < 500 else "server_error",
                    "param": None,
                    "code": f"http_{exc.status_code}",
                }
            },
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(
        _request: Request,
        exc: RequestValidationError,
    ) -> JSONResponse:
        first_error = exc.errors()[0] if exc.errors() else {}
        loc = ".".join(str(part) for part in first_error.get("loc", [])) or None
        message = first_error.get("msg", "Invalid request payload.")
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            content={
                "error": {
                    "message": message,
                    "type": "invalid_request_error",
                    "param": loc,
                    "code": "validation_error",
                }
            },
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_error(
        _request: Request,
        exc: Exception,
    ) -> JSONResponse:
        logger.exception("Unhandled application error: %s", exc)
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={
                "error": {
                    "message": "An unexpected internal server error occurred.",
                    "type": "server_error",
                    "param": None,
                    "code": "internal_server_error",
                }
            },
        )

    app.include_router(health.router)
    app.include_router(chat.router)
    app.include_router(routing.router)

    if resolved_settings.is_development:
        app.include_router(teams.router)
        app.include_router(providers.router)
        logger.info("Internal development endpoints enabled (teams, API keys, providers).")

    return app


app = create_app()
