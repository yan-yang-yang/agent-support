from __future__ import annotations

from typing import Any, Literal, TypedDict

from ..observability.types import TraceDecision

Scenario = Literal[
    "ticket_progress",
    "pickup_charge",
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


class Clues(TypedDict, total=False):
    station: str
    reported_time: str
    physical: Literal["held", "left", "uncertain"]
    purpose: Literal["borrow", "return"]
    decline: bool


class PlannedTool(TypedDict):
    name: str
    arguments: dict[str, object]


class AgentState(TypedDict, total=False):
    trace_id: str | None
    user_id: str
    conversation_id: str
    request_id: str
    user_message: str
    prior_user_messages: list[str]
    previous_card: dict[str, Any] | None
    intent: Scenario
    clues: Clues
    require_station_confirmation: bool
    resuming: bool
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
