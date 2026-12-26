from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.refund_agent.repositories.order_repository import OrderRepository
from app.refund_agent.tools.calculate_refund import (
    CALCULATE_REFUND_TOOL_DEFINITION,
    calculate_refund_tool,
)
from app.refund_agent.tools.check_refund_policy import (
    CHECK_REFUND_POLICY_TOOL_DEFINITION,
    check_refund_policy_tool,
)
from app.refund_agent.tools.get_order import GET_ORDER_TOOL_DEFINITION, get_order_tool
from app.refund_agent.tools.process_refund import (
    PROCESS_REFUND_TOOL_DEFINITION,
    process_refund_tool,
)

ToolHandler = Callable[
    [AsyncSession, OrderRepository, dict[str, Any]],
    Awaitable[tuple[bool, dict[str, Any]]],
]

REFUND_TOOL_DEFINITIONS: list[dict[str, Any]] = [
    GET_ORDER_TOOL_DEFINITION,
    CHECK_REFUND_POLICY_TOOL_DEFINITION,
    CALCULATE_REFUND_TOOL_DEFINITION,
    PROCESS_REFUND_TOOL_DEFINITION,
]

TOOL_HANDLERS: dict[str, ToolHandler] = {
    "get_order": get_order_tool,
    "check_refund_policy": check_refund_policy_tool,
    "calculate_refund": calculate_refund_tool,
    "process_refund": process_refund_tool,
}


async def execute_refund_tool(
    tool_name: str,
    arguments: dict[str, Any],
    *,
    session: AsyncSession,
    repository: OrderRepository,
) -> tuple[bool, dict[str, Any]]:
    """Validate and execute one local refund backend tool."""
    handler = TOOL_HANDLERS.get(tool_name)
    if handler is None:
        return False, {
            "error": "UNKNOWN_TOOL",
            "message": f"Tool '{tool_name}' is not registered.",
        }

    try:
        return await handler(session, repository, arguments)
    except ValidationError as exc:
        return False, {
            "error": "INVALID_TOOL_ARGUMENTS",
            "message": f"Invalid arguments for tool '{tool_name}': {exc.errors()[0].get('msg', 'validation failed')}",
        }
