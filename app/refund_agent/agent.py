from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.refund_agent.gateway_client import TomatoGatewayClient
from app.refund_agent.prompts import REFUND_AGENT_SYSTEM_PROMPT
from app.refund_agent.repositories.order_repository import OrderRepository
from app.refund_agent.schemas import (
    GatewayRoundRecord,
    OrderPublicDetails,
    RefundAgentChatResponse,
    RefundChatMessage,
    ToolExecutionRecord,
)
from app.refund_agent.tools import REFUND_TOOL_DEFINITIONS, execute_refund_tool

logger = logging.getLogger(__name__)


@dataclass
class _WorkflowState:
    """Defense-in-depth tracker ensuring required verification steps run in order."""

    fetched_orders: set[str] = field(default_factory=set)
    eligible_orders: set[str] = field(default_factory=set)
    calculated_amounts: dict[str, Decimal] = field(default_factory=dict)
    refunded_orders: set[str] = field(default_factory=set)
    last_order_id: str | None = None
    last_refund_status: str | None = None
    last_refund_amount: Decimal | None = None
    last_currency: str | None = "INR"
    last_process_succeeded: bool = False
    last_process_failed: bool = False
    last_process_error: str | None = None
    policy_rejected: bool = False


class RefundResolutionAgent:
    """Tool-using AI agent that resolves refund requests solely through Tomato Gateway."""

    def __init__(
        self,
        *,
        gateway_client: TomatoGatewayClient,
        repository: OrderRepository | None = None,
        max_iterations: int = 8,
    ) -> None:
        self._gateway = gateway_client
        self._repository = repository or OrderRepository()
        self._max_iterations = max(1, max_iterations)

    @staticmethod
    def _parse_tool_arguments(raw_args: str | None) -> tuple[dict[str, Any] | None, str | None]:
        try:
            parsed = json.loads(raw_args or "{}")
        except ValueError as exc:
            return None, f"Malformed JSON tool arguments: {exc}"
        if not isinstance(parsed, dict):
            return None, "Tool arguments must be a JSON object."
        return parsed, None

    @staticmethod
    def _check_prerequisites(
        tool_name: str,
        args: dict[str, Any],
        state: _WorkflowState,
    ) -> dict[str, Any] | None:
        raw_oid = args.get("order_id")
        if not isinstance(raw_oid, str) or not raw_oid.strip():
            return None
        oid = raw_oid.strip().upper()

        if tool_name == "check_refund_policy" and oid not in state.fetched_orders:
            return {
                "error": "PREREQUISITE_NOT_MET",
                "order_id": oid,
                "message": "You must call get_order before check_refund_policy.",
            }
        if tool_name == "calculate_refund":
            if oid not in state.fetched_orders:
                return {
                    "error": "PREREQUISITE_NOT_MET",
                    "order_id": oid,
                    "message": "You must call get_order before calculate_refund.",
                }
            if oid not in state.eligible_orders:
                return {
                    "error": "PREREQUISITE_NOT_MET",
                    "order_id": oid,
                    "message": "Order has not passed check_refund_policy with eligible=true.",
                }
        if tool_name == "process_refund":
            if oid not in state.fetched_orders:
                return {
                    "success": False,
                    "error": "PREREQUISITE_NOT_MET",
                    "order_id": oid,
                    "message": "You must call get_order before process_refund.",
                }
            if oid not in state.eligible_orders:
                return {
                    "success": False,
                    "error": "PREREQUISITE_NOT_MET",
                    "order_id": oid,
                    "message": "Order has not passed check_refund_policy with eligible=true.",
                }
            if oid not in state.calculated_amounts:
                return {
                    "success": False,
                    "error": "PREREQUISITE_NOT_MET",
                    "order_id": oid,
                    "message": "You must call calculate_refund before process_refund.",
                }
        return None

    @staticmethod
    def _update_state(
        tool_name: str,
        ok: bool,
        result: dict[str, Any],
        state: _WorkflowState,
    ) -> None:
        oid_raw = result.get("order_id")
        oid = str(oid_raw).strip().upper() if oid_raw else None
        if oid:
            state.last_order_id = oid

        if tool_name == "get_order" and ok and oid:
            state.fetched_orders.add(oid)
            if result.get("refund_status"):
                state.last_refund_status = str(result["refund_status"])
            if result.get("refund_amount") is not None:
                state.last_refund_amount = Decimal(str(result["refund_amount"]))
            if result.get("currency"):
                state.last_currency = str(result["currency"])

        elif tool_name == "check_refund_policy" and oid:
            if ok and result.get("eligible") is True:
                state.eligible_orders.add(oid)
            elif result.get("eligible") is False:
                state.policy_rejected = True
                if result.get("error") == "ALREADY_REFUNDED":
                    state.last_refund_status = "refunded"
                elif result.get("error") == "REFUND_IN_PROGRESS":
                    state.last_refund_status = "processing"
                elif state.last_refund_status in (None, "none"):
                    state.last_refund_status = "rejected"

        elif tool_name == "calculate_refund" and ok and oid:
            if result.get("refund_amount") is not None:
                amt = Decimal(str(result["refund_amount"]))
                state.calculated_amounts[oid] = amt
                state.last_refund_amount = amt
            if result.get("currency"):
                state.last_currency = str(result["currency"])

        elif tool_name == "process_refund":
            if ok and result.get("success") is True and oid:
                state.refunded_orders.add(oid)
                state.last_process_succeeded = True
                state.last_refund_status = str(result.get("refund_status") or "refunded")
                if result.get("refund_amount") is not None:
                    state.last_refund_amount = Decimal(str(result["refund_amount"]))
                if result.get("currency"):
                    state.last_currency = str(result["currency"])
            else:
                state.last_process_failed = True
                state.last_process_error = str(
                    result.get("message") or result.get("error") or "Refund processing failed."
                )
                if result.get("refund_status"):
                    state.last_refund_status = str(result["refund_status"])

    async def run(
        self,
        *,
        session: AsyncSession,
        api_key: str,
        user_message: str,
        model: str = "auto",
        strategy: str | None = None,
        history: list[RefundChatMessage] | None = None,
    ) -> RefundAgentChatResponse:
        """Execute the full gateway-only tool-calling refund resolution loop."""
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": REFUND_AGENT_SYSTEM_PROMPT}
        ]
        for msg in history or []:
            messages.append({"role": msg.role, "content": msg.content})
        messages.append({"role": "user", "content": user_message})

        state = _WorkflowState()
        tool_records: list[ToolExecutionRecord] = []
        gateway_rounds: list[GatewayRoundRecord] = []
        total_in = 0
        total_out = 0
        total_tokens = 0
        step_counter = 0
        final_message = ""
        completed = False

        for round_idx in range(1, self._max_iterations + 1):
            gw_result = await self._gateway.chat_completion(
                api_key=api_key,
                model=model,
                messages=messages,
                tools=REFUND_TOOL_DEFINITIONS,
                tool_choice="auto",
                temperature=0.0,
                max_tokens=1024,
                strategy=strategy,
            )
            body = gw_result.body
            usage = body.get("usage") if isinstance(body.get("usage"), dict) else {}
            in_tok = int(usage.get("prompt_tokens") or 0)
            out_tok = int(usage.get("completion_tokens") or 0)
            tot_tok = int(usage.get("total_tokens") or (in_tok + out_tok))
            total_in += in_tok
            total_out += out_tok
            total_tokens += tot_tok

            gateway_rounds.append(
                GatewayRoundRecord(
                    round_number=round_idx,
                    request_id=gw_result.request_id,
                    provider=gw_result.provider,
                    model=gw_result.model,
                    strategy=gw_result.strategy,
                    prompt_tokens=in_tok,
                    completion_tokens=out_tok,
                    total_tokens=tot_tok,
                )
            )

            choices = body.get("choices") or []
            if not choices:
                final_message = "I could not process your request right now. Please try again."
                completed = True
                break

            assistant_msg = choices[0].get("message") or {}
            tool_calls = assistant_msg.get("tool_calls") or []
            assistant_content = assistant_msg.get("content")

            if not tool_calls:
                final_message = str(assistant_content or "").strip() or (
                    "Please provide your order ID so I can check refund eligibility."
                )
                completed = True
                break

            # Append assistant message containing tool_calls to conversation state.
            messages.append(
                {
                    "role": "assistant",
                    "content": assistant_content,
                    "tool_calls": tool_calls,
                }
            )

            for tc in tool_calls:
                step_counter += 1
                tc_id = str(tc.get("id") or f"call_{step_counter}")
                fn = tc.get("function") if isinstance(tc.get("function"), dict) else {}
                tool_name = str(fn.get("name") or "")
                raw_args = fn.get("arguments")

                parsed_args, parse_err = self._parse_tool_arguments(raw_args)
                if parse_err is not None or parsed_args is None:
                    ok = False
                    result_payload: dict[str, Any] = {
                        "error": "INVALID_TOOL_ARGUMENTS",
                        "message": parse_err or "Invalid tool arguments.",
                    }
                    logged_args: dict[str, Any] = {}
                else:
                    logged_args = parsed_args
                    prereq_err = self._check_prerequisites(tool_name, parsed_args, state)
                    if prereq_err is not None:
                        ok = False
                        result_payload = prereq_err
                    else:
                        ok, result_payload = await execute_refund_tool(
                            tool_name,
                            parsed_args,
                            session=session,
                            repository=self._repository,
                        )

                self._update_state(tool_name, ok, result_payload, state)
                tool_records.append(
                    ToolExecutionRecord(
                        step=step_counter,
                        tool_name=tool_name,
                        arguments=logged_args,
                        result=result_payload,
                        succeeded=ok,
                    )
                )
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc_id,
                        "name": tool_name,
                        "content": json.dumps(result_payload),
                    }
                )

        if not completed:
            final_message = (
                "I reached the maximum number of verification steps while handling your request. "
                "Please double-check your order ID and try again."
            )

        # Truthfulness safeguard: never allow a false refund-success claim.
        if state.last_process_failed and not state.last_process_succeeded:
            lowered = final_message.lower()
            if "processed successfully" in lowered or "refund has been issued" in lowered:
                final_message = (
                    f"I could not process the refund for order {state.last_order_id or 'your order'}: "
                    f"{state.last_process_error}"
                )

        order_details: OrderPublicDetails | None = None
        if state.last_order_id:
            db_order = await self._repository.get_by_order_id(session, state.last_order_id)
            if db_order is not None:
                order_details = OrderPublicDetails.model_validate(db_order)
                if not state.policy_rejected or db_order.refund_status == "refunded":
                    state.last_refund_status = db_order.refund_status
                if db_order.refund_amount is not None:
                    state.last_refund_amount = Decimal(str(db_order.refund_amount))
                state.last_currency = db_order.currency

        # Determine overall refund outcome strictly from verified backend tool execution.
        success = bool(state.last_process_succeeded)
        if not state.policy_rejected and not state.last_process_succeeded and not state.last_process_failed:
            # Informational / missing order ID turn — only mark True if no error occurred.
            success = False if (state.last_order_id and order_details is None) else completed

        return RefundAgentChatResponse(
            success=success,
            order_id=state.last_order_id,
            message=final_message,
            refund_status=state.last_refund_status,  # type: ignore[arg-type]
            refund_amount=(
                state.last_refund_amount
                if (state.last_process_succeeded or (order_details and order_details.refund_amount is not None))
                else None
            ),
            currency=state.last_currency,
            iterations=len(gateway_rounds),
            tool_calls=tool_records,
            gateway_rounds=gateway_rounds,
            total_input_tokens=total_in,
            total_output_tokens=total_out,
            total_tokens=total_tokens,
            order=order_details,
        )
