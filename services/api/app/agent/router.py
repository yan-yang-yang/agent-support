from __future__ import annotations

import re
from typing import Any

from .clarification import FOLLOW_UP, LOCATION_CUE, ORDINAL, is_clarification, is_station_choice_reply, order_id_hints
from .state import Scenario


PROGRESS_LABELS: dict[Scenario, tuple[str, str, str]] = {
    "return_failure": ("识别还伞问题", "调用租借与网点工具", "整理处理建议"),
    "billing_dispute": ("识别计费问题", "核对订单线索", "整理费用说明"),
    "nearby_station": ("识别网点需求", "调用附近网点工具", "筛选可用位置"),
    "return_overcharge": ("识别归还后计费", "核对归还、关单和费用", "整理复核依据"),
    "duplicate_payment": ("识别疑似重复扣款", "核对账单与支付记录", "说明实际扣款"),
    "borrow_unavailable": ("识别扫码借伞异常", "核对网点位置", "反馈处理结果"),
    "profile_update": ("识别用户偏好", "安全保存偏好", "确认记忆结果"),
    "unknown": ("识别用户问题", "检查可处理范围", "提供下一步建议"),
}

BORROW_FAILURE = re.compile(
    r"借不出|借不了|借伞失败|不出伞|没出伞|不开锁|扫不上|扫不了|扫不出|扫不到|扫描失败|"
    r"(?:扫码|扫了码?|扫.*二维码|二维码扫).{0,10}(?:失败|没反应|无反应|没用|不成功|报错|识别不了|异常|系统繁忙)"
)


def route_scenario(
    text: str, prior_user_messages: tuple[str, ...] = (), previous_card: dict[str, Any] | None = None,
) -> Scenario:
    compact = "".join(text.lower().split())
    card = previous_card or {}
    if is_station_choice_reply(text):
        return "borrow_unavailable" if is_clarification(card, "borrow_unavailable") else "unknown"
    return_markers = ("还不了", "无法还", "不能还", "还伞失败", "插不进去", "插回", "归还失败", "还伞后")
    billing_markers = ("费用", "扣费", "扣款", "扣了", "计费", "金额", "退款", "多扣", "账单", "订单")
    nearby_markers = ("附近", "网点", "哪里能借", "哪里可以借", "哪里能还", "位置")
    profile_markers = (
        "以后叫我", "称呼我", "我叫", "常用网点", "回复简短", "简短一点", "回复详细", "详细一点",
        "用中文回复", "用英文回复",
    )
    if any(marker in compact for marker in profile_markers):
        return "profile_update"
    borrow = BORROW_FAILURE.search(compact)
    if any(marker in compact for marker in return_markers) or ("还伞" in compact and borrow):
        return "return_failure"
    if borrow:
        return "borrow_unavailable"
    if any(marker in compact for marker in billing_markers) or order_id_hints(text):
        return "billing_dispute"

    if card.get("kind") in {"maintenance_report", "stations"} and card.get("sourceStationId") and LOCATION_CUE.search(compact):
        if any(word in compact for word in ("其实", "说错", "换到", "换了")):
            return "borrow_unavailable"
    if card.get("kind") == "clarification":
        case = card.get("case")
        if case == "billing_dispute" and (
            ORDINAL.fullmatch(compact) or re.search(r"那[笔单]|[年月日点时]|早上|下午|晚上|昨天|最新|进行中|元|块|[¥￥]", compact)
        ):
            return "billing_dispute"
        if case == "borrow_unavailable" and not any(
            phrase in compact for phrase in ("哪里能", "哪里可以", "查附近", "附近有", "天气")
        ):
            return "borrow_unavailable"

    if FOLLOW_UP.search(compact):
        if card.get("kind") in {"maintenance_report", "stations"} and card.get("sourceStationId"):
            return "borrow_unavailable"
        if card.get("kind") == "billing":
            return "billing_dispute"
        if prior_user_messages:
            previous = route_scenario(prior_user_messages[-1])
            if previous in {"return_failure", "billing_dispute", "nearby_station", "borrow_unavailable"}:
                return previous
    if any(marker in compact for marker in nearby_markers) or "借伞" in compact:
        return "nearby_station"
    if "伞桩" in compact:
        return "return_failure"
    return "unknown"


def progress_labels(
    text: str,
    prior_user_messages: tuple[str, ...] = (),
    previous_card: dict[str, Any] | None = None,
) -> tuple[str, str, str]:
    return PROGRESS_LABELS[route_scenario(text, prior_user_messages, previous_card)]
