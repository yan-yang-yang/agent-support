from __future__ import annotations

from datetime import datetime
from typing import Any

from ..tools.types import StationFaultRecord
from .clarification import clarification_card, select_order, station_confirmation
from .maintenance_reply import borrow_fault_reply
from .planner import borrow_candidates, borrow_location_confirmed
from .reviews import confirmation_case, review_card, wants_review
from .router import borrow_restriction
from .sites import site_step, usable_stations
from .state import AgentState
from .tickets import ticket_reply
from .charge_review import pickup_step


def compose_result(state: AgentState) -> tuple[str, dict[str, Any] | None]:
    if state["scenario"] == "pickup_charge":
        step = pickup_step(state)
        assert isinstance(step, tuple)
        return step
    if state["scenario"] == "ticket_progress":
        return ticket_reply(state)
    if state["scenario"] == "return_failure":
        return _compose_return(state)
    if state["scenario"] == "billing_dispute":
        return _compose_billing(state)
    if state["scenario"] == "nearby_station":
        return _compose_nearby(state)
    if state["scenario"] == "borrow_unavailable":
        return _compose_borrow(state)
    if state["scenario"] == "profile_update":
        return (
            "好的，我已保存你明确提供的称呼或客服偏好，后续会话会继续使用。"
            "订单、金额和租借状态不会作为长期记忆保存，仍会实时查询业务系统。",
            None,
        )
    return "我暂时无法判断你遇到的问题，请描述还伞、计费或查找附近网点中的具体情况。", None


def _compose_return(state: AgentState) -> tuple[str, dict[str, Any] | None]:
    active = _data(state, "get_active_rental")
    ticket = _data(state, "create_support_ticket")
    if not active or active["status"] != "active":
        orders = _data(state, "list_recent_orders") or []
        suffix = f"我找到了 {len(orders)} 笔最近订单，请补充大致借伞时间。" if orders else "当前也没有最近订单可供核对。"
        return f"我查询了当前用户，暂时没有发现进行中的租借。{suffix}", None

    site = site_step(state)
    if "station" not in site:
        return site["prompt"], site
    station = site["station"]
    billing = _data(state, "get_order_billing")
    nearby = usable_stations(_data(state, "find_nearby_stations") or [], "return", station["id"])
    if station.get("maintenance_status") == "unavailable":
        diagnosis = "设备已暂时停用，正在等待检修"
    elif not station["online"]:
        diagnosis = "设备目前离线"
    elif station["available_docks"] == 0:
        diagnosis = "目前已经满桩"
    else:
        diagnosis = f"还有 {station['available_docks']} 个可还空位，可以换一个空位试试"
    tip = (
        f"可前往{nearby[0]['name']}，目前有 {nearby[0]['available_docks']} 个空位。"
        if nearby else "附近暂未找到其他可还网点，请保管好雨伞，您可以申请提交工单。"
    )
    response = f"抱歉，耽误您还伞了。{station['name']}{diagnosis}。{tip}"
    card = {
        "kind": "rental", "case": "return_failure", "orderId": active["order_id"], "rentalId": active["id"],
        "startedAt": _display_time(active["started_at"]), "stationId": station["id"],
        "returnStation": station["name"], "fee": _money(billing["total_amount"]),
        "status": "计费中", "returnTip": "还伞后，请确认订单已结束。如果仍在计费，可以继续告诉我。",
    }
    return _with_review(state, response, card, ticket)


def _with_review(state: AgentState, response: str, card: dict, ticket: dict | None) -> tuple[str, dict]:
    case = state["scenario"]
    if ticket:
        card.update(ticketId=ticket["id"], outcome="review_submitted")
        return f"工单 {ticket['id']} 已提交，运营人员会跟进核查。", card
    if confirmation_case(state["user_message"]) == case:
        response = "订单信息有变化，尚未提交，请重新核对。" + response
    if wants_review(state) or confirmation_case(state["user_message"]) == case:
        card["review"] = review_card(case)
    return response, card


