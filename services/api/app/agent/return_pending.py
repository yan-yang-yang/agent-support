from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
from typing import Any

from ..observability.types import TraceDecision
from .clarification import LOCATION_CUE, TENTATIVE_LOCATION, choice_id, clarification_card, order_id_hints
from .reviews import CANCEL_OPTION, CONFIRMATIONS
from .state import AgentState, PlannedTool


CASE = "return_pending"
CONFIRM = CONFIRMATIONS[CASE]
PHYSICAL_OPTIONS = [
    {"label": "伞已留在伞桩", "reply": "伞已留在伞桩"},
    {"label": "伞还在我手上", "reply": "伞还在我手上"},
    {"label": "不确定是否锁住", "reply": "不确定是否锁住"},
]
TIME_PATTERN = re.compile(
    r"(?:\d{1,2}月\d{1,2}[日号]?)?(?:今天|昨天|前天|刚才)?(?:凌晨|早上|上午|中午|下午|傍晚|晚上)?"
    r"(?:[0-9]{1,2}[:：][0-9]{2}|[0-9一二两三四五六七八九十零]{1,3}[点时](?:半|[0-9]{1,2}分)?)(?:左右)?"
    r"|(?:半|[0-9一二两三四五六七八九十]{1,3})(?:个?小时|分钟|刻钟)前"
    r"|昨天晚上|今天早上|今天中午|昨天|今天|刚才|刚刚"
)


@dataclass(frozen=True)
class ReturnReply:
    content: str
    decision: TraceDecision
    card: dict[str, Any] | None = None


def _result(state: AgentState, name: str) -> dict[str, Any] | None:
    return next((item for item in state["tool_results"] if item["name"] == name), None)


def _clarify(
    step: str, prompt: str, context: dict[str, Any], *, hint: str = "",
    options: list[dict[str, str]] | None = None, candidate_ids: list[str] | None = None,
    outcome: str = "needs_clarification", reason: str,
) -> ReturnReply:
    card = clarification_card(CASE, "归还核查", prompt, candidate_ids or [], options or [], hint=hint)
    card.update({"step": step, "returnContext": context})
    if step == "submit":
        card["alternative"] = CANCEL_OPTION
    return ReturnReply(prompt, TraceDecision(outcome, reason, 0), card)


def _short(text: str) -> str:
    return "".join(text.split()).rstrip("。.!！")


