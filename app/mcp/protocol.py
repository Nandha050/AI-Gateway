from __future__ import annotations

import json
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.gateway.circuit_breaker import CircuitBreaker
from app.mcp.tools import MCP_TOOLS, execute_mcp_tool
from app.providers.registry import ProviderRegistry

MCP_PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO = {"name": "tomato-ai-platform-mcp", "version": "1.0.0"}


def _ok(msg_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": msg_id, "result": result}


def _err(msg_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}}


async def handle_jsonrpc_message(
    payload: dict[str, Any],
    *,
    session: AsyncSession,
    registry: ProviderRegistry,
    circuit_breaker: CircuitBreaker,
) -> dict[str, Any] | None:
    """Handle one standard MCP JSON-RPC 2.0 message.

    Returns ``None`` for notifications (messages without ``id``).
    """
    method = payload.get("method")
    msg_id = payload.get("id")
    params = payload.get("params") or {}

    if not isinstance(method, str):
        return _err(msg_id, -32600, "Invalid Request: missing 'method'.")

    # Notifications do not receive a JSON-RPC response.
    if msg_id is None and method.startswith("notifications/"):
        return None

    if method == "initialize":
        return _ok(
            msg_id,
            {
                "protocolVersion": MCP_PROTOCOL_VERSION,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": SERVER_INFO,
            },
        )

    if method == "ping":
        return _ok(msg_id, {})

    if method == "tools/list":
        return _ok(msg_id, {"tools": MCP_TOOLS})

    if method == "tools/call":
        tool_name = params.get("name")
        arguments = params.get("arguments") or {}
        if not isinstance(tool_name, str):
            return _err(msg_id, -32602, "Invalid params: 'name' must be a string.")
        try:
            result = await execute_mcp_tool(
                tool_name,
                arguments,
                session=session,
                registry=registry,
                circuit_breaker=circuit_breaker,
            )
            return _ok(
                msg_id,
                {
                    "content": [{"type": "text", "text": json.dumps(result, ensure_ascii=False)}],
                    "structuredContent": result,
                    "isError": False,
                },
            )
        except ValueError as exc:
            return _ok(
                msg_id,
                {
                    "content": [{"type": "text", "text": str(exc)}],
                    "isError": True,
                },
            )
        except Exception as exc:
            return _err(msg_id, -32603, f"Internal MCP tool error: {exc}")

    return _err(msg_id, -32601, f"Method not found: '{method}'.")
