from __future__ import annotations

from typing import Any, Literal, TypedDict

from ..observability.types import TraceDecision

Scenario = Literal[
    "return_failure",
    "return_pending",
    "billing_dispute",
    "nearby_station",
    "return_overcharge",
    "duplicate_payment",
    "borrow_unavailable",
    "profile_update",
    "unknown",
]


class PlannedTool(TypedDict):
    name: str
    arguments: dict[str, object]


class AgentState(TypedDict, total=False):
    user_id: str
    conversation_id: str
    request_id: str
    user_message: str
    prior_user_messages: list[str]
    previous_card: dict[str, Any] | None
    scenario: Scenario
    stage: Literal["classifying", "planning", "executing", "composing", "completed", "fallback"]
    planned_tool: PlannedTool | None
    tool_results: list[dict[str, Any]]
    executed_tools: list[str]
    tool_call_count: int
    max_tool_calls: int
    verified_response: str
    card: dict[str, Any] | None
    error_code: str | None
    safe_fallback: bool
    decision: TraceDecision