def return_pending_step(state: AgentState) -> PlannedTool | ReturnReply:
    text = state["user_message"]
    compact = _short(text)
    clues = state.get("clues", {})
    previous = state.get("previous_card") or {}
    if previous.get("case") != CASE:
        previous = {}

    active = _result(state, "get_active_rental")
    if active is None:
        return {"name": "get_active_rental", "arguments": {}}
    if active["status"] != "success":
        return ReturnReply("抱歉，暂时无法查询订单状态，请稍后再试。", TraceDecision("evidence_missing", "在途订单查询失败。", 0))

    rental = active["data"]
    order_id = rental["order_id"] if rental else None
    hints = order_id_hints(text)
    old_order = (previous.get("returnContext") or {}).get("orderId")
    if not hints and old_order and old_order != order_id:
        hints = {old_order.upper()}
    if not rental or rental["status"] != "active" or (hints and hints != {order_id.upper()}):
        if hints:
            recent = _result(state, "list_recent_orders")
            if recent is None:
                return {"name": "list_recent_orders", "arguments": {"limit": 20}}
            if recent["status"] != "success":
                return ReturnReply("抱歉，暂时无法查询历史订单，请稍后再试。", TraceDecision("evidence_missing", "订单列表查询失败。", 0))
            match = next((row for row in recent["data"] if hints == {row["id"].upper()}), None)
            if match and match["status"] == "completed":
                return ReturnReply(
                    f"订单 {match['id']} 在系统中已结束。请刷新订单页。如果费用有疑问，可以回复「查这笔账单」。",
                    TraceDecision("resolved", "用户提供的订单已结束，未提交在途核查。", 0),
                    {"kind": "investigation", "case": CASE, "outcome": "resolved", "title": "订单已结束",
                     "orderId": match["id"], "facts": [{"label": "订单状态", "value": "已结束"}]},
                )
            return ReturnReply("暂时无法匹配这笔进行中的订单，请核对订单页的借伞时间或回复「查询最近订单」。",
                               TraceDecision("evidence_missing", "未查到匹配的在途订单，停止重复索要单号。", 0))
        follow_up = previous.get("step") == "order"
        prompt = "能发一下仍在计费的订单号吗？" if follow_up else "页面上的订单现在是什么状态？"
        options = [{"label": "订单已结束，费用不对", "reply": "订单已结束，费用不对"}]
        if not follow_up:
            options.insert(0, {"label": "页面仍在计费", "reply": "页面仍在计费"})
        return _clarify("order", prompt, {}, hint="暂时没查到与这次反馈匹配的进行中订单。",
                        options=options,
                        reason="未找到匹配的在途订单，需核对用户看到的状态。")

    old_context = previous.get("returnContext") or {}
    context = dict(old_context) if old_context.get("orderId") == order_id else {"orderId": order_id}
    step = previous.get("step") if old_context.get("orderId") == order_id else None
    receipt_result = _result(state, "get_return_confirmation")
    if receipt_result is None:
        return {"name": "get_return_confirmation", "arguments": {"order_id": order_id}}
    if receipt_result["status"] != "success":
        return ReturnReply("抱歉，暂时无法核对归还记录，请稍后再试。", TraceDecision("evidence_missing", "归还记录查询失败，无法确认是否存在归还事件。", 0))

    receipt = receipt_result["data"]
    verified_at = receipt["confirmed_at"]
    if verified_at:
        if context.get("confirmedAt") != verified_at or context.get("stationId") != receipt["station_id"]:
            step = None
        context["confirmedAt"] = verified_at
        context["stationId"] = receipt["station_id"]
        reason = "设备已确认归还，在途订单仍为进行中。"
        time = datetime.fromisoformat(verified_at).strftime("%H:%M")
        hint = f"设备已在 {time} 确认归还，订单页面仍在计费，可以提交核查。"
        return _review(state, rental, context, step, compact, reason, hint, verified_at)

    if context.pop("confirmedAt", None):
        context = {"orderId": order_id}
        step = None
    held = re.search(r"(?:伞还?在|还在我)[^，,。]{0,5}手[上里]|伞取出来了|没插进去|没能插进去|伞带走了|我还拿着", compact)
    left = re.search(
        r"伞已留在|留在伞桩|留在设备|留在桶里|伞卡在|插到伞桩里没拿|已锁住|已经锁住|"
        r"(?:伞|雨伞)(?:已经|已)?[放搁留插]在[^，。]{0,8}(?:桩|桶)里",
        compact,
    )
    if re.search(r"(?:没有|没|未|并未|并不|不是)(?:把伞)?(?:留|搁|放|插|锁)", compact):
        left = None
        clues = {k: v for k, v in clues.items() if k != "physical"}
        context.pop("physical", None)
        step = None
    if held or (not left and clues.get("physical") == "held"):
        return ReturnReply(
            "雨伞还在您手上。这笔订单仍在计费，请到可还网点归还，并确认页面显示订单结束。",
            TraceDecision("needs_return", "用户确认仍持有雨伞，设备无归还确认。", 0),
        )
    if left:
        context["physical"] = "left"
    elif compact in {"不确定是否锁住", "不知道有没有锁住", "不确定"} and step == "physical":
        context["physical"] = "uncertain"
    elif clues.get("physical") in {"left", "uncertain"}:
        context["physical"] = clues["physical"]

    if compact in {"记不清时间", "不记得时间", "想不起来"} and step == "time":
        context["reportedTime"] = "记不清"
    elif clues.get("reported_time"):
        context["reportedTime"] = clues["reported_time"]
    elif "借的" not in compact and (step or left or re.search(r"还伞|归还|还了|还的|插回", compact)):
        times = TIME_PATTERN.findall(compact)
        if times:
            context["reportedTime"] = times[-1]

    if compact in {"换个网点", "都不是", "说错了网点"}:
        context.pop("stationId", None)
        context.pop("stationUnknown", None)
        return _station_question(context)
    if compact in {"记不清网点", "记不清位置", "不记得网点"} and step == "station":
        context["stationUnknown"] = True
        context.pop("stationId", None)

    chosen = choice_id(text, previous, CASE) if step == "station" else None
    if chosen:
        context["stationId"] = chosen
        context.pop("stationUnknown", None)
    location_text = re.sub(r"(?:仍|还|一直)在(?:计费|扣费|扣款)", "", compact)
    correction = re.search(r"(?:不是|不在)[^，,]+[，,](?:而?是|在)(.+)", location_text)
    query = clues.get("station") or (correction[1] if correction else text)
    may_name_station = bool(clues.get("station") or LOCATION_CUE.search(location_text)) or (
        step == "station" and not context.get("stationUnknown") and not state.get("resuming")
    )
    if not chosen and may_name_station and re.search(r"说错|记错|更正|不是|不在|换到|改成", location_text):
        context.pop("stationId", None)
        context.pop("stationUnknown", None)
    search = _result(state, "search_stations")
    if not chosen and search is None and may_name_station:
        return {"name": "search_stations", "arguments": {"query": query}}
    candidates = search["data"][:5] if search and search["status"] == "success" else []
    location_phrase = correction[1] if correction else compact
    tentative = bool(TENTATIVE_LOCATION.search(re.sub(r"大概(?=[0-9一二两三四五六七八九十半])", "", location_phrase)))
    if candidates:
        context.pop("stationId", None)
        context.pop("stationUnknown", None)
    if len(candidates) == 1 and not tentative:
        context["stationId"] = candidates[0]["id"]
        context.pop("stationUnknown", None)

    if not context.get("physical"):
        return _clarify("physical", "伞还在您手上，还是已留在伞桩？", context, options=PHYSICAL_OPTIONS,
                        hint="这笔订单仍在计费，系统暂未确认归还。", reason="缺少设备归还确认，先核对雨伞是否仍由用户持有。")
    if candidates and (len(candidates) > 1 or tentative):
        return _station_question(context, candidates)
    if not context.get("stationId") and not context.get("stationUnknown"):
        return _station_question(context)
    if not context.get("reportedTime"):
        return _clarify("time", "大概什么时间还的伞？", context,
                        options=[{"label": "记不清时间", "reply": "记不清时间"}], reason="缺少设备归还确认，收集用户自述时间作为核查线索。")

    station_id = context.get("stationId")
    station_result = _result(state, "get_station_status")
    if station_id and station_result is None:
        return {"name": "get_station_status", "arguments": {"station_id": station_id}}
    station = station_result["data"] if station_result and station_result["status"] == "success" else None
    hint = "订单仍在计费，系统暂未确认归还。"
    site = station["name"] if station else "网点待核实"
    physical = "伞留在桩内" if context["physical"] == "left" else "不确定是否锁住"
    hint += f"您反馈{physical}，网点为{site}，时间为{context['reportedTime']}。"
    reason = "在途订单仍在计费，缺少设备归还确认。已收集用户自述的操作线索。"
    if station and not station["online"]:
        hint += "该网点目前离线，归还记录可能未及时上传。"
        reason += "用户指认网点当前离线；尚无该时段的设备上报证据。"
    return _review(state, rental, context, step, compact, reason, hint)


