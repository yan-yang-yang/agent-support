from __future__ import annotations

import re
from typing import Any

from .clarification import FOLLOW_UP, LOCATION_CUE, ORDINAL, is_clarification, is_station_choice_reply, order_id_hints
from .reviews import confirmation_case
from .state import Scenario
from .tickets import about_ticket


PROGRESS_LABELS: dict[Scenario, tuple[str, str, str]] = {
    "pickup_charge": ("识别取伞计费问题", "核对开锁、取伞和计费", "整理核查信息"),
    "ticket_progress": ("识别工单", "核对处理进度", "整理处理结果"),
    "return_failure": ("识别还伞问题", "调用租借与网点工具", "整理处理建议"),
    "return_pending": ("识别还伞计费问题", "核对订单和归还记录", "整理核查信息"),
    "billing_dispute": ("识别计费问题", "核对订单线索", "整理费用说明"),
    "nearby_station": ("识别网点需求", "调用附近网点工具", "筛选可用位置"),
    "return_overcharge": ("识别归还后计费", "核对归还、关单和费用", "整理复核依据"),
    "duplicate_payment": ("识别疑似重复扣款", "核对账单与支付记录", "说明实际扣款"),
    "borrow_unavailable": ("识别扫码借伞异常", "核对网点位置", "反馈处理结果"),
    "profile_update": ("识别用户偏好", "安全保存偏好", "确认记忆结果"),
    "unknown": ("识别用户问题", "检查可处理范围", "提供下一步建议"),
}

PICKUP_FAILED = re.compile(r"没(?:能|有)?(?:拿到|取到|弹出|出)伞|伞没(?:有)?(?:弹|出|拿到|取到)|取不出|没拿到|没取到|没弹出|没出伞")
CHARGE = re.compile(r"计费|收费|扣费|扣款|扣钱|扣了|在扣|扣我|起单|生成.*订单")
BORROW_FAILURE = re.compile(
    r"借不出|借不了|借伞失败|不出伞|没出伞|伞没弹|没弹出|不开锁|扫不上|扫不了|扫不出|扫不到|扫描失败|"
    r"(?:扫码|扫了码?|扫.*二维码|二维码扫).{0,10}(?:失败|没反应|无反应|没用|不成功|报错|识别不了|异常|系统繁忙)"
)
ORDER_LIMIT = re.compile(r"未(?:结束|完成|归还|关闭)|(?:订单|租借).{0,6}(?:进行中|没结束|没关|没还)|有伞未还|还有伞没还|存在租借")
ACCOUNT_LIMIT = re.compile(r"支付失败|支付异常|未支付|欠费|余额不足|授权失败|未授权|账户异常|账号异常|信用不足|无权限|未登录|押金不足")
NO_STOCK = re.compile(r"无库存|没库存|库存不足|暂无可借|没有可借|已借完")
NEARBY_QUERY = re.compile(r"哪里(?:有|可以|能|可)|哪儿(?:有|能|可以)|附近.{0,6}(?:借|还|有伞|网点|伞桩)|查附近")


def borrow_restriction(text: str) -> str | None:
    compact = "".join(text.split())
    if ORDER_LIMIT.search(compact):
        return "order"
    if ACCOUNT_LIMIT.search(compact):
        return "account"
    if NO_STOCK.search(compact):
        return "stock"
    return None
RETURN_CLAIM = re.compile(r"还伞|归还|还了|还过了|还的伞|还完|插回|伞已还|伞已插|伞(?:已经|已)?[放搁留插]在.{0,8}(?:桩|桶)里")
ONGOING_BILLING = re.compile(r"(?:仍|还|一直|继续)(?:然|是)?(?:在|显示|提示)?(?:计费|扣费|扣款|扣钱)|计费中|(?:订单|租借)(?:还)?(?:没结束|结束不了|关不上|关不了|还不上|没关单)")
CLOSED_BILLING = re.compile(r"(?:订单|租借)(?:已|已经)?(?:结束|关闭|关单)|账单已结|已经关单|已关单")
RETURN_BILLING_CONCERN = re.compile(r"还在涨|一直涨|又扣|多扣|扣了|费用不对|账单不对|收费不对|多计费|表.{0,4}还在走")


