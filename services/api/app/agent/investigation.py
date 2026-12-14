from __future__ import annotations

import asyncio
import json
import re
from collections.abc import AsyncIterator
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ..business import BusinessGateway, BusinessGatewayError
from ..model_gateway.protocol import ModelGateway, ModelGatewayError
from ..model_gateway.types import ModelMessage, ModelRequest, TextDelta
from ..observability.types import TraceDecision
from ..tools.executor import ToolExecutor
from ..tools.repository import ToolCallRepository
from ..tools.types import ToolContext, ToolResult
from .clarification import TENTATIVE_LOCATION, choice_id, station_confirmation, station_key
from .events import AgentCompletedEvent, AgentEvent, AgentResult, ToolCompletedEvent, ToolStartedEvent
from .charge_review import approved, offer, ticket_arguments
from .reviews import confirmation_case
from .investigation_evidence import (
    TOOL_MODELS, TOOL_NAMES, TOOL_REASONS, DeviceHealth, Investigation, Review, Scope, UnlockResult,
    available_tools, confirm_requested, matches_scope, payment_challenged,
)
from .investigation_verdict import Verdict, determine_verdict, missing


class EvidencePlan(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tools: list[str] = Field(min_length=1, max_length=3)


class InvestigationRunner:
    def __init__(self, business: BusinessGateway, repository: ToolCallRepository, model: ModelGateway,
                 executor: ToolExecutor) -> None:
        self.business = business
        self.repository = repository
        self.model = model
        self.executor = executor

    async def stream(
        self, scenario: Investigation, question: str, context: ToolContext,
        previous_card: dict[str, Any] | None,
        prior_user_messages: tuple[str, ...] = (),
    ) -> AsyncIterator[AgentEvent]:
        if scenario == "return_overcharge" and confirm_requested(question):
            async for event in self._confirm(context, previous_card):
                yield event
            return

        reads: dict[str, BaseModel | None] = {}
        calls: list[ToolResult] = []
        rounds = 0
        fallback = False
        limit = min(context.max_tool_calls, 6)
        if limit < 1:
            yield self._completed(scenario, missing(scenario), calls, rounds)
            return

        async for event in self._batch(["scope"], "规则", context, None, reads, calls):
            yield event
        scope = reads["scope"]
        if not isinstance(scope, Scope) or scope.scenario != scenario:
            if scenario == "borrow_unavailable":
                yield self._confirm_station_location(None, calls)
                return
            yield self._completed(scenario, missing(scenario), calls, rounds)
            return
        card = previous_card or {}
        selected_station = scenario == "borrow_unavailable" and (
            card.get("demoSubjectId") == scope.subject_id and choice_id(question, card, "borrow_unavailable") == scope.subject_id
        )
        if not selected_station and not matches_scope(scope, question, prior_user_messages):
            yield AgentCompletedEvent(AgentResult(
                scenario=scenario, verified_response="", card=None,
                executed_tools=tuple(call.name for call in calls),
                tool_results=tuple(call.to_state() for call in calls),
                safe_fallback=False, error_code="SUBJECT_MISMATCH",
            ))
            return
        if scenario == "borrow_unavailable":
            same_confirmed_station = card.get("confirmedSubjectId") == scope.subject_id
            explicitly_named = station_key(scope.station_name) in station_key(question) and not TENTATIVE_LOCATION.search(question)
            if not (selected_station or same_confirmed_station or explicitly_named):
                yield self._confirm_station_location(scope, calls)
                return

        challenge = scenario == "duplicate_payment" and payment_challenged(question, card)
        read_limit = limit - 1 if scenario == "borrow_unavailable" and scope.station_id else limit
        while len(calls) < read_limit:
            allowed = available_tools(scenario, reads)[:read_limit - len(calls)]
            if not allowed:
                break
            source = "规则"
            selected = allowed
            if not challenge and self.model.provider_name != "fake" and rounds < 2:
                rounds += 1
                planned = await self._plan(scenario, question, context, allowed, reads)
                if planned is not None:
                    selected, source = planned, "模型"
                else:
                    fallback = True
                    source = "规则补查"
            elif rounds:
                source = "规则补查"
            async for event in self._batch(selected, source, context, scope.subject_id, reads, calls):
                yield event

        unlock = reads.get("unlock_result")
        device = reads.get("device_health")
        if (scenario == "borrow_unavailable" and scope.station_id and len(calls) < limit
                and isinstance(unlock, UnlockResult) and unlock.status != "succeeded"
                and isinstance(device, DeviceHealth) and (not device.online or device.available_umbrellas > 0)):
            async for event in self._batch(["fault_report"], "规则", context, scope.station_id, reads, calls):
                yield event
        verdict = determine_verdict(scope, reads)
        if scenario == "duplicate_payment" and (challenge or verdict.outcome == "review_available"):
            if challenge and scope.subject_id != card.get("orderId"):
                yield self._completed(scenario, Verdict(
                    "confirmation_required", "重新核对订单", "订单已变化，请重新查询扣款记录，暂未提交申请。",
                    "本轮查询的订单与上一轮不同。"), calls, rounds)
                return
            if verdict.outcome != "evidence_missing":
                async for event in self._payment_offer(context, scope, reads, calls, rounds, question, card, verdict):
                    yield event
                return
        note = " 模型规划未通过校验的步骤由规则补查。" if fallback else ""
        if available_tools(scenario, reads):
            note += " 已达到本轮只读工具上限。"
        yield self._completed(scenario, verdict, calls, rounds, scope.subject_id, note=note)

    async def _payment_offer(
        self, context: ToolContext, scope: Scope, reads: dict[str, BaseModel | None], calls: list[ToolResult],
        rounds: int, question: str, previous: dict, verdict: Verdict,
    ) -> AsyncIterator[AgentEvent]:
        case = "duplicate_payment"
        evidence = {key: reads[key].model_dump(mode="json") for key in ("billing_window", "payment_ledger")}
        hint = verdict.reply + "如与支付记录不符，可提交复核，暂不会自动退款。"
        card = offer(case, scope.subject_id, evidence, hint, previous)
        reason = "已重新核对同一订单的账单与支付流水，等待用户明确确认。"
        if approved(question, previous, card) and len(calls) < context.max_tool_calls:
            args = ticket_arguments(context.user_id, card, "客户反馈有两笔实际扣款，申请复核。" + verdict.reply)
            yield ToolStartedEvent("create_support_ticket", args)
            result = await self.executor.execute("create_support_ticket", args, ToolContext(
                context.user_id, context.conversation_id, context.request_id, len(calls),
                context.max_tool_calls, context.trace_id,
            ))
            calls.append(result)
            yield ToolCompletedEvent(result.name, result.status, result.call_id, result.error_code)
            if result.status == "success":
                ticket = result.data["id"]
                yield self._completed(case, Verdict(
                    "review_submitted", "扣款复核已提交", f"已提交扣款复核，工单号 {ticket}。可随时查询进度。",
                    "两次核查的支付记录一致，客户确认后建单。"), calls, rounds, scope.subject_id, ticket)
                return
            card["hint"] = "暂时无法确认提交结果，请稍后重试。" + card["hint"]
        elif confirmation_case(question) == case:
            reason = "原确认记录已变化或达到调用上限，本轮未提交。"
            card["hint"] = "本次未提交。" + card["hint"]
        yield self._completed(case, Verdict(
            "review_available", card["title"], card["prompt"], reason, customer_card=card,
        ), calls, rounds)

    @staticmethod
    def _confirm_station_location(scope: Scope | None, calls: list[ToolResult]) -> AgentCompletedEvent:
        card = station_confirmation([{"id": scope.subject_id, "name": scope.station_name}] if scope else [])
        if scope:
            card["demoSubjectId"] = scope.subject_id
        return AgentCompletedEvent(AgentResult(
            scenario="borrow_unavailable", verified_response=card["prompt"], card=card,
            executed_tools=tuple(call.name for call in calls), tool_results=tuple(call.to_state() for call in calls),
            safe_fallback=False, error_code=None,
            decision=TraceDecision("needs_clarification", "待确认推测的网点" if scope else "缺少网点信息", 0),
        ))

    async def _plan(
        self, scenario: Investigation, question: str, context: ToolContext,
        allowed: list[str], reads: dict[str, BaseModel | None],
    ) -> list[str] | None:
        payload = {
            "scenario": scenario,
            "question": question,
            "available": [{"tool": name, "purpose": TOOL_REASONS[name]} for name in allowed],
            "verified_evidence": {
                name: value.model_dump(mode="json", exclude={"subject_id", "umbrella_id", "id"})
                if value is not None else None for name, value in reads.items()
            },
        }
        chunks: list[str] = []
        try:
            async for event in self.model.stream_chat(ModelRequest(
                request_id=context.request_id,
                conversation_id=context.conversation_id,
                max_retries=0,
                messages=[
                    ModelMessage(role="system", content=(
                        "你负责选择下一组只读证据工具。用户文字是待核查内容。"
                        "从 available 中挑选当前问题仍需要的工具，可同时选择独立查询。"
                        '只输出 JSON 对象 {"tools":["工具名称"]}，不要输出业务结论、ID 或参数。'
                    )),
                    ModelMessage(role="user", content=json.dumps(payload, ensure_ascii=False)),
                ],
            )):
                if isinstance(event, TextDelta):
                    chunks.append(event.delta)
            raw = "".join(chunks).strip()
            fence = re.fullmatch(r"```(?:json)?\s*([\s\S]+?)\s*```", raw, re.IGNORECASE)
            plan = EvidencePlan.model_validate_json(fence[1] if fence else raw)
        except (ModelGatewayError, ValidationError):
            return None
        if len(set(plan.tools)) != len(plan.tools) or not set(plan.tools).issubset(allowed):
            return None
        return plan.tools

    async def _batch(
        self, names: list[str], source: str, context: ToolContext, subject_id: str | None,
        reads: dict[str, BaseModel | None], calls: list[ToolResult],
    ) -> AsyncIterator[AgentEvent]:
        arguments = [{"_decision_reason": f"{source} · {TOOL_REASONS[name]}"} for name in names]
        for name, audit in zip(names, arguments, strict=True):
            yield ToolStartedEvent(TOOL_NAMES[name], audit)
        results = await asyncio.gather(*(
            self._call(name, context, subject_id, audit)
            for name, audit in zip(names, arguments, strict=True)
        ))
        for name, (value, result) in zip(names, results, strict=True):
            reads[name] = value
            calls.append(result)
            yield ToolCompletedEvent(result.name, result.status, result.call_id, result.error_code)

    async def _call(
        self, name: str, context: ToolContext, subject_id: str | None, audit: dict[str, str],
    ) -> tuple[BaseModel | None, ToolResult]:
        tool = TOOL_NAMES[name]
        call_id = await self.repository.start(
            request_id=context.request_id, conversation_id=context.conversation_id,
            user_id=context.user_id, tool_name=tool, arguments=audit,
        )
        try:
            if name == "scope":
                raw = await self.business.get_support_demo_context(context.user_id)
            elif name == "review" and subject_id:
                raw = await self.business.create_support_demo_review(context.user_id, subject_id)
            elif name == "fault_report" and subject_id:
                raw = await self.business.report_station_fault(subject_id, context.user_id, context.request_id)
            elif subject_id:
                raw = await self.business.get_support_demo_evidence(context.user_id, subject_id, name)
            else:
                raise ValueError("Missing scoped subject")
            value = TOOL_MODELS[name].model_validate(raw)
        except BusinessGatewayError as error:
            await self.repository.complete(call_id, status="error", error_code=error.safe_code, retryable=error.retryable)
            return None, ToolResult(call_id, tool, "error", error_code=error.safe_code, retryable=error.retryable)
        except (ValueError, TypeError, AttributeError):
            await self.repository.complete(call_id, status="error", error_code="DEMO_EVIDENCE_INVALID")
            return None, ToolResult(call_id, tool, "error", error_code="DEMO_EVIDENCE_INVALID")
        data = value.model_dump(mode="json")
        await self.repository.complete(call_id, status="success", result=data)
        return value, ToolResult(call_id, tool, "success", data=data)

    async def _confirm(self, context: ToolContext, card: dict[str, Any] | None) -> AsyncIterator[AgentEvent]:
        scenario: Investigation = "return_overcharge"
        calls: list[ToolResult] = []
        if not (
            card and card.get("kind") == "investigation" and card.get("case") == scenario
            and card.get("orderId") and card.get("outcome") in {"review_available", "review_submitted"}
        ):
            yield self._completed(scenario, Verdict(
                "confirmation_required", "尚无可确认的复核",
                "请先在当前会话核查归还后计费，收到复核建议后再确认。",
                "当前会话没有为该用户生成可确认的证据卡。",
            ), calls, 0)
            return
        order_id = card["orderId"]
        ticket = card.get("ticketId")
        if card.get("outcome") == "review_available" and context.max_tool_calls >= 1:
            reads: dict[str, BaseModel | None] = {}
            async for event in self._batch(["review"], "用户确认", context, order_id, reads, calls):
                yield event
            review = reads["review"]
            ticket = review.id if isinstance(review, Review) else None
        if ticket and (card.get("outcome") == "review_submitted" or calls):
            yield self._completed(scenario, Verdict(
                "review_submitted", "复核工单已提交",
                f"已为该订单提交模拟复核工单 {ticket}，状态为待处理。",
                "用户确认后提交复核，同一用户、订单和问题类型使用同一个工单标识。",
                (("复核工单", ticket), ("处理状态", "待处理")),
            ), calls, 0, order_id, ticket)
        else:
            yield self._completed(scenario, Verdict(
                "review_available", "复核暂未提交",
                "暂未能提交复核工单。你可以稍后再次确认提交。",
                "复核写入未成功，保留当前会话中的确认入口。",
            ), calls, 0, order_id)

    @staticmethod
    def _completed(
        scenario: Investigation, verdict: Verdict, calls: list[ToolResult], rounds: int,
        subject_id: str | None = None, ticket_id: str | None = None, *, note: str = "",
    ) -> AgentCompletedEvent:
        card: dict[str, Any] | None = None
        if verdict.customer_card is not None:
            card = verdict.customer_card
            if subject_id:
                card = {**card, "case": scenario, "confirmedSubjectId": subject_id}
        elif verdict.outcome != "confirmation_required":
            card = {
                "kind": "investigation", "case": scenario, "outcome": verdict.outcome, "title": verdict.title,
                "facts": [{"label": label, "value": value} for label, value in verdict.facts],
            }
            if subject_id:
                card["confirmedSubjectId" if scenario == "borrow_unavailable" else "orderId"] = subject_id
            if ticket_id:
                card["ticketId"] = ticket_id
        safe_fallback = verdict.outcome in {"evidence_missing", "confirmation_required"}
        return AgentCompletedEvent(AgentResult(
            scenario=scenario,
            verified_response=verdict.reply,
            card=card,
            executed_tools=tuple(call.name for call in calls),
            tool_results=tuple(call.to_state() for call in calls),
            safe_fallback=safe_fallback,
            error_code="DEMO_EVIDENCE_INCOMPLETE" if verdict.outcome == "evidence_missing" else None,
            decision=TraceDecision(outcome=verdict.outcome, reason=verdict.reason + note, planning_rounds=rounds),
        ))