def _compose_billing(state: AgentState) -> tuple[str, dict[str, Any] | None]:
    orders = _data(state, "list_recent_orders") or []
    candidates, can_select = select_order(state, orders)
    billing = _data(state, "get_order_billing")
    if not billing:
        choices = candidates if can_select and candidates else []
        if len(choices) > 1:
            options = [
                {"label": _display_time(order["started_at"]) if order.get("started_at") else order["id"],
                 "detail": order["id"] if order.get("started_at") else "", "reply": f"第{index}笔"}
                for index, order in enumerate(choices, start=1)
            ]
            card = clarification_card("billing_dispute", "确认订单", "要查哪笔订单？", [order["id"] for order in choices], options)
        else:
            card = clarification_card("billing_dispute", "确认订单", "要查哪笔订单？", [], [], hint="发订单号或大致借伞时间。")
        if wants_review(state):
            card["reviewRequested"] = True
        return card["prompt"], card
    order = candidates[0]
    amounts = {item["code"]: float(item["amount"]) for item in billing["items"]}
    ticket = _data(state, "create_support_ticket")
    response = f"订单 {order['id']} 的费用合计 {_money(billing['total_amount'])}，明细如下。"
    if wants_review(state):
        response += "目前没有执行退款或修改账单。"
    card = {
        "kind": "billing", "case": "billing_dispute", "orderStatus": order["status"],
        "orderId": order["id"], "duration": f"{order['duration_minutes']} 分钟",
        "baseFee": _money(amounts.get("base_fee", 0)),
        "overtimeFee": _money(amounts.get("overtime_fee", 0)),
        "total": _money(billing["total_amount"]),
    }
    return _with_review(state, response, card, ticket)


def _compose_nearby(state: AgentState) -> tuple[str, dict[str, Any] | None]:
    site = site_step(state)
    if "station" not in site:
        return site["prompt"], site
    purpose = site["purpose"]
    label = "借伞" if purpose == "borrow" else "还伞"
    visible = usable_stations(_data(state, "find_nearby_stations") or [], purpose)[:3]
    origin = site["station"]["name"]
    if not visible:
        return f"{origin}附近暂时没有可{label}的网点，库存会实时变化，建议稍后重试。", None
    response = (
        f"{origin}附近有 {len(visible)} 个可以{label}的网点，建议优先前往{visible[0]['name']}。"
        "库存数据来自业务服务，可能实时变化。"
    )
    return response, _station_card(visible)


def _compose_borrow(state: AgentState) -> tuple[str, dict[str, Any] | None]:
    restriction = borrow_restriction(state["user_message"])
    if restriction == "account":
        return "抱歉，耽误您借伞了。请先根据扫码页面的提示检查账户和支付状态，确认后再试。", None
    if _data(state, "get_active_rental"):
        return ("抱歉，您还有一笔进行中的订单，可能影响再次借伞。请先查看这笔订单。"
                "如果没有拿到伞，请先别重复扫码，可以回复「核对这笔订单的费用」。"), None
    if restriction == "order":
        return "抱歉，暂时没查到进行中的订单。请刷新订单页，如果仍有未结束的提示，请发一下订单号。", None
    candidates = borrow_candidates(state)
    if not borrow_location_confirmed(state, candidates):
        card = station_confirmation(candidates)
        if restriction == "stock" or (state.get("previous_card") or {}).get("noStock"):
            card["noStock"] = True
        return card["prompt"], card

    station = candidates[0]
    nearby = usable_stations(_data(state, "find_nearby_stations") or [], "borrow", station["id"])
    if "report_station_fault" not in state["executed_tools"]:
        suggestion = f"可前往{nearby[0]['name']}借伞。" if nearby else "请稍后再查询附近网点。"
        return f"抱歉，{station['name']}暂时可能无伞可借。{suggestion}", None
    raw = _data(state, "report_station_fault")
    fault = StationFaultRecord.model_validate(raw) if raw else None
    reply, card = borrow_fault_reply(station["name"], fault, nearby[0]["name"] if nearby else None)
    return reply, {**card, "sourceStationId": station["id"]}


def _station_card(stations: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "kind": "stations",
        "stations": [
            {
                "name": station["name"],
                "distance": _distance(int(station.get("distance_m") or 0)),
                "umbrellas": station["available_umbrellas"],
                "docks": station["available_docks"],
            }
            for station in stations
        ],
    }


def _data(state: AgentState, name: str) -> Any:
    result = next(
        (item for item in reversed(state.get("tool_results", [])) if item["name"] == name),
        None,
    )
    return result.get("data") if result and result.get("status") == "success" else None


def _money(amount: float) -> str:
    return f"¥{amount:.2f}"


def _display_time(value: str) -> str:
    return datetime.fromisoformat(value).strftime("%m月%d日 %H:%M")


def _distance(distance_m: int) -> str:
    return f"{distance_m}m" if distance_m < 1000 else f"{distance_m / 1000:.1f}km"
