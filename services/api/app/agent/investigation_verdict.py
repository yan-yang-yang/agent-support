from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel

from ..tools.types import StationFaultRecord
from .investigation_evidence import (
    BillingWindow, DeviceHealth, Investigation, NearbyBorrow, OrderTimeline,
    Payments, ReturnReceipt, Scope, UnlockResult, captured, clock, money,
)
from .maintenance_reply import borrow_fault_reply


@dataclass(frozen=True, slots=True)
class Verdict:
    outcome: str
    title: str
    reply: str
    reason: str
    facts: tuple[tuple[str, str], ...] = ()
    customer_card: dict[str, Any] | None = None


def missing(scenario: Investigation) -> Verdict:
    if scenario == "borrow_unavailable":
        return Verdict(
            "evidence_missing", "借伞情况待核实",
            "抱歉，耽误您借伞了。暂时未能登记故障，请稍后重试。",
            "设备证据未齐全，无法确认开锁结果。",
            customer_card={"kind": "maintenance_report", "status": "not_recorded"},
        )
    return Verdict(
        "evidence_missing", "费用情况待核实",
        "当前记录不足以确认计费或扣款异常。请告诉我大致时间和网点，我再帮你核对。",
        "归还、账单或支付证据未齐全，无法确认费用异常。",
    )


def determine_verdict(scope: Scope, reads: dict[str, BaseModel | None]) -> Verdict:
    if scope.scenario == "return_overcharge":
        return _return_charge(reads)
    if scope.scenario == "duplicate_payment":
        return _duplicate_payment(reads)
    return _borrow_issue(scope, reads)


def _return_charge(reads: dict[str, BaseModel | None]) -> Verdict:
    receipt, timeline, billing, payments = (
        reads.get(name) for name in ("return_receipt", "order_timeline", "billing_window", "payment_ledger")
    )
    if not (
        isinstance(receipt, ReturnReceipt) and receipt.confirmed
        and isinstance(timeline, OrderTimeline) and receipt.umbrella_id == timeline.umbrella_id
        and timeline.opened_at <= receipt.returned_at <= timeline.closed_at
        and isinstance(billing, BillingWindow) and isinstance(payments, Payments)
        and captured(payments) == billing.total_cents
        and all(entry.status in {"captured", "authorization_reversed"} for entry in payments.entries)
    ):
        return missing("return_overcharge")

    cutoff = timeline.opened_at
    extra = 0
    for segment in sorted(billing.segments, key=lambda item: item.from_at):
        if segment.from_at != cutoff or segment.to_at <= cutoff or segment.from_at < receipt.returned_at < segment.to_at:
            return missing("return_overcharge")
        if segment.from_at >= receipt.returned_at:
            extra += segment.amount_cents
        cutoff = segment.to_at
    if not billing.segments or cutoff != timeline.closed_at or sum(s.amount_cents for s in billing.segments) != billing.total_cents:
        return missing("return_overcharge")

    return_time = clock(receipt.returned_at)
    close_time = clock(timeline.closed_at)
    paid = money(billing.total_cents)
    facts = (("伞桩确认归还", return_time), ("订单关闭", close_time), ("实际扣款", paid))
    if extra:
        amount = money(extra)
        return Verdict(
            "review_available", "发现归还后计费",
            f"伞桩在 {return_time} 确认归还，订单到 {close_time} 才关闭。实际扣款 {paid}，其中归还后计费 {amount}。"
            "可以提交模拟复核；如需提交，请回复「确认提交复核」。",
            "归还事件、关单时间、计费区间和实扣流水一致，账单包含归还后的费用。",
            (*facts, ("待复核金额", amount)),
        )
    return Verdict(
        "resolved", "归还及计费已核对",
        f"伞桩在 {return_time} 确认归还，订单在 {close_time} 关闭。实际扣款 {paid}，账单无归还之后的费用。",
        "完整账单区间和实扣金额已核对，归还后无计费。",
        facts,
    )


