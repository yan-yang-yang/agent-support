from __future__ import annotations

from typing import Any

from .clarification import (
    BORROW_REFERENCE, FOLLOW_UP, LOCATION_CUE, TENTATIVE_LOCATION,
    choice_id, is_clarification, rejects_station, select_order,
)
from .return_pending import ReturnReply, return_pending_step
from .state import AgentState, PlannedTool


def next_tool(state: AgentState) -> PlannedTool | None:
    scenario = state["scenario"]
    if scenario == "return_failure":
        return _return_failure_tool(state)
    if scenario == "return_pending":
        step = return_pending_step(state)
        return None if isinstance(step, ReturnReply) else step
    if scenario == "billing_dispute":
        return _billing_tool(state)
    if scenario == "nearby_station":
        return _nearby_tool(state)
    if scenario == "borrow_unavailable":
        return _borrow_tool(state)
    return None


def _return_failure_tool(state: AgentState) -> PlannedTool | None:
    active = _result(state, "get_active_rental")
    if active is None:
        return {"name": "get_active_rental", "arguments": {}}
    rental = active.get("data")
    if rental is None:
        if _result(state, "list_recent_orders") is None:
            return {"name": "list_recent_orders", "arguments": {"limit": 5}}
        return None

    station = _result(state, "get_station_status")
    if station is None:
        return {
            "name": "get_station_status",
            "arguments": {"station_id": str(rental["station_id"])},
        }
    billing = _result(state, "get_order_billing")
    if billing is None:
        return {
            "name": "get_order_billing",
            "arguments": {"order_id": str(rental["order_id"])},
        }
    nearby = _result(state, "find_nearby_stations")
    if nearby is None:
        station_data = station["data"]
        return {
            "name": "find_nearby_stations",
            "arguments": {
                "lat": station_data["lat"],
                "lng": station_data["lng"],
                "purpose": "return",
                "radius_m": 3000,
            },
        }
    if _needs_ticket(state["user_message"], "return_failure") and _result(
        state, "create_support_ticket"
    ) is None:
        station_data = station["data"]
        return {
            "name": "create_support_ticket",
            "arguments": {
                "category": "return_failure",
                "references": {
                    "rental_id": rental["id"],
                    "order_id": rental["order_id"],
                    "station_id": station_data["id"],
                },
                "summary": "用户完成安全排查后仍无法归还雨伞",
                "idempotency_key": f"{state['request_id']}:return_failure",
            },
        }
    return None


def _billing_tool(state: AgentState) -> PlannedTool | None:
    orders = _result(state, "list_recent_orders")
    if orders is None:
        return {"name": "list_recent_orders", "arguments": {"limit": 5}}
    candidates, can_select = select_order(state, orders.get("data") or [])
    if not can_select or len(candidates) != 1:
        return None
    order = candidates[0]
    billing = _result(state, "get_order_billing")
    if billing is None:
        return {
            "name": "get_order_billing",
            "arguments": {"order_id": order["id"]},
        }
    if _needs_ticket(state["user_message"], "billing_dispute") and _result(
        state, "create_support_ticket"
    ) is None:
        return {
            "name": "create_support_ticket",
            "arguments": {
                "category": "billing_dispute",
                "references": {
                    "rental_id": None,
                    "order_id": order["id"],
                    "station_id": None,
                },
                "summary": "用户对业务系统计费明细仍有异议，需要人工复核",
                "idempotency_key": f"{state['request_id']}:billing_dispute",
            },
        }
    return None


def _nearby_tool(state: AgentState) -> PlannedTool | None:
    if _result(state, "find_nearby_stations") is not None:
        return None
    purpose = "borrow" if any(word in state["user_message"] for word in ("借伞", "借一把")) else "return"
    return {
        "name": "find_nearby_stations",
        "arguments": {
            "lat": 30.2741,
            "lng": 120.1551,
            "purpose": purpose,
            "radius_m": 3000,
        },
    }


def _borrow_tool(state: AgentState) -> PlannedTool | None:
    text = state["user_message"]
    previous_card = state.get("previous_card") or {}
    if rejects_station(text, previous_card):
        return None

    pending = is_clarification(previous_card, "borrow_unavailable")
    station_id = None if previous_card.get("demoSubjectId") else choice_id(text, previous_card, "borrow_unavailable")
    if not station_id and (FOLLOW_UP.search(text) or BORROW_REFERENCE.search(text)) and not LOCATION_CUE.search(text):
        station_id = previous_card.get("sourceStationId")
    if station_id and _result(state, "get_station_status") is None:
        return {"name": "get_station_status", "arguments": {"station_id": station_id}}

    if not station_id:
        searches = [result for result in state["tool_results"] if result["name"] == "search_stations"]
        if not searches:
            return {"name": "search_stations", "arguments": {"query": text}}
        prior_messages = state.get("prior_user_messages", [])
        if not pending and len(searches) == 1 and not searches[0]["data"] and not LOCATION_CUE.search(text) and prior_messages:
            previous = prior_messages[-1]
            if previous != text and LOCATION_CUE.search(previous):
                return {"name": "search_stations", "arguments": {"query": previous}}

    candidates = borrow_candidates(state)
    if not borrow_location_confirmed(state, candidates) or state["tool_call_count"] >= state["max_tool_calls"]:
        return None
    station = candidates[0]
    if _result(state, "report_station_fault") is None:
        return {"name": "report_station_fault", "arguments": {"station_id": station["id"]}}
    if _result(state, "find_nearby_stations") is not None:
        return None
    return {
        "name": "find_nearby_stations",
        "arguments": {"lat": station["lat"], "lng": station["lng"], "purpose": "borrow", "radius_m": 3000},
    }


def borrow_candidates(state: AgentState) -> list[dict[str, Any]]:
    if status := _result(state, "get_station_status"):
        return [status["data"]]
    search = _result(state, "search_stations")
    return search["data"][:5] if search else []


def borrow_location_confirmed(state: AgentState, candidates: list[dict[str, Any]]) -> bool:
    if len(candidates) != 1:
        return False
    if _result(state, "get_station_status"):
        return True
    searches = [result for result in state["tool_results"] if result["name"] == "search_stations"]
    return len(searches) == 1 and not TENTATIVE_LOCATION.search(state["user_message"])


def _needs_ticket(text: str, scenario: str) -> bool:
    common = ("工单", "人工", "投诉", "还是不行", "解决不了")
    if any(marker in text for marker in common):
        return True
    return scenario == "billing_dispute" and "退款" in text


def _result(state: AgentState, name: str) -> dict[str, Any] | None:
    return next(
        (result for result in reversed(state.get("tool_results", [])) if result["name"] == name),
        None,
    )
