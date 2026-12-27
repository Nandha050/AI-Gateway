from __future__ import annotations

import asyncio
import json
import sys

from app.core.config import get_settings
from app.core.redis import RedisManager
from app.database.connection import DatabaseManager
from app.gateway.circuit_breaker import CircuitBreaker
from app.main import build_default_registry
from app.mcp.protocol import handle_jsonrpc_message


async def run_stdio_server() -> None:
    """Run the Tomato AI Platform MCP server over stdio (JSON-RPC 2.0)."""
    settings = get_settings()
    db_manager = DatabaseManager(settings)
    redis_manager = RedisManager(settings)
    await redis_manager.connect()
    registry = build_default_registry(settings)
    circuit_breaker = CircuitBreaker.from_redis(redis_manager, settings)

    try:
        for line in sys.stdin:
            raw = line.strip()
            if not raw:
                continue
            try:
                payload = json.loads(raw)
            except json.JSONDecodeError as exc:
                err = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": f"Parse error: {exc}"}}
                sys.stdout.write(json.dumps(err) + "\n")
                sys.stdout.flush()
                continue

            async with db_manager.session_factory() as session:
                response = await handle_jsonrpc_message(
                    payload,
                    session=session,
                    registry=registry,
                    circuit_breaker=circuit_breaker,
                )
            if response is not None:
                sys.stdout.write(json.dumps(response, ensure_ascii=False) + "\n")
                sys.stdout.flush()
    finally:
        await registry.close_all()
        await redis_manager.close()
        await db_manager.close()


if __name__ == "__main__":
    asyncio.run(run_stdio_server())
