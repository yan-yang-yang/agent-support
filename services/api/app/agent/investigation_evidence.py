from __future__ import annotations

from datetime import datetime
import re
from typing import Literal

from pydantic import AwareDatetime, BaseModel, NonNegativeInt

from ..tools.types import StationFaultRecord
from .clarification import LOCATION_CUE, choice_id, is_clarification, order_id_hints, station_key
from .router import CLOSED_BILLING, RETURN_CLAIM, borrow_restriction, route_scenario
from .reviews import DECLINE, confirmation_case


Investigation = Literal["return_overcharge", "duplicate_payment", "borrow_unavailable"]
PROFILES: dict[str, Investigation] = {
    "demo-return-fee-user": "return_overcharge",
    "demo-duplicate-payment-user": "duplicate_payment",
    "demo-borrow-failure-user": "borrow_unavailable",
}
REVIEW_CONFIRMATION = "确认提交复核"


class Scope(BaseModel):
    scenario: Investigation
    subject_id: str
    station_name: str
    station_id: str | None = None


class ReturnReceipt(BaseModel):
    returned_at: AwareDatetime
    umbrella_id: str
    confirmed: bool


class OrderTimeline(BaseModel):
    opened_at: AwareDatetime
    closed_at: AwareDatetime
    umbrella_id: str


class ChargeSegment(BaseModel):
    from_at: AwareDatetime
    to_at: AwareDatetime
    amount_cents: NonNegativeInt


class BillingWindow(BaseModel):
    total_cents: NonNegativeInt
    segments: list[ChargeSegment]


class PaymentEntry(BaseModel):
    status: Literal["captured", "authorization_reversed", "authorized", "pending", "refunded"]
    amount_cents: NonNegativeInt


class Payments(BaseModel):
    entries: list[PaymentEntry]


class DeviceHealth(BaseModel):
    station_name: str
    online: bool
    available_umbrellas: NonNegativeInt


class UnlockResult(BaseModel):
    status: Literal["missing", "failed", "succeeded"]


class NearbyBorrow(BaseModel):
    station_name: str
    available_umbrellas: NonNegativeInt
    distance_m: NonNegativeInt


class Review(BaseModel):
    id: str
    status: Literal["open"]


TOOL_MODELS: dict[str, type[BaseModel]] = {
    "scope": Scope,
    "return_receipt": ReturnReceipt,
    "order_timeline": OrderTimeline,
    "billing_window": BillingWindow,
    "payment_ledger": Payments,
    "device_health": DeviceHealth,
    "unlock_result": UnlockResult,
    "nearby_borrow": NearbyBorrow,
    "review": Review,
    "fault_report": StationFaultRecord,
}
TOOL_NAMES = {
    "scope": "get_support_demo_context",
    "return_receipt": "get_return_receipt",
    "order_timeline": "get_order_timeline",
    "billing_window": "get_billing_window",
    "payment_ledger": "get_payment_ledger",
    "device_health": "get_device_health",
    "unlock_result": "get_unlock_result",
    "nearby_borrow": "find_verified_borrow_station",
    "review": "create_support_demo_review",
    "fault_report": "report_station_fault",
}
TOOL_REASONS = {
    "scope": "按当前登录身份定位这次咨询的业务对象",
    "return_receipt": "用户描述已归还，需要查伞桩是否登记成功",
    "order_timeline": "用户描述仍在计费，需要核对订单何时关闭",
    "billing_window": "用账单计费区间或应付金额核对争议",
    "payment_ledger": "区分已入账扣款和撤销的预授权",
    "device_health": "库存显示有伞，需要核对伞桩是否在线",
    "unlock_result": "需要查该用户本次扫码的开锁结果",
    "nearby_borrow": "本次开锁原因待核实，查询可用的替代网点",
    "review": "当前用户确认提交该订单的复核申请",
    "fault_report": "网点已确认且未核实成功借伞，登记设备疑似故障",
}


def confirm_requested(text: str) -> bool:
    return text.strip().rstrip("。.!！").strip() == REVIEW_CONFIRMATION


