from __future__ import annotations

from dataclasses import dataclass

from pydantic import BaseModel

from .investigation_evidence import (
    BillingWindow, DeviceHealth, Investigation, NearbyBorrow, OrderTimeline,
    Payments, ReturnReceipt, Scope, UnlockResult, captured, clock, money,
)


@dataclass(frozen=True, slots=True)
class Verdict:
    outcome: str
    title: str
    reply: str
    reason: str
    facts: tuple[tuple[str, str], ...] = ()


def missing(scenario: Investigation) -> Verdict:
    if scenario == "borrow_unavailable":
        return Verdict(
            "evidence_missing", "借伞情况待核实",
            "暂时没查到足够的设备记录。请告诉我网点名称和大致扫码时间，我再帮你核对。",
            "设备证据未齐全，无法确认开锁结果。",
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
    return _borrow_issue(reads)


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


def _borrow_issue(reads: dict[str, BaseModel | None]) -> Verdict:
    device = reads.get("device_health")
    unlock = reads.get("unlock_result")
    alternative = reads.get("nearby_borrow")
    if not isinstance(device, DeviceHealth):
        return missing("borrow_unavailable")
    station_state = "在线" if device.online else "离线"
    evidence = (("当前网点", device.station_name), ("设备状态", station_state), ("库存快照", str(device.available_umbrellas)))
    if isinstance(unlock, UnlockResult) and unlock.status == "succeeded":
        return Verdict(
            "resolved", "查到伞桩开锁记录",
            f"{device.station_name} 记录本次开锁成功。请检查雨伞有没有取出；若仍无法取出，可以提供设备编号复核。",
            "设备记录开锁成功，取伞结果仍由现场确认。",
            (*evidence, ("开锁记录", "成功")),
        )
    status = "设备反馈开锁失败" if isinstance(unlock, UnlockResult) and unlock.status == "failed" else "本次扫码缺少开锁结果"
    reply = f"{device.station_name} 设备{station_state}，库存快照显示 {device.available_umbrellas} 把，{status}，暂不能确认具体故障。"
    if isinstance(alternative, NearbyBorrow) and alternative.available_umbrellas > 0:
        reply += f"可前往约 {alternative.distance_m} 米外的 {alternative.station_name}，当前确认有 {alternative.available_umbrellas} 把可借。"
        evidence = (*evidence, ("可借替代网点", f"{alternative.station_name} · {alternative.distance_m} 米"))
    else:
        reply += "请提供设备编号和大致扫码时间，便于继续核对。"
    return Verdict(
        "evidence_missing", "借伞故障原因待核实", reply,
        "库存快照不能解释本次开锁，记录不足以确定故障原因。",
        (*evidence, ("开锁记录", status)),
    )
