from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.routes import (
    ab_routing,
    budgets,
    cache,
    chat,
    datasets,
    eval_hooks,
    evaluations,
    guardrails,
    health,
    mcp,
    observability,
    pricing,
    prompts,
    providers,
    rate_limits,
    refund_agent,
    routing,
    teams,
    traces,
    usage,
)
from app.cache.embedding_service import BaseEmbeddingProvider, build_embedding_provider
from app.cache.semantic_cache import SemanticCacheService
from app.core.config import Settings, get_settings
from app.core.errors import GatewayError
from app.core.logging import configure_logging
from app.core.redis import RedisManager
from app.database.connection import DatabaseManager
from app.evaluations.comparison_service import ComparisonService
from app.evaluations.dataset_service import DatasetService
from app.evaluations.evaluation_runner import EvaluationRunner
from app.evaluations.evaluation_service import EvaluationService
from app.gateway.circuit_breaker import CircuitBreaker, InMemoryCircuitBreakerBackend
from app.gateway.model_catalog import ModelCatalog
from app.gateway.orchestrator import GatewayOrchestrator
from app.gateway.retry import RetryPolicy
from app.gateway.router import GatewayRouter
from app.guardrails.guardrail_engine import GuardrailEngine
from app.observability.trace_analytics import TraceAnalyticsService
from app.observability.trace_publisher import TracePublisher
from app.prompts.prompt_service import PromptService
from app.providers.base import BaseLLMProvider
from app.providers.gemini_provider import GeminiProvider
from app.providers.groq_provider import GroqProvider
from app.providers.openai_provider import OpenAIProvider
from app.providers.registry import ProviderRegistry
from app.refund_agent.gateway_client import TomatoGatewayClient
from app.refund_agent.service import RefundAgentService
from app.services.budget_service import BudgetService
from app.services.cache_analytics_service import CacheAnalyticsService
from app.services.cost_calculation_service import CostCalculationService
from app.services.guardrail_audit_service import GuardrailAuditService
from app.services.rate_limit_service import InMemoryRateLimitBackend, RateLimitService
from app.services.token_usage_service import TokenUsageService
from app.services.tool_call_service import ToolCallService
from app.workers.trace_worker import TraceWorker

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
    rate_limit_service: RateLimitService | None = None,
    embedding_provider: BaseEmbeddingProvider | None = None,
    trace_publisher: TracePublisher | None = None,
    refund_gateway_client: TomatoGatewayClient | None = None,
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
        resolved_cost = CostCalculationService.from_settings(
            resolved_settings, resolved_catalog
        )
        resolved_budget = BudgetService(
            reservation_ttl_seconds=resolved_settings.budget_reservation_ttl_seconds
        )
        resolved_token_usage = TokenUsageService()

        if rate_limit_service is not None:
            resolved_rate_limit = rate_limit_service
        elif owns_redis:
            resolved_rate_limit = RateLimitService.from_redis(
                app.state.redis_manager,
                resolved_settings,
            )
        else:
            resolved_rate_limit = RateLimitService(
                backend=InMemoryRateLimitBackend(),
                default_rpm_limit=resolved_settings.default_api_key_rpm_limit,
                fail_open=resolved_settings.rate_limit_fail_open,
            )

        if db_ok:
            try:
                async with app.state.db_manager.session_factory() as session:
                    await resolved_cost.ensure_default_pricing_seeded(session)
                    await resolved_budget.recover_expired_reservations(session)
            except Exception as exc:
                logger.warning(
                    "Pricing seed / reservation recovery skipped on startup: %s",
                    exc,
                )

        resolved_embedding = embedding_provider or build_embedding_provider(
            resolved_settings
        )
        owns_embedding = embedding_provider is None
        resolved_cache = SemanticCacheService(
            settings=resolved_settings,
            embedding_provider=resolved_embedding,
        )
        resolved_cache_analytics = CacheAnalyticsService()
        resolved_guardrail_engine = GuardrailEngine(
            max_input_chars=resolved_settings.guardrail_max_input_chars
        )
        resolved_guardrail_audit = GuardrailAuditService()

        resolved_router = GatewayRouter(
            registry=app.state.provider_registry,
            catalog=resolved_catalog,
            circuit_breaker=resolved_cb,
            default_strategy=resolved_settings.gateway_default_routing_strategy,
        )
        app.state.model_catalog = resolved_catalog
        app.state.circuit_breaker = resolved_cb
        app.state.cost_service = resolved_cost
        app.state.budget_service = resolved_budget
        app.state.token_usage_service = resolved_token_usage
        app.state.rate_limit_service = resolved_rate_limit
        app.state.semantic_cache_service = resolved_cache
        app.state.cache_analytics_service = resolved_cache_analytics
        app.state.guardrail_engine = resolved_guardrail_engine
        app.state.guardrail_audit_service = resolved_guardrail_audit
        app.state.gateway_router = resolved_router
        resolved_trace_publisher = trace_publisher or TracePublisher.from_settings(
            resolved_settings,
            app.state.redis_manager if owns_redis else None,
        )
        app.state.trace_publisher = resolved_trace_publisher
        app.state.trace_analytics_service = TraceAnalyticsService()
        app.state.gateway_orchestrator = GatewayOrchestrator(
            registry=app.state.provider_registry,
            catalog=resolved_catalog,
            router=resolved_router,
            retry_policy=resolved_retry,
            circuit_breaker=resolved_cb,
            tool_call_service=ToolCallService(),
            settings=resolved_settings,
            db_manager=app.state.db_manager,
            cost_service=resolved_cost,
            budget_service=resolved_budget,
            token_usage_service=resolved_token_usage,
            semantic_cache=resolved_cache,
            guardrail_engine=resolved_guardrail_engine,
            guardrail_audit_service=resolved_guardrail_audit,
            trace_publisher=resolved_trace_publisher,
        )
        resolved_prompt_service = PromptService()
        resolved_dataset_service = DatasetService(
            max_upload_bytes=resolved_settings.eval_max_upload_bytes,
            max_rows=resolved_settings.eval_max_dataset_rows,
        )
        resolved_eval_service = EvaluationService(
            settings=resolved_settings,
            registry=app.state.provider_registry,
        )
        resolved_eval_runner = EvaluationRunner(
            settings=resolved_settings,
            db_manager=app.state.db_manager,
            orchestrator=app.state.gateway_orchestrator,
            prompt_service=resolved_prompt_service,
            redis_manager=app.state.redis_manager,
        )
        app.state.prompt_service = resolved_prompt_service
        app.state.dataset_service = resolved_dataset_service
        app.state.evaluation_service = resolved_eval_service
        app.state.evaluation_runner = resolved_eval_runner
        app.state.comparison_service = ComparisonService()

        resolved_refund_gateway = refund_gateway_client or TomatoGatewayClient(
            base_url=resolved_settings.tomato_gateway_url,
            timeout_seconds=resolved_settings.refund_agent_timeout_seconds,
        )
        owns_refund_gateway = refund_gateway_client is None
        resolved_refund_service = RefundAgentService(
            settings=resolved_settings,
            gateway_client=resolved_refund_gateway,
        )
        app.state.refund_agent_service = resolved_refund_service

        embedded_worker: TraceWorker | None = None
        embedded_worker_task: asyncio.Task[None] | None = None
        embedded_worker_redis: RedisManager | None = None

        if (
            resolved_settings.trace_worker_embedded
            and resolved_settings.trace_stream_enabled
            and db_ok
            and owns_redis
        ):
            embedded_worker_redis = RedisManager(resolved_settings)
            await embedded_worker_redis.connect(
                socket_timeout=(resolved_settings.trace_worker_block_ms / 1000.0) + 10.0
            )
            worker_redis_ok, _worker_redis_err = await embedded_worker_redis.check_connectivity()
            if worker_redis_ok:
                embedded_worker = TraceWorker(
                    settings=resolved_settings,
                    db_manager=app.state.db_manager,
                    redis_manager=embedded_worker_redis,
                )

                async def _supervise_embedded_worker(worker: TraceWorker) -> None:
                    try:
                        await worker.run_forever()
                    except asyncio.CancelledError:
                        raise
                    except Exception:
                        logger.exception("Embedded trace worker exited unexpectedly.")

                embedded_worker_task = asyncio.create_task(
                    _supervise_embedded_worker(embedded_worker),
                    name="tomato-embedded-trace-worker",
                )
                logger.info(
                    "Embedded trace worker started (block_ms=%d).",
                    resolved_settings.trace_worker_block_ms,
                )
            else:
                await embedded_worker_redis.close()
                embedded_worker_redis = None
                logger.warning("Embedded trace worker skipped: Redis unavailable.")

        app.state.embedded_trace_worker = embedded_worker
        app.state.embedded_trace_worker_task = embedded_worker_task

        logger.info(
            "Started %s v%s (env=%s, providers=%s, chaos=%s, cache=%s, emb=%s, refund_agent=%s, eval_api=%s, embedded_worker=%s, admin_api=%s)",
            resolved_settings.app_name,
            resolved_settings.app_version,
            resolved_settings.environment,
            ",".join(app.state.provider_registry.list_providers()),
            resolved_settings.tomato_chaos_enabled,
            resolved_settings.semantic_cache_enabled,
            resolved_embedding.model_name,
            resolved_settings.refund_agent_enabled,
            resolved_settings.eval_api_enabled,
            embedded_worker_task is not None,
            resolved_settings.admin_api_enabled,
        )

        try:
            yield
        finally:
            if embedded_worker is not None:
                embedded_worker.request_stop()
            if embedded_worker_task is not None:
                try:
                    await asyncio.wait_for(embedded_worker_task, timeout=10.0)
                except asyncio.TimeoutError:
                    embedded_worker_task.cancel()
                    with suppress(asyncio.CancelledError):
                        await embedded_worker_task
                except asyncio.CancelledError:
                    pass
            if embedded_worker_redis is not None:
                await embedded_worker_redis.close()
            await resolved_eval_runner.shutdown()
            if owns_refund_gateway:
                await resolved_refund_service.close()
            if owns_embedding:
                await resolved_embedding.close()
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
        description="Enterprise-grade LLM Gateway (Phase 6: Observability & Distributed Tracing).",
        lifespan=lifespan,
    )

    if resolved_settings.cors_origin_list:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=resolved_settings.cors_origin_list,
            allow_credentials=False,
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
            allow_headers=[
                "Authorization",
                "Content-Type",
                "X-Tomato-Strategy",
                "X-Tomato-Chaos",
                "X-Tomato-Actor",
                "X-Tomato-Admin-Key",
                "X-Tomato-AB-Key",
            ],
            expose_headers=[
                "X-Tomato-Request-Id",
                "X-Tomato-Provider",
                "X-Tomato-Model",
                "X-Tomato-Strategy",
                "X-Tomato-Attempts",
                "X-Tomato-Fallback-Used",
                "X-Tomato-Chaos-Triggered",
                "X-Tomato-Cache",
                "X-Tomato-Cache-Similarity",
                "X-Tomato-PII-Redacted",
                "X-Tomato-JSON-Repaired",
                "X-Tomato-Prompt-Id",
                "X-Tomato-Prompt-Version",
                "X-Tomato-Prompt-Version-Id",
                "X-Tomato-Eval-Run-Id",
                "X-Tomato-AB-Experiment",
                "X-Tomato-AB-Variant",
                "X-RateLimit-Limit",
                "X-RateLimit-Remaining",
                "X-RateLimit-Reset",
                "Retry-After",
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
            headers=exc.headers or None,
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
    app.include_router(usage.router)
    app.include_router(budgets.router)
    app.include_router(rate_limits.router)
    app.include_router(pricing.router)
    app.include_router(cache.router)
    app.include_router(guardrails.router)
    app.include_router(prompts.router)
    app.include_router(datasets.router)
    app.include_router(evaluations.router)
    app.include_router(traces.router)
    app.include_router(observability.router)
    app.include_router(refund_agent.router)
    app.include_router(ab_routing.router)
    app.include_router(mcp.router)

    if resolved_settings.eval_api_enabled:
        app.include_router(eval_hooks.router)
        logger.info("Evaluator hook endpoints enabled (/api/eval/team, /api/eval/providers).")

    app.include_router(teams.router)
    app.include_router(providers.router)
    logger.info(
        "Admin control plane endpoints enabled (environment=%s).",
        resolved_settings.environment,
    )

    return app


app = create_app()