def payment_challenged(text: str, card: dict) -> bool:
    if (card.get("case") != "duplicate_payment" or not card.get("orderId") or DECLINE.search(text)
            or re.search(r"另外|另一单|换个订单|还伞|借伞|归还|扫码", text)):
        return False
    return bool(
        confirmation_case(text) == "duplicate_payment"
        or re.search(r"复核|再核对|我确定.*扣|两笔都扣|还是扣了|两次都扣|不同意|有异议", text)
        or (text == "请再查一下" and card.get("step") == "submit")
    )


def investigation_for(user_id: str, text: str, previous_card: dict | None = None) -> Investigation | None:
    scenario = PROFILES.get(user_id.partition("~")[0])
    if scenario == "return_overcharge" and confirm_requested(text):
        return scenario
    compact = "".join(text.split())
    if scenario == "return_overcharge":
        if route_scenario(text, previous_card=previous_card) == "return_pending":
            return None
        return_context = is_clarification(previous_card or {}, "return_pending")
        if (RETURN_CLAIM.search(compact) or (return_context and CLOSED_BILLING.search(compact))) and any(
            word in compact for word in ("计费", "扣费", "扣款")
        ):
            return scenario
        if return_context and CLOSED_BILLING.search(compact) and "费用" in compact:
            return scenario
    elif scenario == "duplicate_payment":
        if payment_challenged(compact, previous_card or {}):
            return scenario
        if any(word in compact for word in ("扣了两次", "扣了2次", "扣了两笔", "重复扣", "两笔扣款", "两次扣款")):
            return scenario
    elif scenario == "borrow_unavailable":
        if borrow_restriction(compact):
            return None
        card = previous_card or {}
        if is_clarification(card, "borrow_unavailable"):
            if card.get("demoSubjectId") and choice_id(text, card, "borrow_unavailable") == card["demoSubjectId"]:
                return scenario
            return None
        if route_scenario(text) == "borrow_unavailable":
            return scenario
    if scenario and previous_card and previous_card.get("case") == scenario and compact in {
        "还是不行", "那怎么办", "怎么处理", "请再查一下", "帮我再查一下",
    }:
        return scenario
    return None


def matches_scope(scope: Scope, text: str, prior_user_messages: tuple[str, ...]) -> bool:
    if scope.scenario != "borrow_unavailable":
        order_ids = order_id_hints(text)
        return not order_ids or order_ids == {scope.subject_id.upper()}

    name = station_key(scope.station_name)
    current = station_key(text)
    previous = prior_user_messages[-1] if prior_user_messages else ""
    # A location in this message takes precedence over the immediately preceding turn.
    if name in current:
        return True
    if LOCATION_CUE.search(text) or (name.endswith("口") and len(name) > 2 and name[:-2] in current):
        return False
    if LOCATION_CUE.search(previous):
        return name in station_key(previous)
    return True


def available_tools(scenario: Investigation, reads: dict[str, BaseModel | None]) -> list[str]:
    if scenario == "return_overcharge":
        names = ("return_receipt", "order_timeline")
        receipt = reads.get("return_receipt")
        timeline = reads.get("order_timeline")
        if isinstance(receipt, ReturnReceipt) and receipt.confirmed and isinstance(timeline, OrderTimeline):
            if receipt.umbrella_id == timeline.umbrella_id and timeline.opened_at <= receipt.returned_at <= timeline.closed_at:
                names = ("billing_window", "payment_ledger")
    elif scenario == "duplicate_payment":
        names = ("billing_window", "payment_ledger")
    else:
        names = ("device_health", "unlock_result")
        if "device_health" in reads and "unlock_result" in reads:
            unlock = reads["unlock_result"]
            names = () if isinstance(unlock, UnlockResult) and unlock.status == "succeeded" else ("nearby_borrow",)
    return [name for name in names if name not in reads]


def money(cents: int) -> str:
    return f"¥{cents // 100}.{cents % 100:02d}"


def clock(value: datetime) -> str:
    return value.strftime("%H:%M")


def captured(payments: Payments) -> int:
    return sum(entry.amount_cents for entry in payments.entries if entry.status == "captured")
