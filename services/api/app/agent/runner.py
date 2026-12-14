from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

from ..model_gateway.protocol import ModelGateway
from ..observability.types import TraceDecision
from ..tasks import PendingTask
from .dialogue import TurnPlan, prepare_turn
from ..tools.executor import ToolExecutor
from ..tools.types import ToolContext
from .events import AgentCompletedEvent, AgentEvent, AgentResult, ToolCompletedEvent, ToolStartedEvent
from .graph import build_support_graph
from .investigation import InvestigationRunner
from .investigation_evidence import investigation_for
from .reviews import CONFIRMATIONS, cancelled, confirmation_case
from .router import PROGRESS_LABELS, progress_labels
from .state import AgentState


class AgentRunner:
    def __init__(
        self, *, executor: ToolExecutor, max_tool_calls: int = 6,
        investigation: InvestigationRunner | None = None,
        intent_model: ModelGateway | None = None,
    ) -> None:
        self.max_tool_calls = max_tool_calls
        self._graph = build_support_graph(executor)
        self._investigation = investigation
        self._intent_model = intent_model

    async def prepare(
        self, *, user_id: str, conversation_id: str, request_id: str, text: str,
        prior: tuple[str, ...], previous_card: dict | None, tasks: list[PendingTask],
    ) -> TurnPlan:
        return await prepare_turn(
            user_id=user_id, conversation_id=conversation_id, request_id=request_id,
            text=text, prior=prior, previous_card=previous_card, tasks=tasks,
            gateway=self._intent_model, allow_investigation=self._investigation is not None,
        )

    def progress_labels(
        self,
        text: str,
        prior_user_messages: tuple[str, ...] = (),
        *,
        user_id: str = "",
        previous_card: dict[str, Any] | None = None,
    ) -> tuple[str, str, str]:
        scenario = investigation_for(user_id, text, previous_card) if self._investigation else None
        if scenario:
            return PROGRESS_LABELS[scenario]
        return progress_labels(text, prior_user_messages, previous_card)

    async def stream_turn(
        self,
        *,
        user_id: str,
        conversation_id: str,
        request_id: str,
        content: str,
        prior_user_messages: tuple[str, ...] = (),
        previous_card: dict[str, Any] | None = None,
        plan: TurnPlan | None = None,
        trace_id: str | None = None,
    ) -> AsyncIterator[AgentEvent]:
        if plan:
            content, previous_card, prior_user_messages = plan.text, plan.card, plan.prior
            if plan.direct:
                yield self._action_result(plan.scenario, *plan.direct, card=plan.card)
                return
        card = previous_card or {}
        case = card.get("case")
        confirmation = confirmation_case(content)
        if cancelled(content) and case in CONFIRMATIONS and (
            card.get("review") or card.get("kind") == "clarification" or card.get("outcome") == "review_available"
        ):
            yield self._action_result(case, "本次申请未提交。如需继续核查，可以再告诉我。",
                                      "review_cancelled", "用户取消了待确认的申请。")
            return
        if confirmation in {"billing_dispute", "return_failure", "return_pending", "duplicate_payment", "pickup_charge"}:
            if case == confirmation and card.get("outcome") == "review_submitted" and card.get("ticketId"):
                yield self._action_result(case, f"这笔申请已提交，工单号 {card['ticketId']}。",
                                          "review_submitted", "复用当前会话中的工单。", card)
                return
            if case != confirmation or not (
                (card.get("review") or {}).get("case") == confirmation
                or (case in {"return_pending", "duplicate_payment", "pickup_charge"} and card.get("step") == "submit")
            ):
                yield self._action_result(confirmation, "当前没有可提交的申请，请先核对订单。",
                                          "confirmation_required", "缺少当前会话有效的确认卡。")
                return
        previous_tools: AgentResult | None = None
        if self._investigation and (not plan or plan.investigation) and (scenario := investigation_for(user_id, content, previous_card)):
            context = ToolContext(
                user_id=user_id, conversation_id=conversation_id, request_id=request_id,
                tool_call_index=0, max_tool_calls=self.max_tool_calls,
                trace_id=trace_id,
            )
            async for event in self._investigation.stream(scenario, content, context, previous_card, prior_user_messages):
                if isinstance(event, AgentCompletedEvent) and event.result.error_code == "SUBJECT_MISMATCH":
                    previous_tools = event.result
                    break
                yield event
            if previous_tools is None:
                return
        current: AgentState = {
            "trace_id": trace_id,
            "user_id": user_id,
            "conversation_id": conversation_id,
            "request_id": request_id,
            "user_message": content,
            "prior_user_messages": list(prior_user_messages),
            "previous_card": previous_card,
            "scenario": "unknown",
            "stage": "classifying",
            "planned_tool": None,
            "tool_results": list(previous_tools.tool_results) if previous_tools else [],
            "executed_tools": list(previous_tools.executed_tools) if previous_tools else [],
            "tool_call_count": len(previous_tools.executed_tools) if previous_tools else 0,
            "max_tool_calls": self.max_tool_calls,
            "verified_response": "",
            "card": None,
            "error_code": None,
            "safe_fallback": False,
        }
        if plan and not plan.investigation and plan.scenario not in {"return_overcharge", "duplicate_payment"}:
            current.update(intent=plan.scenario, clues=plan.clues, require_station_confirmation=plan.confirm_station,
                           resuming=plan.action == "resume")
        config = {"recursion_limit": self.max_tool_calls * 2 + 10}
        async for update in self._graph.astream(current, config=config, stream_mode="updates"):
            for node_name, node_update in update.items():
                if not isinstance(node_update, dict):
                    continue
                current.update(node_update)
                if node_name == "plan_tool" and node_update.get("planned_tool"):
                    planned = node_update["planned_tool"]
                    yield ToolStartedEvent(
                        name=planned["name"],
                        arguments=planned["arguments"],
                    )
                if node_name == "execute_tool" and node_update.get("tool_results"):
                    result = node_update["tool_results"][-1]
                    yield ToolCompletedEvent(
                        name=result["name"],
                        status=result["status"],
                        call_id=result["call_id"],
                        error_code=result.get("error_code"),
                    )

        card = current.get("card")
        decision = current.get("decision")
        if decision is None and current["scenario"] == "ticket_progress" and not current.get("safe_fallback"):
            decision = TraceDecision("ticket_feedback" if "ticket_feedback" in current["executed_tools"] else "ticket_lookup",
                                     "按登录身份和工单版本核对，返回对客处理信息。", 0)
        elif decision is None and card and card.get("ticketId"):
            decision = TraceDecision("review_submitted", "用户确认后提交核查工单。", 0)
        elif decision is None and card and card.get("review"):
            decision = TraceDecision("review_available", "已核对订单，等待用户确认是否提交。", 0)
        elif decision is None and card and card.get("kind") == "clarification":
            if card["case"] == "pickup_charge":
                reason = "等待确认实际涉及的取伞订单" if card.get("step") != "submit" else "取伞与计费记录已核对，等待确认提交。"
            elif card["case"] == "billing_dispute":
                reason = "待确认要查询的订单"
            elif card.get("step") == "purpose":
                reason = "待确认借伞或还伞需求"
            else:
                reason = "待确认推测的网点" if card.get("candidateIds") else "缺少网点信息"
            decision = TraceDecision("review_available" if card.get("step") == "submit" else "needs_clarification", reason, 0)
        elif (current["scenario"] == "borrow_unavailable" and not current.get("safe_fallback")
              and "report_station_fault" not in current["executed_tools"]):
            decision = TraceDecision("no_fault_report", "订单、账户或库存限制，未计入设备报修。", 0)
        elif current["scenario"] == "borrow_unavailable" and not current.get("safe_fallback"):
            report = next((result.get("data") for result in current["tool_results"] if result["name"] == "report_station_fault"), None)
            note = f"报修 {report['id']}，状态 {report['status']}，24 小时独立报告 {report['reporter_count']} 人。" if report else "报修登记未成功。"
            decision = TraceDecision("evidence_missing", f"已定位网点，缺少本次扫码的开锁结果。{note}", 0)
        yield AgentCompletedEvent(
            AgentResult(
                scenario=current["scenario"],
                verified_response=current["verified_response"],
                card=card,
                executed_tools=tuple(current.get("executed_tools", [])),
                tool_results=tuple(current.get("tool_results", [])),
                safe_fallback=current.get("safe_fallback", False),
                error_code=current.get("error_code"),
                decision=decision,
            )
        )

    @staticmethod
    def _action_result(case: str, text: str, outcome: str, reason: str, card: dict | None = None) -> AgentCompletedEvent:
        return AgentCompletedEvent(AgentResult(
            scenario=case, verified_response=text, card=card, executed_tools=(), tool_results=(),
            safe_fallback=False, error_code=None, decision=TraceDecision(outcome, reason, 0),
        ))

    async def run_turn(
        self,
        *,
        user_id: str,
        conversation_id: str,
        request_id: str,
        content: str,
        prior_user_messages: tuple[str, ...] = (),
    ) -> AgentResult:
        result: AgentResult | None = None
        async for event in self.stream_turn(
            user_id=user_id,
            conversation_id=conversation_id,
            request_id=request_id,
            content=content,
            prior_user_messages=prior_user_messages,
        ):
            if isinstance(event, AgentCompletedEvent):
                result = event.result
        if result is None:
            raise RuntimeError("Agent graph completed without a result")
        return result