def route_scenario(
    text: str, prior_user_messages: tuple[str, ...] = (), previous_card: dict[str, Any] | None = None,
) -> Scenario:
    compact = "".join(text.lower().split())
    card = previous_card or {}
    if about_ticket(text.strip(), card):
        return "ticket_progress"
    if PICKUP_FAILED.search(compact) and CHARGE.search(compact):
        return "pickup_charge"
    if is_clarification(card, "pickup_charge") and (
        compact in {"是这笔，没拿到伞", "不是这笔", "伞已经拿到了", "我没拿到伞"}
        or order_id_hints(text) or ORDINAL.fullmatch(compact)
    ):
        return "pickup_charge"
    confirmation = confirmation_case(text)
    if confirmation == "billing_dispute":
        return "billing_dispute"
    if confirmation == "return_failure":
        return "return_failure"
    if confirmation == "return_pending":
        return "return_pending"
    if is_station_choice_reply(text):
        if is_clarification(card, "return_failure"):
            return "return_failure"
        if is_clarification(card, "nearby_station"):
            return "nearby_station"
        if is_clarification(card, "return_pending"):
            return "return_pending"
        return "borrow_unavailable" if is_clarification(card, "borrow_unavailable") else "unknown"
    return_markers = ("还不了", "无法还", "不能还", "还伞失败", "插不进去", "插不进", "插回", "归还失败", "还伞后", "满桩", "没空位")
    billing_markers = ("费用", "扣费", "扣款", "扣了", "计费", "金额", "退款", "退费", "复核", "多扣", "账单", "订单")
    nearby_markers = ("附近", "网点", "哪里能借", "哪里可以借", "哪里能还", "位置")
    profile_markers = (
        "以后叫我", "称呼我", "我叫", "常用网点", "回复简短", "简短一点", "回复详细", "详细一点",
        "用中文回复", "用英文回复",
    )
    if any(marker in compact for marker in profile_markers):
        return "profile_update"
    borrow = BORROW_FAILURE.search(compact)
    if borrow_restriction(compact) and (borrow or "扫码" in compact or "借伞" in compact or is_clarification(card, "borrow_unavailable")):
        return "borrow_unavailable"
    if NEARBY_QUERY.search(compact) and not borrow and not any(word in compact for word in return_markers):
        return "nearby_station"
    if RETURN_CLAIM.search(compact) and not CLOSED_BILLING.search(compact) and (
        ONGOING_BILLING.search(compact) or RETURN_BILLING_CONCERN.search(compact)
    ):
        return "return_pending"
    if is_clarification(card, "return_pending") and not CLOSED_BILLING.search(compact) and not borrow:
        if not any(phrase in compact for phrase in ("哪里能", "哪里可以", "查附近", "附近有", "天气", "重复扣", "扣了两次")):
            return "return_pending"
    if any(marker in compact for marker in return_markers) or ("还伞" in compact and borrow):
        return "return_failure"
    if borrow:
        return "borrow_unavailable"
    if is_clarification(card, "return_failure") and not any(word in compact for word in (*billing_markers, "天气", "借伞")):
        return "return_failure"
    if is_clarification(card, "nearby_station") and not any(word in compact for word in (*billing_markers, "天气")):
        return "nearby_station"
    if card.get("kind") == "rental" and re.search(r"提交|工单|人工|投诉", compact):
        return "return_failure"
    if (any(marker in compact for marker in billing_markers) or order_id_hints(text)
            or (card.get("kind") == "billing" and re.search(r"提交|工单|人工|投诉", compact))):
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
        if card.get("kind") == "rental":
            return "return_failure"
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
