from __future__ import annotations

import re
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any
from unicodedata import normalize
from zoneinfo import ZoneInfo

from .state import AgentState


ORDER_ID = re.compile(r"(?<![\w-])(?:US\d{5,}|(?:ORDER|DEMO)-[A-Z0-9-]+|\d{7,})(?![A-Z0-9-])", re.I | re.ASCII)
LABELED_ID = re.compile(r"(?:订单(?:号|编号)?|单号)(?:是|为)?[：:\s]*([A-Z0-9][A-Z0-9_-]{2,79})", re.I | re.ASCII)
ORDINAL = re.compile(r"(?:选|是)?第?([1-5一二两三四五])(?:[笔个单项]|号)?(?:那[笔单])?[。.!！]?")
ORDER_REFERENCE = re.compile(r"这笔|这单|这个订单|刚才那(?:笔|单)|该订单")
FOLLOW_UP = re.compile(r"还是不行|那怎么办|怎么处理|然后呢|接下来呢|这个问题|再查一下")
BORROW_REFERENCE = re.compile(r"这个桶|刚才那[个台]|这个网点|那[个台]桶|原来那[个台]")
LOCATION_CUE = re.compile(
    r"(?<!现)在(?!这[边里儿]|那[边里儿]|用|扫|借|还|手|身)[^，。？！]{2,}|刚到.{2,}|地铁|园区|[a-z]\s*(?:出)?口|号线|校区|门口|"
    r"网点.*[：:]|[东南西北](?:门|口)|桶身编号|设备编号|新[的个]桶|另一个桶|换了.{0,5}桶|"
    r"[\u4e00-\u9fff]{2,}(?:路|街|站|广场|商场|大厦)", re.I
)
TENTATIVE_LOCATION = re.compile(r"附近|旁边|可能|好像|应该|是不是|不确定|不记得|大概|不是")
STATION_ACCEPT = {"是", "是的", "对", "对的", "没错", "确认", "是这个网点", "就是这个网点", "就在那里"}
STATION_REJECT = {"不是", "不是这里", "不在这里", "不是这个网点", "换个网点", "都不是", "换个位置"}


def is_clarification(card: dict[str, Any], case: str) -> bool:
    return card.get("kind") == "clarification" and card.get("case") == case


def station_key(text: str) -> str:
    return "".join(normalize("NFKC", text).casefold().replace("站", "").replace("出口", "口").split())


def _short_reply(text: str) -> str:
    return "".join(text.split()).rstrip("。.!！")


def rejects_station(text: str, card: dict[str, Any]) -> bool:
    return is_clarification(card, "borrow_unavailable") and _short_reply(text) in STATION_REJECT


def is_station_choice_reply(text: str) -> bool:
    reply = _short_reply(text)
    return reply in STATION_ACCEPT or reply in STATION_REJECT


def order_id_hints(text: str) -> set[str]:
    return {match.upper() for match in ORDER_ID.findall(text) + LABELED_ID.findall(text)}


def choice_id(text: str, card: dict[str, Any], case: str) -> str | None:
    if not is_clarification(card, case):
        return None
    candidates = card.get("candidateIds", [])
    reply = _short_reply(text)
    if case in {"borrow_unavailable", "nearby_station", "return_failure"} and len(candidates) == 1:
        proposed = card.get("stationName", "")
        named = re.sub(r"^(?:是的[，,]?|是|就在|在)", "", reply)
        if reply in STATION_ACCEPT or (proposed and station_key(named) == station_key(proposed)):
            return candidates[0]
    match = ORDINAL.fullmatch(reply)
    if not match:
        return None
    index = "一二三四五".index(match[1].replace("两", "二")) if not match[1].isdigit() else int(match[1]) - 1
    return candidates[index] if index < len(candidates) else None


def select_order(state: AgentState, orders: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], bool]:
    text = state["user_message"]
    card = state.get("previous_card") or {}
    if corrected := re.search(r"(?:不是|说错了|记错了).*?[，,](?:而?是|改查|查)(.+)", text):
        text = corrected[1]
    if chosen := choice_id(text, card, "billing_dispute"):
        return [order for order in orders if order["id"] == chosen], True
    candidates = orders
    if card.get("kind") == "clarification" and card.get("case") == "billing_dispute":
        previous_ids = set(card.get("candidateIds", []))
        explicit_id = order_id_hints(text) or any(order["id"].upper() in text.upper() for order in orders)
        if previous_ids and not explicit_id and not re.search(r"不是|说错|另[一个]|改查", text):
            candidates = [order for order in orders if order["id"] in previous_ids]
    if selection := _order_clues(text, candidates):
        return selection
    if card.get("case") == "return_pending" and card.get("orderId") and ORDER_REFERENCE.search(text):
        return [order for order in orders if order["id"] == card["orderId"]], True
    if card.get("case") == "ticket_progress" and card.get("orderId") and (
        ORDER_REFERENCE.search(text) or re.search(r"复核|退款|退费|投诉|还伞后", text)
    ):
        return [order for order in orders if order["id"] == card["orderId"]], True
    if card.get("kind") == "billing" and (state.get("resuming") or ORDER_REFERENCE.search(text) or FOLLOW_UP.search(text)
                                         or re.search(r"复核|退款|退费|投诉|人工|工单", text)):
        return [order for order in orders if order["id"] == card.get("orderId")], True
    recent = state.get("prior_user_messages", [])
    previous = recent[-1] if recent else ""
    if re.search(r"借伞|借的伞|借了|订单|账单|扣款|扣费|计费", previous):
        if selection := _order_clues(previous, orders):
            return selection
    return candidates, True


