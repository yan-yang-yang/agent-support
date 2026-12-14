"""Only a current, server-authored offer can authorize a support ticket."""
from __future__ import annotations

import re
from hashlib import sha256
from typing import Any

from .clarification import clarification_card
from .state import AgentState, PlannedTool

CONFIRMATIONS = {
    "duplicate_payment": "确认提交扣款复核",
    "pickup_charge": "确认提交取伞核查",
    "billing_dispute": "确认提交费用复核",
    "return_failure": "确认提交还伞工单",
    "return_pending": "确认提交归还核查",
    "return_overcharge": "确认提交复核",
}
CANCEL_OPTION = {"label": "先不提交", "reply": "先不提交"}
DECLINE = re.compile(
    r"(?:不需要|不要|不用|不想|无需|别|取消|停止|只想|仅)[^，。！？]{0,8}(?:退款|退费|提交|申请|工单|投诉|报修|人工|复核|核查)"
    r"|不(?:退款|退费|提交|申请|投诉|复核|核查)|只(?:是)?想(?:知道|了解|问)"
)
REQUEST = re.compile(r"退款|退费|复核|人工|投诉|(?:提交|创建|申请|登记|开个).{0,4}工单|还是不行|解决不了")


def confirmation_case(text: str) -> str | None:
    value = "".join(text.split()).rstrip("。.!！")
    return next((case for case, reply in CONFIRMATIONS.items() if reply == value), None)


def cancelled(text: str) -> bool:
    return bool(re.fullmatch(
        r"(?:先|暂时|暂|我)?(?:算了|取消|不用了?|不了|不需要了?|不(?:要|用|想)?提交了?|别提交了?|"
        r"取消(?:申请|提交|复核|核查)|不(?:要|用|想)?(?:复核|核查|申请)了?)[。.!！]*", "".join(text.split())
    ))


def wants_review(state: AgentState) -> bool:
    text = state["user_message"]
    if DECLINE.search(text) or cancelled(text) or state.get("clues", {}).get("decline"):
        return False
    card = state.get("previous_card") or {}
    return bool((state.get("resuming") and card.get("review")) or REQUEST.search(text) or (
        card.get("kind") == "clarification" and card.get("case") == state["scenario"] and card.get("reviewRequested")
    ))


def review_card(case: str) -> dict[str, Any]:
    billing = case == "billing_dispute"
    card = clarification_card(
        case, "费用复核" if billing else "还伞求助",
        "要提交这笔费用的复核申请吗？" if billing else "要提交这笔订单的还伞问题吗？", [],
        [{"label": "提交复核" if billing else "提交工单", "reply": CONFIRMATIONS[case]}],
        hint="提交后由运营人员核对，费用不会自动变更。" if billing else "提交后由运营人员跟进，订单仍需确认归还。",
    )
    return {**card, "alternative": CANCEL_OPTION}


def ticket_tool(state: AgentState, order_id: str, *, rental_id: str | None = None,
                station_id: str | None = None) -> PlannedTool | None:
    case = state["scenario"]
    previous = state.get("previous_card") or {}
    if (confirmation_case(state["user_message"]) != case
            or (previous.get("review") or {}).get("case") != case
            or previous.get("orderId") != order_id
            or previous.get("rentalId") != rental_id
            or previous.get("stationId") != station_id
            or "create_support_ticket" in state["executed_tools"]):
        return None
    key = sha256(f"{state['user_id']}\n{order_id}\n{case}".encode()).hexdigest()
    return {"name": "create_support_ticket", "arguments": {
        "category": case,
        "references": {"rental_id": rental_id, "order_id": order_id, "station_id": station_id},
        "summary": "用户确认申请费用复核" if case == "billing_dispute" else "用户确认在该网点无法归还雨伞，请跟进处理",
        "idempotency_key": key,
    }}
