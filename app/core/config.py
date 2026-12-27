from __future__ import annotations

from decimal import Decimal
from functools import lru_cache
from typing import Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

Environment = Literal["development", "staging", "production", "test"]
RoutingStrategyName = Literal["cheapest", "fastest", "best_quality"]


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    app_name: str = Field(default="Tomato AI Platform", alias="APP_NAME")
    app_version: str = "0.1.0"
    environment: Environment = Field(default="development", alias="ENVIRONMENT")
    debug: bool = Field(default=False, alias="DEBUG")
    log_level: str = Field(default="INFO", alias="LOG_LEVEL")

    # Database
    database_url: str = Field(
        default="postgresql+asyncpg://postgres:postgres@localhost:5432/tomato_ai",
        alias="DATABASE_URL",
    )
    db_pool_size: int = Field(default=5, ge=1, le=100, alias="DB_POOL_SIZE")
    db_max_overflow: int = Field(default=5, ge=0, le=100, alias="DB_MAX_OVERFLOW")

    # Redis
    redis_url: str = Field(
        default="redis://localhost:6379/0",
        alias="REDIS_URL",
    )

    # OpenAI
    openai_api_key: str = Field(default="", alias="OPENAI_API_KEY")
    openai_model: str = Field(default="gpt-4o-mini", alias="OPENAI_MODEL")
    openai_base_url: str = Field(
        default="https://api.openai.com/v1",
        alias="OPENAI_BASE_URL",
    )

    # Gemini
    gemini_api_key: str = Field(default="", alias="GEMINI_API_KEY")
    gemini_model: str = Field(default="gemini-3.5-flash-lite", alias="GEMINI_MODEL")
    gemini_base_url: str = Field(
        default="https://generativelanguage.googleapis.com/v1beta",
        alias="GEMINI_BASE_URL",
    )

    # Groq (optional OpenAI-compatible provider; no hardcoded model default)
    groq_api_key: str = Field(default="", alias="GROQ_API_KEY")
    groq_model: str = Field(default="", alias="GROQ_MODEL")
    groq_base_url: str = Field(
        default="https://api.groq.com/openai/v1",
        alias="GROQ_BASE_URL",
    )

    # HTTP Client
    request_timeout_seconds: float = Field(
        default=60.0,
        gt=0,
        le=600,
        alias="REQUEST_TIMEOUT_SECONDS",
    )

    # Gateway Routing, Retry & Resilience (Phase 2)
    gateway_default_routing_strategy: RoutingStrategyName = Field(
        default="cheapest",
        alias="GATEWAY_DEFAULT_ROUTING_STRATEGY",
    )
    gateway_max_retries: int = Field(
        default=2,
        ge=0,
        le=10,
        alias="GATEWAY_MAX_RETRIES",
    )
    gateway_retry_base_delay: float = Field(
        default=0.5,
        ge=0.0,
        le=30.0,
        alias="GATEWAY_RETRY_BASE_DELAY",
    )
    gateway_retry_max_delay: float = Field(
        default=5.0,
        ge=0.0,
        le=120.0,
        alias="GATEWAY_RETRY_MAX_DELAY",
    )

    # Circuit Breaker
    circuit_breaker_failure_threshold: int = Field(
        default=5,
        ge=1,
        le=100,
        alias="CIRCUIT_BREAKER_FAILURE_THRESHOLD",
    )
    circuit_breaker_recovery_timeout: float = Field(
        default=30.0,
        gt=0.0,
        le=3600.0,
        alias="CIRCUIT_BREAKER_RECOVERY_TIMEOUT",
    )
    circuit_breaker_half_open_requests: int = Field(
        default=1,
        ge=1,
        le=20,
        alias="CIRCUIT_BREAKER_HALF_OPEN_REQUESTS",
    )

    # Chaos Testing (disabled by default; enable only for controlled evaluation)
    tomato_chaos_enabled: bool = Field(
        default=False,
        alias="TOMATO_CHAOS_ENABLED",
    )

    # CORS for standalone developer frontend
    cors_origins: str = Field(
        default="http://localhost:5173,http://127.0.0.1:5173,http://localhost:3000",
        alias="CORS_ORIGINS",
    )

    # Phase 3: Cost Management, Budgets & Rate Limiting
    usd_to_inr_rate: Decimal = Field(
        default=Decimal("84.00"),
        gt=Decimal("0"),
        alias="USD_TO_INR_RATE",
    )
    default_api_key_rpm_limit: int = Field(
        default=60,
        ge=1,
        le=100_000,
        alias="DEFAULT_API_KEY_RPM_LIMIT",
    )
    rate_limit_fail_open: bool = Field(
        default=True,
        alias="RATE_LIMIT_FAIL_OPEN",
    )
    budget_reservation_ttl_seconds: int = Field(
        default=300,
        ge=30,
        le=3600,
        alias="BUDGET_RESERVATION_TTL_SECONDS",
    )
    budget_default_output_estimate_tokens: int = Field(
        default=512,
        ge=1,
        le=32_000,
        alias="BUDGET_DEFAULT_OUTPUT_ESTIMATE_TOKENS",
    )

    # Phase 4: Semantic Cache & AI Guardrails
    semantic_cache_enabled: bool = Field(
        default=True,
        alias="SEMANTIC_CACHE_ENABLED",
    )
    semantic_cache_similarity_threshold: float = Field(
        default=0.92,
        ge=0.0,
        le=1.0,
        alias="SEMANTIC_CACHE_SIMILARITY_THRESHOLD",
    )
    semantic_cache_ttl_seconds: int = Field(
        default=3600,
        ge=1,
        le=2_592_000,
        alias="SEMANTIC_CACHE_TTL_SECONDS",
    )
    semantic_cache_fail_open: bool = Field(
        default=True,
        alias="SEMANTIC_CACHE_FAIL_OPEN",
    )
    embedding_provider: Literal["gemini", "openai"] = Field(
        default="gemini",
        alias="EMBEDDING_PROVIDER",
    )
    embedding_model: str = Field(
        default="gemini-embedding-001",
        alias="EMBEDDING_MODEL",
    )
    embedding_dimensions: int = Field(
        default=768,
        ge=64,
        le=3072,
        alias="EMBEDDING_DIMENSIONS",
    )
    guardrail_max_input_chars: int = Field(
        default=100_000,
        ge=100,
        le=2_000_000,
        alias="GUARDRAIL_MAX_INPUT_CHARS",
    )
    guardrail_fail_closed: bool = Field(
        default=True,
        alias="GUARDRAIL_FAIL_CLOSED",
    )

    # Phase 5: Prompt Registry & Evaluation Engine
    eval_max_concurrency: int = Field(
        default=4,
        ge=1,
        le=32,
        alias="EVAL_MAX_CONCURRENCY",
    )
    eval_case_timeout_seconds: float = Field(
        default=60.0,
        gt=0.0,
        le=600.0,
        alias="EVAL_CASE_TIMEOUT_SECONDS",
    )
    eval_max_upload_bytes: int = Field(
        default=5_242_880,
        ge=1024,
        le=52_428_800,
        alias="EVAL_MAX_UPLOAD_BYTES",
    )
    eval_max_dataset_rows: int = Field(
        default=1000,
        ge=1,
        le=10_000,
        alias="EVAL_MAX_DATASET_ROWS",
    )
    eval_default_spending_limit_inr: Decimal = Field(
        default=Decimal("500.00"),
        ge=Decimal("0"),
        alias="EVAL_DEFAULT_SPENDING_LIMIT_INR",
    )
    eval_cache_enabled: bool = Field(
        default=False,
        alias="EVAL_CACHE_ENABLED",
    )
    eval_llm_judge_model: str = Field(
        default="",
        alias="EVAL_LLM_JUDGE_MODEL",
    )

    # Phase 6: Observability & Distributed Tracing (Redis Streams)
    trace_stream_enabled: bool = Field(
        default=True,
        alias="TRACE_STREAM_ENABLED",
    )
    trace_stream_name: str = Field(
        default="tomato:trace:events",
        alias="TRACE_STREAM_NAME",
    )
    trace_dlq_stream_name: str = Field(
        default="tomato:trace:dlq",
        alias="TRACE_DLQ_STREAM_NAME",
    )
    trace_consumer_group: str = Field(
        default="tomato-trace-workers",
        alias="TRACE_CONSUMER_GROUP",
    )
    trace_worker_batch_size: int = Field(
        default=100,
        ge=1,
        le=1000,
        alias="TRACE_WORKER_BATCH_SIZE",
    )
    trace_worker_block_ms: int = Field(
        default=30_000,
        ge=100,
        le=60_000,
        alias="TRACE_WORKER_BLOCK_MS",
    )
    trace_worker_embedded: bool = Field(
        default=False,
        alias="TRACE_WORKER_EMBEDDED",
    )
    trace_worker_max_retries: int = Field(
        default=5,
        ge=1,
        le=50,
        alias="TRACE_WORKER_MAX_RETRIES",
    )
    trace_worker_claim_idle_ms: int = Field(
        default=30_000,
        ge=1000,
        le=600_000,
        alias="TRACE_WORKER_CLAIM_IDLE_MS",
    )
    trace_publish_timeout_ms: int = Field(
        default=100,
        ge=10,
        le=5000,
        alias="TRACE_PUBLISH_TIMEOUT_MS",
    )
    trace_retention_days: int = Field(
        default=30,
        ge=1,
        le=3650,
        alias="TRACE_RETENTION_DAYS",
    )

    # Phase 7: Refund Resolution Agent (M8) & Evaluator Hooks
    refund_agent_enabled: bool = Field(
        default=True,
        alias="REFUND_AGENT_ENABLED",
    )
    tomato_gateway_url: str = Field(
        default="http://localhost:8000",
        alias="TOMATO_GATEWAY_URL",
    )
    refund_agent_api_key: str = Field(
        default="",
        alias="REFUND_AGENT_API_KEY",
    )
    refund_agent_model: str = Field(
        default="auto",
        alias="REFUND_AGENT_MODEL",
    )
    refund_agent_max_iterations: int = Field(
        default=8,
        ge=1,
        le=20,
        alias="REFUND_AGENT_MAX_ITERATIONS",
    )
    refund_agent_timeout_seconds: float = Field(
        default=60.0,
        gt=0.0,
        le=300.0,
        alias="REFUND_AGENT_TIMEOUT_SECONDS",
    )
    eval_api_enabled: bool = Field(
        default=False,
        alias="EVAL_API_ENABLED",
    )

    # Security & Optional Admin API
    api_key_pepper: str = Field(default="", alias="API_KEY_PEPPER")
    admin_api_enabled: bool = Field(default=False, alias="ADMIN_API_ENABLED")
    admin_api_key: str = Field(default="", alias="ADMIN_API_KEY")

    @field_validator("database_url")
    @classmethod
    def validate_database_url(cls, value: str) -> str:
        from app.database.db_url import normalize_async_database_url

        cleaned = value.strip()
        if not cleaned:
            raise ValueError("DATABASE_URL must not be empty.")
        normalized = normalize_async_database_url(cleaned)
        allowed = ("postgresql+asyncpg://", "sqlite+aiosqlite://")
        if not normalized.startswith(allowed):
            raise ValueError(
                f"DATABASE_URL must start with one of {allowed} (or postgresql:// / postgres://)."
            )
        return normalized

    @field_validator("redis_url")
    @classmethod
    def validate_redis_url(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("REDIS_URL must not be empty.")
        if not cleaned.startswith(("redis://", "rediss://", "unix://")):
            raise ValueError("REDIS_URL must use redis://, rediss://, or unix://.")
        return cleaned

    @field_validator("log_level")
    @classmethod
    def normalize_log_level(cls, value: str) -> str:
        level = value.strip().upper()
        if level not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
            raise ValueError(f"Unsupported LOG_LEVEL: {value}")
        return level

    @field_validator("openai_base_url", "gemini_base_url", "groq_base_url", "tomato_gateway_url")
    @classmethod
    def strip_trailing_slash(cls, value: str) -> str:
        return value.strip().rstrip("/")

    @model_validator(mode="after")
    def validate_production_security(self) -> "Settings":
        if self.environment == "production" and not self.api_key_pepper.strip():
            raise ValueError("API_KEY_PEPPER must be set in production.")
        if self.environment == "production" and self.debug:
            raise ValueError("DEBUG must be false in production.")
        if self.admin_api_enabled and not self.admin_api_key.strip():
            raise ValueError("ADMIN_API_KEY must be set when ADMIN_API_ENABLED=true.")
        return self

    @property
    def is_development(self) -> bool:
        return self.environment == "development"

    @property
    def groq_configured(self) -> bool:
        return bool(self.groq_api_key.strip() and self.groq_model.strip())

    @property
    def cors_origin_list(self) -> list[str]:
        return [item.strip() for item in self.cors_origins.split(",") if item.strip()]


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached application settings instance."""
    return Settings()
