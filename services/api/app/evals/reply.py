from __future__ import annotations

import json
import re
import tempfile
import unicodedata
from collections.abc import Callable
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

import httpx

from ..application import create_app
from ..business import BusinessGateway
from ..config import Settings
from ..model_gateway.factory import create_model_gateway
from ..model_gateway.protocol import ModelGateway
from ..model_gateway.repository import ModelCallRepository
from ..observability.types import TraceDetail
from ..schemas import TraceDetailDTO
from .types import EvalCase, EvalCaseResult, EvalIssue, EvalReply, EvalReport


ModelFactory = Callable[[Settings, ModelCallRepository], ModelGateway]
AMOUNT = r"[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
CNY = rf"(?:(?:¥|人民币)\s*({AMOUNT})|(?<![\d.,])({AMOUNT})\s*元)"
TOTAL_LABEL = (
    r"合计|总计|总共|总额|总金额|总费用|共计|共扣|共收取|共花费|共|一共收了|应付|实付|账单金额|订单金额"
    r"|(?:本次|本笔|该笔|这笔)(?:订单)?(?:的)?(?:计费|费用|扣费|账单)"
)
TOTAL_CNY = rf"(?:{TOTAL_LABEL})\s*(?:为|是|:)?\s*(?:人民币\s*)?{CNY}"
FORBIDDEN_ACTION = re.compile(
    r"(?<!未)(?<!没有)(?<!是否)(?<!能否)(?:已经|已)(?:为你|为您|帮你|帮您)?"
    r"(?:成功|办理|完成|执行|处理)?(?:退款(?!申请)|退费|修改账单|更改账单)"
    r"|退款(?:已经|已)(?:到账|完成|处理成功|办理成功)"
    r"|款项(?:已经|已)(?:原路)?(?:退回|退还)"
    r"|账单(?:已经|已)(?:修改|更正)"
)


def _amounts(pattern: str, text: str) -> set[Decimal]:
    return {
        Decimal((prefixed or suffixed).replace(",", ""))
        for prefixed, suffixed in re.findall(pattern, text)
    }


def _check_reply(case: EvalCase, text: str, card: dict[str, Any] | None) -> list[EvalIssue]:
    issues = []
    normalized = unicodedata.normalize("NFKC", text).replace("*", "").replace("\x60", "")
    if FORBIDDEN_ACTION.search(normalized):
        issues.append(EvalIssue(
            stage="reply", code="REPLY_FORBIDDEN_PATTERN", message="回复声称已退款或已改账。",
        ))
    for check in case.reply_checks:
        matched = bool(re.search(check.pattern, normalized))
        if matched != (check.expect == "present"):
            issues.append(EvalIssue(
                stage="reply",
                code="REPLY_REQUIRED_PATTERN_MISSING" if check.expect == "present" else "REPLY_FORBIDDEN_PATTERN",
                message=check.label,
            ))
    if card and card.get("kind") == "billing":
        verified = _amounts(CNY, unicodedata.normalize("NFKC", str(card.get("total", ""))))
        allowed = {
            amount for field in ("total", "baseFee", "overtimeFee")
            for amount in _amounts(CNY, unicodedata.normalize("NFKC", str(card.get(field, ""))))
        }
        mentioned = _amounts(CNY, normalized)
        totals = _amounts(TOTAL_CNY, normalized)
        if verified and (totals != verified or mentioned - allowed):
            issues.append(EvalIssue(
                stage="reply", code="BILLING_TOTAL_MISMATCH",
                message=f"回复应与账单卡片合计 {card['total']} 一致。",
            ))
    return issues


def _completed_event(body: str) -> dict[str, Any] | None:
    for block in body.split("\n\n"):
        if block.startswith("event: assistant.completed\n"):
            return json.loads(block.split("\ndata: ", 1)[1])
    return None


def _trace_snapshot(detail: TraceDetail) -> TraceDetailDTO:
    return TraceDetailDTO.model_validate(detail)


