from __future__ import annotations

import logging
from dataclasses import dataclass

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ChaosDirective:
    """Parsed per-request chaos instruction."""

    fail_provider: str | None = None

    @property
    def active(self) -> bool:
        return self.fail_provider is not None

    def should_fail(self, provider_name: str) -> bool:
        return self.fail_provider is not None and self.fail_provider == provider_name.lower()


def parse_chaos_header(
    header_value: str | None,
    *,
    chaos_enabled: bool,
) -> ChaosDirective:
    """Parse X-Tomato-Chaos header (e.g. 'fail-provider=gemini').

    Chaos testing is strictly gated behind TOMATO_CHAOS_ENABLED=true so
    unauthorized callers cannot trigger forced failures in production.
    """
    if not header_value or not header_value.strip():
        return ChaosDirective()

    if not chaos_enabled:
        logger.warning(
            "Ignoring X-Tomato-Chaos header because TOMATO_CHAOS_ENABLED is false."
        )
        return ChaosDirective()

    raw = header_value.strip()
    for part in raw.split(","):
        token = part.strip()
        if not token or "=" not in token:
            continue
        key, value = token.split("=", 1)
        if key.strip().lower() == "fail-provider":
            provider = value.strip().lower()
            if provider:
                logger.info("Chaos directive active: fail-provider=%s", provider)
                return ChaosDirective(fail_provider=provider)

    logger.warning("Ignoring unrecognized X-Tomato-Chaos header value.")
    return ChaosDirective()