def _duplicate_payment(reads: dict[str, BaseModel | None]) -> Verdict:
    billing = reads.get("billing_window")
    payments = reads.get("payment_ledger")
    if isinstance(billing, BillingWindow) and isinstance(payments, Payments):
        settled = [entry for entry in payments.entries if entry.status == "captured"]
        reversed_holds = [entry for entry in payments.entries if entry.status == "authorization_reversed"]
        if len(settled) == len(payments.entries) == 2 and billing.total_cents > 0 and all(
            entry.amount_cents == billing.total_cents for entry in settled
        ):
            return Verdict(
                "review_available", "查到两笔入账",
                f"订单应付 {money(billing.total_cents)}，查到两笔已入账扣款，合计 {money(2 * billing.total_cents)}。",
                "同一订单有两笔与账单金额相同的实际扣款。")
        if len(settled) == 1 and len(payments.entries) == 2 and settled[0].amount_cents == billing.total_cents:
            second = next((entry for entry in payments.entries if entry.status in {"pending", "authorized", "refunded"}), None)
            if second:
                label = {"pending": "处理中", "authorized": "预授权中", "refunded": "已退款"}[second.status]
                return Verdict(
                    "resolved", "支付记录核对",
                    f"查到一笔已入账扣款 {money(billing.total_cents)}。另一笔 {money(second.amount_cents)} 的状态为{label}。",
                    "另一笔记录未显示为第二笔已入账扣款。", (("另一笔记录", label),))
        if (len(settled) == len(reversed_holds) == 1 and len(payments.entries) == 2
                and settled[0].amount_cents == billing.total_cents):
            paid, reversed_amount = money(billing.total_cents), money(reversed_holds[0].amount_cents)
            return Verdict(
                "resolved", "核对为一笔实际扣款",
                f"账单和支付流水一致，实际扣款 {paid}。另一条 {reversed_amount} 是已撤销的预授权，不计入实际支付。",
                "应付金额与唯一入账扣款一致，另一条记录为已撤销的预授权，可以结束查询。",
                (("实际扣款", paid), ("预授权", f"{reversed_amount} · 已撤销")),
            )
    return missing("duplicate_payment")


def _borrow_issue(scope: Scope, reads: dict[str, BaseModel | None]) -> Verdict:
    device = reads.get("device_health")
    unlock = reads.get("unlock_result")
    alternative = reads.get("nearby_borrow")
    if isinstance(unlock, UnlockResult) and unlock.status == "succeeded":
        return Verdict(
            "resolved", "请检查取伞口",
            f"抱歉，耽误您借伞了。{scope.station_name}的这次扫码已解锁，请检查能否取伞。",
            "设备记录开锁成功，取伞结果仍由现场确认。",
            (("网点", scope.station_name),),
        )
    if isinstance(device, DeviceHealth) and device.online and device.available_umbrellas == 0:
        tip = (f"您可以去{alternative.station_name}借伞。"
               if isinstance(alternative, NearbyBorrow) and alternative.available_umbrellas else "请稍后再试。")
        return Verdict(
            "resolved", "暂无可借雨伞", f"抱歉，{scope.station_name}目前无伞可借。{tip}",
            "设备在线但库存为零，未登记设备故障。", (("网点", scope.station_name), ("可借", "0 把")),
        )
    unlock_note = "设备反馈开锁失败" if isinstance(unlock, UnlockResult) and unlock.status == "failed" else "本次扫码缺少开锁结果"
    device_note = f"设备{'在线' if device.online else '离线'}，库存快照 {device.available_umbrellas} 把。" if isinstance(device, DeviceHealth) else "设备状态未取得。"
    report = reads.get("fault_report")
    fault = report if isinstance(report, StationFaultRecord) else None
    report_note = f"报修 {fault.id}，状态 {fault.status}，24 小时独立报告 {fault.reporter_count} 人。" if fault else "报修登记未成功。"
    replacement = alternative.station_name if isinstance(alternative, NearbyBorrow) and alternative.available_umbrellas > 0 else None
    reply, card = borrow_fault_reply(scope.station_name, fault, replacement)
    return Verdict(
        "evidence_missing", "设备故障反馈", reply, f"{unlock_note}。{device_note}{report_note}", customer_card=card,
    )
