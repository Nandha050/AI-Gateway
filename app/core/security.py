from __future__ import annotations

import hashlib
import hmac
import secrets
from dataclasses import dataclass

API_KEY_PREFIX = "tai_"
API_KEY_DISPLAY_PREFIX_LENGTH = 12


@dataclass(frozen=True)
class GeneratedApiKey:
    """Generated API key bundle. Only key_hash and key_prefix should be stored."""

    raw_key: str
    key_hash: str
    key_prefix: str


def hash_api_key(raw_key: str, pepper: str = "") -> str:
    """Compute SHA-256 hex digest of an API key combined with optional server pepper."""
    material = f"{pepper}{raw_key}".encode("utf-8")
    return hashlib.sha256(material).hexdigest()


def verify_api_key_hash(raw_key: str, stored_hash: str, pepper: str = "") -> bool:
    """Verify a raw API key against a stored SHA-256 hash using constant-time comparison."""
    computed = hash_api_key(raw_key, pepper=pepper)
    return hmac.compare_digest(computed, stored_hash)


def generate_api_key(pepper: str = "") -> GeneratedApiKey:
    """Generate a cryptographically secure API key and its SHA-256 hash."""
    secret_part = secrets.token_urlsafe(32)
    raw_key = f"{API_KEY_PREFIX}{secret_part}"
    return GeneratedApiKey(
        raw_key=raw_key,
        key_hash=hash_api_key(raw_key, pepper=pepper),
        key_prefix=raw_key[:API_KEY_DISPLAY_PREFIX_LENGTH],
    )


def extract_bearer_token(authorization: str | None) -> str | None:
    """Extract token from an Authorization: Bearer <token> header."""
    if not authorization:
        return None
    parts = authorization.strip().split(" ", 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return None
    token = parts[1].strip()
    return token or None
