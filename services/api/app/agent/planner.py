from __future__ import annotations

from typing import Any

from .clarification import (
    BORROW_REFERENCE, FOLLOW_UP, LOCATION_CUE, TENTATIVE_LOCATION,
    choice_id, is_clarification, rejects_station, select_order,
)
from .reviews import confirmation_case, ticket_tool
from .router import borrow_restriction
from .sites import nearby_tool, site_step
from .return_pending import ReturnReply, return_pending_step
from .state import AgentState, PlannedTool
from .tickets import ticket_tool as progress_tool
from .charge_review import pickup_step


def next_tool(state: AgentState) -> PlannedTool | None:
    scenario = state["scenario"]
    if scenario == "pickup_charge":
        step = pickup_step(state)
        return step if isinstance(step, dict) else None
    if scenario == "ticket_progress":
        return progress_tool(state)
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

    if rental["status"] != "active":
        return None
    site = site_step(state)
    if "name" in site:
        return site
    if "station" not in site:
        return None
    station = site["station"]
    if _result(state, "get_order_billing") is None:
        return {"name": "get_order_billing", "arguments": {"order_id": rental["order_id"]}}
    if _result(state, "find_nearby_stations") is None:
        return nearby_tool(station, "return")
    return ticket_tool(state, rental["order_id"], rental_id=rental["id"], station_id=station["id"])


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
    if confirmation_case(state["user_message"]) == "billing_dispute":
        previous = state.get("previous_card") or {}
        if (previous.get("total") != f"¥{billing['data']['total_amount']:.2f}"
                or previous.get("orderStatus") != order["status"]):
            return None
    return ticket_tool(state, order["id"])


def _nearby_tool(state: AgentState) -> PlannedTool | None:
    if _result(state, "find_nearby_stations") is not None:
        return None
    site = site_step(state)
    if "name" in site:
        return site
    if "station" in site:
        return nearby_tool(site["station"], site["purpose"])
    return None


def _borrow_tool(state: AgentState) -> PlannedTool | None:
    text = state["user_message"]
    previous_card = state.get("previous_card") or {}
    restriction = borrow_restriction(text)
    if restriction in {"order", "account"}:
        if restriction == "order" and _result(state, "get_active_rental") is None:
            return {"name": "get_active_rental", "arguments": {}}
        return None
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
            return {"name": "search_stations", "arguments": {"query": state.get("clues", {}).get("station") or text}}
        prior_messages = state.get("prior_user_messages", [])
        if not pending and len(searches) == 1 and not searches[0]["data"] and not LOCATION_CUE.search(text) and prior_messages:
            previous = prior_messages[-1]
            if previous != text and LOCATION_CUE.search(previous):
                return {"name": "search_stations", "arguments": {"query": previous}}

    candidates = borrow_candidates(state)
    if not borrow_location_confirmed(state, candidates) or state["tool_call_count"] >= state["max_tool_calls"]:
        return None
    station = candidates[0]
    if not (restriction == "stock" or previous_card.get("noStock") or (station["online"] and not station["available_umbrellas"])):
        active = _result(state, "get_active_rental")
        if active is None:
            return {"name": "get_active_rental", "arguments": {}}
        if active["data"]:
            return None
        if _result(state, "report_station_fault") is None:
            return {"name": "report_station_fault", "arguments": {"station_id": station["id"]}}
    if _result(state, "find_nearby_stations") is None:
        return nearby_tool(station, "borrow")
    return None


def borrow_candidates(state: AgentState) -> list[dict[str, Any]]:
    if status := _result(state, "get_station_status"):
        return [status["data"]]
    search = _result(state, "search_stations")
    return search["data"][:5] if search else []


def borrow_location_confirmed(state: AgentState, candidates: list[dict[str, Any]]) -> bool:
    if len(candidates) != 1 or state.get("require_station_confirmation"):
        return False
    if _result(state, "get_station_status"):
        return True
    searches = [result for result in state["tool_results"] if result["name"] == "search_stations"]
    return len(searches) == 1 and not TENTATIVE_LOCATION.search(state["user_message"])


def _result(state: AgentState, name: str) -> dict[str, Any] | None:
    return next(
        (result for result in reversed(state.get("tool_results", [])) if result["name"] == name),
        None,
    )
