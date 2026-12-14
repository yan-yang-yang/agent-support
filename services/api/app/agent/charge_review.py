"""Order-scoped review offers for pickup failures and disputed payments."""
from __future__ import annotations

from hashlib import sha256
import json
from typing import Any

from .clarification import choice_id, clarification_card, order_id_hints
from .reviews import CANCEL_OPTION, CONFIRMATIONS, DECLINE, confirmation_case
from .state import AgentState, PlannedTool

PICKUP = "pickup_charge"
YES = "是这笔，没拿到伞"
NO = "不是这笔"
TAKEN = "伞已经拿到了"


def offer(case: str, order: str, evidence: dict, hint: str, previous: dict) -> dict:
    fingerprint = sha256(json.dumps(evidence, sort_keys=True).encode()).hexdigest()
    if previous.get("step") == "submit" and (
        previous.get("orderId") != order or previous.get("snapshot") != fingerprint
    ):
        hint = "记录已变化，请重新核对。" + hint
    prompt = "要提交这笔订单的取伞核查吗？" if case == PICKUP else "需要运营人员复核这笔扣款吗？"
    card = clarification_card(case, "核对订单", prompt, [], [
        {"label": "提交核查" if case == PICKUP else "提交扣款复核", "reply": CONFIRMATIONS[case]},
    ], hint=f"订单 {order}。{hint}")
    return dict(card, step="submit", orderId=order, snapshot=fingerprint, alternative=CANCEL_OPTION)


def approved(text: str, previous: dict, current: dict) -> bool:
    return confirmation_case(text) == current["case"] and all(
        previous.get(key) == current[key] for key in ("case", "step", "orderId", "snapshot")
    )


def ticket_arguments(user: str, card: dict, summary: str) -> dict:
    order = card["orderId"]
    key = sha256(f"{user}\n{order}\n{card['case']}".encode()).hexdigest()
    return {"category": "billing_dispute", "references": {"order_id": order, "rental_id": None, "station_id": None},
            "summary": summary, "idempotency_key": key}


def pickup_step(state: AgentState) -> PlannedTool | tuple[str, dict | None]:
    """A lock event alone cannot establish that the customer received an umbrella."""
    results = {tool["name"]: tool["data"] for tool in state["tool_results"]}
    previous = state.get("previous_card") or {}
    if previous.get("case") != PICKUP:
        previous = {}
    text = state["user_message"].strip()
    if text == TAKEN:
        return "好的，您已拿到伞，本次未提交取伞核查。需要核对费用时可以再告诉我。", None
    if "get_active_rental" not in results:
        return {"name": "get_active_rental", "arguments": {}}
    active = results["get_active_rental"] or {}
    if "list_recent_orders" not in results:
        return {"name": "list_recent_orders", "arguments": {"limit": 20}}
    orders = results["list_recent_orders"] or []
    ids = order_id_hints(text)
    selected = choice_id(text, previous, PICKUP)
    if not selected and not ids and text != NO:
        selected = previous.get("orderId") or active.get("order_id")
    order = next((row for row in orders if (
        ids == {row["id"].upper()} if ids else selected == row["id"]
    )), None)
    if not order:
        options = [row for row in orders if text != NO or row["id"] != previous.get("orderId")][:5]
        prompt = "请确认是哪笔订单开始计费了？"
        hint = "抱歉，耽误您借伞了。请先别重复扫码。"
        if not options:
            if ids and previous.get("step") == "order":
                return "当前账号下未找到这笔订单。请核对借伞账号和支付记录，先不要重复扫码。", None
            hint += "暂未找到相符的订单，请提供订单页上的订单号。"
        card = clarification_card(PICKUP, "取伞计费核查", prompt, [row["id"] for row in options], [
            {"label": row["id"], "reply": f"第{i}笔"} for i, row in enumerate(options, 1)
        ], hint=hint)
        return prompt, dict(card, step="order")
    order_id = order["id"]
    for tool in ("get_pickup_result", "get_order_billing"):
        if tool not in results:
            return {"name": tool, "arguments": {"order_id": order_id}}
    result = results["get_pickup_result"]
    fee = results["get_order_billing"]["total_amount"]
    unlock = {"succeeded": "设备有开锁记录", "failed": "设备开锁失败", "unknown": "暂未查到开锁结果"}[result["unlock"]]
    pickup = {"taken": "设备记录已取伞", "not_taken": "设备记录未取伞", "unknown": "暂时无法确认是否取到伞"}[result["pickup"]]
    status = {"active": "进行中", "completed": "已结束", "cancelled": "已取消"}.get(order["status"], "待核对")
    hint = f"{unlock}，{pickup}。订单{status}，当前账单 ¥{fee:.2f}，实际扣款仍需核对。"
    if DECLINE.search(text) or state.get("clues", {}).get("decline"):
        return f"抱歉，耽误您借伞了。{hint}请先别重复扫码，本次未提交核查。", None
    if previous.get("orderId") != order_id or not (text in {YES, "我没拿到伞"} or previous.get("step") == "submit"):
        prompt = "没拿到伞的是这笔订单吗？"
        card = clarification_card(PICKUP, "取伞计费核查", prompt, [], [
            {"label": value, "reply": value} for value in (YES, NO, TAKEN)
        ], hint=f"抱歉，请先别重复扫码。订单 {order_id}。{hint}")
        return prompt, dict(card, orderId=order_id, step="pickup")
    card = offer(PICKUP, order_id, {"result": result, "total": fee, "status": status},
                 hint + "提交后将核对取伞情况和费用，订单不会自动停止计费。", previous)
    if ticket := results.get("create_support_ticket"):
        message = f"已提交取伞核查，工单号 {ticket['id']}。请先别重复扫码。"
        return message, {"kind": "investigation", "case": PICKUP, "title": "取伞核查已提交", "facts": [],
                         "orderId": order_id, "outcome": "review_submitted", "ticketId": ticket["id"]}
    if approved(text, previous, card):
        return {"name": "create_support_ticket", "arguments": ticket_arguments(
            state["user_id"], card, "客户确认未取到伞却已计费。" + hint,
        )}
    return card["prompt"], card
