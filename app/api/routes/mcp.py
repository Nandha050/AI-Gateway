from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import get_circuit_breaker, get_db_session, get_provider_registry
from app.gateway.circuit_breaker import CircuitBreaker
from app.mcp.protocol import MCP_PROTOCOL_VERSION, SERVER_INFO, handle_jsonrpc_message
from app.mcp.tools import MCP_TOOLS
from app.providers.registry import ProviderRegistry

router = APIRouter(tags=["MCP Server"])


@router.get("/mcp")
async def mcp_discovery() -> dict[str, Any]:
    """Discover MCP server metadata and available read-only platform tools."""
    return {
        "serverInfo": SERVER_INFO,
        "protocolVersion": MCP_PROTOCOL_VERSION,
        "transport": "streamable-http-jsonrpc",
        "stdio_command": "python -m app.mcp.server",
        "tools": [t["name"] for t in MCP_TOOLS],
    }


@router.post("/mcp")
async def mcp_jsonrpc_endpoint(
    payload: dict[str, Any],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    registry: Annotated[ProviderRegistry, Depends(get_provider_registry)],
    circuit_breaker: Annotated[CircuitBreaker, Depends(get_circuit_breaker)],
) -> Any:
    """Standard MCP JSON-RPC 2.0 endpoint (initialize, tools/list, tools/call)."""
    result = await handle_jsonrpc_message(
        payload,
        session=session,
        registry=registry,
        circuit_breaker=circuit_breaker,
    )
    if result is None:
        return Response(status_code=status.HTTP_202_ACCEPTED)
    return result
