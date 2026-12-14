"""Resolve the current location separately from the rental's origin."""
from __future__ import annotations

import re
from typing import Any

from .clarification import (
    FOLLOW_UP, LOCATION_CUE, STATION_REJECT, TENTATIVE_LOCATION, choice_id, clarification_card, is_clarification,
)
from .reviews import confirmation_case, wants_review
from .state import AgentState, PlannedTool


def nearby_purpose(text: str) -> str | None:
    borrow = re.search(r"借|取伞|有伞|有雨伞", text)
    returning = re.search(r"还伞|归还|能还|可以还|可还|空位|借还", text)
    if borrow and not returning:
        return "borrow"
    if returning and not borrow:
        return "return"
    return None


def usable_stations(stations: list[dict], purpose: str, exclude: str | None = None) -> list[dict]:
    capacity = "available_umbrellas" if purpose == "borrow" else "available_docks"
    return [item for item in stations if item["id"] != exclude and item["online"] and item[capacity] > 0
            and item.get("maintenance_status") != "unavailable"]


def nearby_tool(station: dict, purpose: str) -> PlannedTool:
    return {"name": "find_nearby_stations", "arguments": {
        "lat": station["lat"], "lng": station["lng"], "purpose": purpose, "radius_m": 3000,
    }}


def site_step(state: AgentState) -> PlannedTool | dict[str, Any]:
    """Return a lookup, a clarification card or the resolved station and purpose."""
    case, text = state["scenario"], state["user_message"]
    previous = state.get("previous_card") or {}
    pending = is_clarification(previous, case)
    is_return = case == "return_failure"
    clues = state.get("clues", {})
    purpose = "return" if is_return else nearby_purpose(text) or clues.get("purpose")
    if pending and not purpose:
        purpose = previous.get("purpose")
    rejected = "".join(text.split()).rstrip("。.!！") in STATION_REJECT
    chosen = choice_id(text, previous, case) if pending else None
    if not rejected and previous.get("case") == case:
        if previous.get("step") == "purpose" and not LOCATION_CUE.search(text) and not clues.get("station"):
            chosen = previous.get("stationId")
        if previous.get("kind") == "rental" and (
            confirmation_case(text) == case or (
                (FOLLOW_UP.search(text) or wants_review(state)) and not LOCATION_CUE.search(text)
            )
        ):
            chosen = previous.get("stationId")

    results = {item["name"]: item["data"] for item in state["tool_results"]}
    if chosen and "get_station_status" not in results:
        return {"name": "get_station_status", "arguments": {"station_id": chosen}}
    inferred = False
    if not chosen and not rejected:
        recent = state.get("prior_user_messages", [])
        inferred = bool(not pending and recent and not LOCATION_CUE.search(text) and LOCATION_CUE.search(recent[-1]))
        if "search_stations" not in results:
            return {"name": "search_stations", "arguments": {"query": clues.get("station") or text}}
        if inferred and not results["search_stations"] and state["executed_tools"].count("search_stations") == 1:
            return {"name": "search_stations", "arguments": {"query": recent[-1]}}
        inferred = state["executed_tools"].count("search_stations") > 1

    stations = (results.get("search_stations") or [])[:5]
    station = results.get("get_station_status")
    tentative = TENTATIVE_LOCATION.search(text if is_return else text.replace("附近", "").replace("旁边", ""))
    if len(stations) == 1 and not (inferred or tentative):
        station = stations[0]

    if not purpose:
        card = clarification_card(case, "查找附近网点", "您想借伞还是还伞？", [], [
            {"label": "借伞", "reply": "借伞"}, {"label": "还伞", "reply": "还伞"},
        ])
        return {**card, "step": "purpose", "stationId": station["id"] if station else None}
    if station:
        return {"station": station, "purpose": purpose}

    prompt = "您在哪个网点还伞？" if is_return else "您想查哪里附近的网点？"
    if len(stations) == 1:
        prompt = f"是{stations[0]['name']}吗？"
    elif stations:
        prompt = "请选择具体网点。"
    options = [{"label": s["name"], "reply": f"第{i}个"} for i, s in enumerate(stations, 1)]
    if len(stations) == 1:
        options = [{"label": "是，这个网点", "reply": "是这个网点"}]
    card = clarification_card(case, "确认还伞网点" if is_return else "确认查询位置", prompt,
                              [s["id"] for s in stations], options, hint="" if stations else "发网点名、地标或桶身编号。")
    if stations:
        card["alternative"] = {"label": "换个网点", "reply": "换个网点"}
    return {**card, "step": "station", "purpose": purpose, "reviewRequested": is_return and wants_review(state)}
