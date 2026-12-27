from __future__ import annotations

import ssl
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

_UNSUPPORTED_ASYNCPG_QUERY_PARAMS = frozenset({"sslmode", "channel_binding", "ssl"})


def normalize_async_database_url(raw_url: str) -> str:
    """Normalize PostgreSQL URLs to the SQLAlchemy asyncpg driver scheme.

    Preserves percent-encoded characters in usernames/passwords without decoding.
    """
    cleaned = raw_url.strip()
    if cleaned.startswith("postgres://"):
        return "postgresql+asyncpg://" + cleaned[len("postgres://") :]
    if cleaned.startswith("postgresql://"):
        return "postgresql+asyncpg://" + cleaned[len("postgresql://") :]
    return cleaned


def _build_ssl_context(*, verify_hostname: bool = True) -> ssl.SSLContext:
    ctx = ssl.create_default_context()
    if not verify_hostname:
        ctx.check_hostname = False
    return ctx


def prepare_async_database_url(raw_url: str) -> tuple[str, dict[str, Any]]:
    """Return an asyncpg-safe database URL and SQLAlchemy ``connect_args``.

    Neon and standard libpq URLs often include ``sslmode=require`` and
    ``channel_binding=require`` query parameters that ``asyncpg.connect()`` rejects.
    This helper converts SSL intent into ``connect_args["ssl"]`` and strips
    unsupported query parameters while preserving percent-encoded credentials.
    """
    normalized = normalize_async_database_url(raw_url)
    if not normalized.startswith("postgresql+asyncpg://"):
        return normalized, {}

    parts = urlsplit(normalized)
    pairs = parse_qsl(parts.query, keep_blank_values=True)

    sslmode: str | None = None
    ssl_flag: str | None = None
    filtered_pairs: list[tuple[str, str]] = []

    for key, value in pairs:
        lowered = key.strip().lower()
        if lowered == "sslmode":
            sslmode = value.strip().lower()
        elif lowered == "ssl":
            ssl_flag = value.strip().lower()
        elif lowered in _UNSUPPORTED_ASYNCPG_QUERY_PARAMS:
            continue
        else:
            filtered_pairs.append((key, value))

    connect_args: dict[str, Any] = {}
    if sslmode is not None:
        if sslmode == "disable":
            connect_args["ssl"] = False
        elif sslmode in {"require", "verify-full"}:
            connect_args["ssl"] = _build_ssl_context(verify_hostname=True)
        elif sslmode == "verify-ca":
            connect_args["ssl"] = _build_ssl_context(verify_hostname=False)
        elif sslmode in {"allow", "prefer"}:
            connect_args["ssl"] = _build_ssl_context(verify_hostname=True)
        else:
            raise ValueError(f"Unsupported sslmode value in DATABASE_URL: {sslmode}")
    elif ssl_flag is not None:
        if ssl_flag in {"false", "0", "disable", "no"}:
            connect_args["ssl"] = False
        elif ssl_flag in {"true", "1", "require", "yes"}:
            connect_args["ssl"] = _build_ssl_context(verify_hostname=True)
        else:
            raise ValueError(f"Unsupported ssl value in DATABASE_URL: {ssl_flag}")

    clean_query = urlencode(filtered_pairs, doseq=True)
    clean_url = urlunsplit(
        (parts.scheme, parts.netloc, parts.path, clean_query, parts.fragment)
    )
    return clean_url, connect_args


def redact_database_url(raw_url: str) -> str:
    """Return a credential-safe representation of a database URL for logs."""
    try:
        parts = urlsplit(raw_url.strip())
    except Exception:
        return "<invalid-database-url>"
    host = parts.hostname or ""
    port = f":{parts.port}" if parts.port else ""
    if parts.username or parts.password:
        netloc = f"***:***@{host}{port}"
    else:
        netloc = f"{host}{port}"
    return urlunsplit((parts.scheme, netloc, parts.path, "", ""))