def _order_clues(text: str, orders: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], bool] | None:
    compact = "".join(text.upper().split())
    hints = order_id_hints(text)
    hints.update(order["id"].upper() for order in orders if order["id"].upper() in compact)
    if hints:
        matched = [order for order in orders if order["id"].upper() in hints]
        return matched, len(hints) == len(matched)
    active = any(word in text for word in ("计费中", "还在计费", "还在扣", "进行中", "没关单"))
    completed = any(word in text for word in ("已完成", "已经结束", "已结束", "已关单"))
    candidates = [order for order in orders if (not active or order["status"] == "active")
                  and (not completed or order["status"] == "completed")]
    candidates, has_time = _by_order_time(text, candidates)
    amount = re.search(r"(?:[¥￥]\s*(\d+(?:\.\d{1,2})?)|(\d+(?:\.\d{1,2})?)\s*[元块])", text)
    if amount and not active:
        expected = Decimal(amount[1] or amount[2])
        candidates = [order for order in candidates if Decimal(str(order["total_amount"])) == expected]
    if any(word in text for word in ("最近一笔", "最新", "最近那单")) and not any(word in text for word in ("不是", "不要")):
        return candidates[:1], True
    if active or completed or has_time or amount:
        return candidates, True
    return None


def _by_order_time(text: str, orders: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], bool]:
    zone = ZoneInfo("Asia/Shanghai")
    reference_day = datetime.now(zone).date()
    day_offset = next((offset for word, offset in (("前天", 2), ("昨天", 1), ("今天", 0)) if word in text), None)
    date = re.search(r"(?:(\d{4})[年/-])?(\d{1,2})[月/-](\d{1,2})(?:日|号)?", text)
    time = re.search(r"(\d{1,2})[:：](\d{2})|(?<![\d])(\d{1,2})[点时](半|\d{1,2}分)?", text)
    period = next((hours for words, hours in (
        (("凌晨",), (0, 6)), (("早上", "上午"), (6, 12)), (("中午",), (11, 14)),
        (("下午",), (12, 19)), (("傍晚", "晚上"), (17, 24)),
    ) if any(word in text for word in words)), None)
    if day_offset is None and not (date or time or period):
        return orders, False

    matches = []
    for order in orders:
        if not order.get("started_at"):
            continue
        started = datetime.fromisoformat(order["started_at"])
        started = started.astimezone(zone) if started.tzinfo else started
        if day_offset is not None and started.date() != reference_day - timedelta(days=day_offset):
            continue
        if date and (started.month != int(date[2]) or started.day != int(date[3]) or (date[1] and started.year != int(date[1]))):
            continue
        if period and not period[0] <= started.hour < period[1]:
            continue
        if time:
            hour = int(time[1] or time[3])
            if period and period[0] >= 11 and hour < 12:
                hour += 12
            minutes = 30 if time[4] == "半" else int(time[2] or (time[4] or "0").rstrip("分"))
            if hour >= 24 or minutes >= 60 or abs((started.hour * 60 + started.minute) - (hour * 60 + minutes)) > 45:
                continue
        matches.append(order)
    return matches, True


def clarification_card(
    case: str, title: str, prompt: str, candidate_ids: list[str], options: list[dict[str, str]], *, hint: str = "",
) -> dict[str, Any]:
    return {
        "kind": "clarification", "case": case, "title": title, "prompt": prompt,
        "candidateIds": candidate_ids, "options": options, "hint": hint,
    }


def station_confirmation(candidates: list[dict[str, Any]]) -> dict[str, Any]:
    case, title = "borrow_unavailable", "确认网点"
    if not candidates:
        return clarification_card(case, title, "扫码失败的伞桶在哪个网点？", [], [], hint="发网点名、地标或桶身编号。")

    ids = [item["id"] for item in candidates]
    if len(candidates) == 1:
        name = candidates[0]["name"]
        return {
            **clarification_card(case, title, f"是{name}的伞桶吗？", ids, [
                {"label": "是，这个网点", "reply": "是这个网点"},
            ]),
            "stationName": name,
            "alternative": {"label": "换个网点", "reply": "换个网点"},
        }
    options = [{"label": item["name"], "reply": f"第{index}个"} for index, item in enumerate(candidates, start=1)]
    return {
        **clarification_card(case, title, "是哪个网点的伞桶？", ids, options),
        "alternative": {"label": "都不是", "reply": "换个网点"},
    }