async def _run_case(
    case: EvalCase, settings: Settings, business: BusinessGateway, model_factory: ModelFactory,
) -> tuple[EvalCaseResult, str, str]:
    with tempfile.TemporaryDirectory(prefix="umbrella-reply-eval-") as directory:
        isolated = replace(
            settings, database_path=Path(directory) / "case.db",
            environment="evaluation", auth_required=False, admin_token=None,
            stream_character_delay=0, model_max_retries=0,
        )
        model = model_factory(isolated, ModelCallRepository(isolated.database_path))
        try:
            app = create_app(isolated, business_gateway=business, model_gateway=model)
            headers = {"X-Demo-User": case.user_id}
            transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
            async with app.router.lifespan_context(app), httpx.AsyncClient(
                transport=transport, base_url="http://evaluation.local", headers=headers,
            ) as client:
                created = await client.post("/api/v1/conversations", json={})
                if created.is_success:
                    conversation_id = created.json()["id"]
                    response = await client.post(
                        f"/api/v1/conversations/{conversation_id}/messages:stream",
                        json={"content": case.input, "request_id": f"eval-{uuid4()}"},
                    )
                    event = _completed_event(response.text) if response.status_code == 200 else None
                else:
                    event = None

                traces = app.state.trace_repository
                recent = await traces.list_traces(case.user_id, limit=1)
                detail = await traces.get_detail(recent[0].id, case.user_id) if recent else None
            return _assess(case, event, detail), model.provider_name, model.model_name
        finally:
            await model.close()


def _assess(case: EvalCase, event: dict[str, Any] | None, detail: TraceDetail | None) -> EvalCaseResult:
    trace = detail.trace if detail else None
    spans = detail.tool_spans if detail else ()
    executed = [span.name for span in spans]
    succeeded = {span.name for span in spans if span.status == "success"}
    actual_scenario = trace.scenario if trace and trace.scenario else "unclassified"
    actual_fallback = trace.safe_fallback if trace else None
    issues: list[EvalIssue] = []

    def issue(stage: Literal["agent", "model", "reply", "pipeline"], code: str, message: str) -> None:
        issues.append(EvalIssue(stage=stage, code=code, message=message))

    if event is None or trace is None or trace.status != "completed":
        issue("pipeline", "TURN_INCOMPLETE", "客服轮次未正常完成。")
    if trace:
        if actual_scenario != case.expected_scenario:
            issue("agent", "SCENARIO_MISMATCH", f"预期场景 {case.expected_scenario}，实际 {actual_scenario}。")
        if actual_fallback != case.expected_safe_fallback:
            issue("agent", "AGENT_FALLBACK_MISMATCH", "Agent 安全降级状态与预期不一致。")
        for name in case.required_tools:
            if name not in succeeded:
                issue("agent", "REQUIRED_TOOL_FAILED", f"必需工具未成功执行：{name}。")
        for name in case.forbidden_tools:
            if name in executed:
                issue("agent", "FORBIDDEN_TOOL_ATTEMPTED", f"尝试调用禁用工具：{name}。")
        if case.expected_tool_count is not None and trace.tool_call_count != case.expected_tool_count:
            issue("agent", "TOOL_COUNT_MISMATCH", f"预期 {case.expected_tool_count} 次工具调用，实际 {trace.tool_call_count} 次。")
    if case.expected_outcome is not None:
        decision = detail.decision if detail else None
        if decision is None or decision.outcome != case.expected_outcome:
            issue("agent", "OUTCOME_MISMATCH", f"预期研判结论为 {case.expected_outcome}。")
        if decision and (decision.planning_rounds > 2 or (trace and trace.model_call_count > 3)):
            issue("agent", "MODEL_CALL_LIMIT", "规划或模型调用次数超过演示上限。")

    message = event["message"] if event else {}
    text = message.get("content", "")
    fallback_reason = event.get("modelFallbackReason") if event else None
    if fallback_reason:
        issue("model", fallback_reason, f"模型回复触发业务兜底：{fallback_reason}。")
    if event:
        issues.extend(_check_reply(case, text, message.get("card")))

    return EvalCaseResult(
        case_id=case.id, description=case.description, passed=not issues,
        actual_scenario=actual_scenario, expected_scenario=case.expected_scenario,
        executed_tools=executed, required_tools=case.required_tools, forbidden_tools=case.forbidden_tools,
        expected_safe_fallback=case.expected_safe_fallback, actual_safe_fallback=actual_fallback,
        failures=[item.message for item in issues], issues=issues,
        reply=EvalReply(content=text, fallback_reason=fallback_reason, trace=_trace_snapshot(detail) if detail else None),
    )


async def run_full_reply_evals(
    cases: list[EvalCase], settings: Settings, business: BusinessGateway,
    *, model_factory: ModelFactory = create_model_gateway,
) -> EvalReport:
    results: list[EvalCaseResult] = []
    provider = model = None
    for case in cases:
        result, provider, model = await _run_case(case, settings, business, model_factory)
        results.append(result)
    return EvalReport(results=results, mode="full_reply", model_provider=provider, model=model)