def _station_question(context: dict[str, Any], candidates: list[dict[str, Any]] | None = None) -> ReturnReply:
    stations = candidates or []
    return _clarify(
        "station", "您是在哪个网点还的伞？", context, hint="发网点名、地标或桶身编号。",
        options=[{"label": row["name"], "reply": f"第{index}个"} for index, row in enumerate(stations, start=1)]
        + [{"label": "记不清网点", "reply": "记不清网点"}],
        candidate_ids=[row["id"] for row in stations], reason="缺少设备归还确认，需确认实际还伞网点。",
    )


def _review(
    state: AgentState, rental: dict[str, Any], context: dict[str, Any], step: str | None,
    compact: str, reason: str, hint: str, verified_at: str | None = None,
) -> PlannedTool | ReturnReply:
    if compact == CONFIRM and step == "submit":
        result = _result(state, "create_support_ticket")
        if result is None:
            physical = "伞留在伞桩" if context.get("physical") == "left" else "不确定是否锁住"
            summary = (
                f"设备确认时间 {verified_at}，订单仍在计费，请核对关单与费用。"
                if verified_at else f"设备尚未确认归还。用户自述：{physical}；大致操作时间 {context['reportedTime']}。"
            )
            key = sha256(f"{state['user_id']}\n{rental['order_id']}\nreturn_pending".encode()).hexdigest()
            return {"name": "create_support_ticket", "arguments": {
                "category": "return_failure",
                "references": {"rental_id": rental["id"], "order_id": rental["order_id"], "station_id": context.get("stationId")},
                "summary": summary,
                "idempotency_key": key,
            }}
        if result["status"] == "success":
            ticket_id = result["data"]["id"]
            return ReturnReply(
                f"已提交归还核查，工单号 {ticket_id}。运营人员会核对订单和归还记录。",
                TraceDecision("review_submitted", reason + "用户确认提交核查工单。", 0),
                {"kind": "investigation", "case": CASE, "outcome": "review_submitted", "title": "归还核查已提交", "ticketId": ticket_id, "facts": []},
            )
        hint = "暂时没有提交成功，请稍后重试。"
    return _clarify(
        "submit", "要提交归还核查吗？", context, hint=f"订单 {rental['order_id']}。{hint}",
        options=[{"label": "提交核查", "reply": CONFIRM}], outcome="review_available", reason=reason,
    )
