from __future__ import annotations

import asyncio
import json
import unicodedata
from collections.abc import AsyncIterator
from typing import Any
from uuid import uuid4

from .agent.events import AgentCompletedEvent, ToolCompletedEvent, ToolStartedEvent
from .agent.reviews import confirmation_case
from .agent.runner import AgentRunner
from .agent.router import PROGRESS_LABELS
from .tasks import Transition
from .memory.service import MemoryService
from .model_gateway.protocol import ModelGateway, ModelGatewayError
from .model_gateway.types import VERIFIED_RESPONSE_MARKER, ModelMessage, ModelRequest, TextDelta
from .observability.service import TraceService, TraceSession
from .repository import SQLiteConversationRepository, StaleReplyError
from .schemas import MessageDTO


def progress_steps(labels: tuple[str, str, str], active_index: int) -> list[dict[str, str]]:
    return [
        {
            "label": label,
            "state": "complete" if index < active_index else "active" if index == active_index else "pending",
        }
        for index, label in enumerate(labels)
    ]


def encode_sse(event: str, data: dict[str, Any]) -> str:
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    return f"event: {event}\ndata: {payload}\n\n"


async def stream_support_reply(
    *,
    repository: SQLiteConversationRepository,
    agent_runner: AgentRunner,
    model_gateway: ModelGateway,
    memory_service: MemoryService,
    trace_service: TraceService,
    user_id: str,
    conversation_id: str,
    content: str,
    request_id: str,
    character_delay: float,
    reply_to: str | None = None,
) -> AsyncIterator[str]:
    trace_session = await trace_service.start_turn(
        request_id=request_id,
        conversation_id=conversation_id,
        user_id=user_id,
        content=content,
    )
    final_status = "cancelled"
    final_error_code: str | None = "STREAM_CLOSED"
    try:
        async for event in _stream_support_reply(
            repository=repository,
            agent_runner=agent_runner,
            model_gateway=model_gateway,
            memory_service=memory_service,
            trace_session=trace_session,
            user_id=user_id,
            conversation_id=conversation_id,
            content=content,
            request_id=request_id,
            character_delay=character_delay,
            reply_to=reply_to,
        ):
            yield event
    except asyncio.CancelledError:
        final_status = "cancelled"
        final_error_code = "CLIENT_DISCONNECTED"
        raise
    except Exception:
        final_status = "failed"
        final_error_code = "TURN_STREAM_ERROR"
        raise
    else:
        final_status = "completed"
        final_error_code = None
    finally:
        await trace_session.finish(final_status, final_error_code)


async def _stream_support_reply(
    *,
    repository: SQLiteConversationRepository,
    agent_runner: AgentRunner,
    model_gateway: ModelGateway,
    memory_service: MemoryService,
    trace_session: TraceSession,
    user_id: str,
    conversation_id: str,
    content: str,
    request_id: str,
    character_delay: float,
    reply_to: str | None,
) -> AsyncIterator[str]:
    assistant_id = str(uuid4())
    try:
        user_message = await repository.append_message(
            conversation_id, user_id, "user", content, request_id=request_id, reply_to=reply_to,
        )
    except StaleReplyError:
        trace_session.error_code = "STALE_CARD"
        trace_session.safe_fallback = True
        yield encode_sse("card.expired", {"requestId": request_id})
        return
    await memory_service.capture_user_message(
        user_id=user_id,
        conversation_id=conversation_id,
        message_id=user_message.id,
        content=content,
    )
    memory_context = await memory_service.build_context(
        user_id=user_id,
        conversation_id=conversation_id,
        current_message_id=user_message.id,
    )
    prior_user_messages = tuple(
        message.content
        for message in memory_context.recent_messages
        if message.role == "user"
    )
    latest = memory_context.recent_messages[-1] if memory_context.recent_messages else None
    if reply_to and (not latest or latest.id != reply_to):
        trace_session.error_code = "STALE_CARD"
        trace_session.safe_fallback = True
        yield encode_sse("card.expired", {"requestId": request_id})
        return
    previous_card = latest.card if latest and latest.role == "assistant" else None
    if confirmation_case(content) and not previous_card:
        previous_card = _prior_review_card(await repository.list_messages(conversation_id, user_id), user_message.id, content)
    trace_session.recent_message_count = len(memory_context.recent_messages)
    trace_session.summary_used = memory_context.summary is not None
    trace_session.long_term_memory_count = len(memory_context.long_term_memories)

    yield encode_sse(
        "message.started",
        {
            "requestId": request_id,
            "traceId": trace_session.id,
            "assistantId": assistant_id,
            "message": user_message.model_dump(mode="json"),
        },
    )
    labels = ("理解您的问题", "核对相关信息", "整理处理建议")
    yield encode_sse("progress.updated", {"steps": progress_steps(labels, 0)})
    plan = await agent_runner.prepare(
        user_id=user_id, conversation_id=conversation_id, request_id=request_id, text=content,
        prior=prior_user_messages, previous_card=previous_card,
        tasks=await repository.open_tasks(conversation_id, user_id),
    )
    trace_session.routing = plan.trace()
    labels = PROGRESS_LABELS[plan.scenario] if not plan.direct else labels
    yield encode_sse("progress.updated", {"steps": progress_steps(labels, 1)})

    agent_result = None
    async for agent_event in agent_runner.stream_turn(
        user_id=user_id,
        conversation_id=conversation_id,
        request_id=request_id,
        content=content,
        prior_user_messages=prior_user_messages,
        previous_card=previous_card,
        plan=plan,
        trace_id=trace_session.id,
    ):
        if isinstance(agent_event, ToolStartedEvent):
            yield encode_sse("tool.started", {"name": agent_event.name})
        elif isinstance(agent_event, ToolCompletedEvent):
            yield encode_sse(
                "tool.completed",
                {
                    "name": agent_event.name,
                    "status": agent_event.status,
                    "callId": agent_event.call_id,
                    "errorCode": agent_event.error_code,
                },
            )
        elif isinstance(agent_event, AgentCompletedEvent):
            agent_result = agent_event.result
            trace_session.scenario = agent_result.scenario
            trace_session.safe_fallback = agent_result.safe_fallback
            trace_session.error_code = agent_result.error_code
            trace_session.decision = agent_result.decision

    if agent_result is None:
        raise RuntimeError("Agent graph completed without a result")

    if character_delay:
        await asyncio.sleep(0.25)
    yield encode_sse("progress.updated", {"steps": progress_steps(labels, 2)})

    # Never send a model fragment containing unverified amounts or actions to the customer.
    guarded_reply = agent_result.decision is not None or agent_result.scenario in {
        "billing_dispute", "return_failure", "nearby_station", "borrow_unavailable", "unknown", "ticket_progress", "pickup_charge",
    }
    verified_response = (
        agent_result.verified_response if agent_result.decision or agent_result.scenario in {"billing_dispute", "return_failure"}
        else memory_service.personalize(agent_result.verified_response, memory_context)
    )
    system_prompt = (
        "你是公共雨伞客服。输出核验答复，允许调整换行，但请保留原有事实、金额、时间、结论和操作状态。"
        if guarded_reply else
        "你是公共雨伞客服。只允许使用已核验业务信息回答，不得编造订单、金额、"
        "网点库存或处理结果；不要承诺退款，不要声称已完成未执行的操作。"
        "可以按照系统上下文中保存的称呼、语言和回复风格调整表达。"
    )
    model_request = ModelRequest(
        request_id=request_id,
        conversation_id=conversation_id,
        max_retries=0 if guarded_reply else None,
        messages=[
            ModelMessage(role="system", content=system_prompt),
            memory_service.context_system_message(memory_context),
            *memory_service.recent_model_messages(memory_context),
            ModelMessage(
                role="user",
                content=(
                    f"用户问题：{content}\n\n"
                    f"{VERIFIED_RESPONSE_MARKER}\n{verified_response}"
                ),
            ),
        ],
    )
    response_parts: list[str] = []
    model_fallback_reason = None
    clarification = agent_result.card and agent_result.card.get("kind") == "clarification"
    maintenance_reply = agent_result.card and agent_result.card.get("kind") == "maintenance_report"
    direct_action = agent_result.decision and agent_result.decision.outcome in {
        "review_cancelled", "confirmation_required", "review_submitted", "no_fault_report",
    }
    if (plan.direct or clarification or maintenance_reply or direct_action or agent_result.scenario in {"return_pending", "ticket_progress", "pickup_charge"}
            or (agent_result.scenario == "unknown" and plan.fallback and plan.fallback != "STRUCTURED_UNAVAILABLE")):
        response_parts.append(verified_response)
    else:
        try:
            async for model_event in model_gateway.stream_chat(model_request):
                if isinstance(model_event, TextDelta) and model_event.delta:
                    response_parts.append(model_event.delta)
                    if not guarded_reply:
                        yield encode_sse("assistant.delta", {"delta": model_event.delta})
        except ModelGatewayError as error:
            model_fallback_reason = error.safe_code
            if not guarded_reply:
                separator = "\n\n" if response_parts else ""
                fallback = f"{separator}{verified_response}"
                for character in fallback:
                    punctuation_pause = 0.055 if character in "，。；！" else 0
                    await asyncio.sleep(character_delay + punctuation_pause)
                    response_parts.append(character)
                    yield encode_sse("assistant.delta", {"delta": character})

    assistant_response = "".join(response_parts).strip()
    if guarded_reply:
        if model_fallback_reason or _reply_facts(assistant_response) != _reply_facts(verified_response):
            model_fallback_reason = model_fallback_reason or (
                "VERIFIED_REPLY_FALLBACK" if assistant_response else "MODEL_NO_TEXT_OUTPUT"
            )
            assistant_response = verified_response
            trace_session.safe_fallback = True
            trace_session.error_code = model_fallback_reason
        if not clarification:
            for offset in range(0, len(assistant_response), 8):
                yield encode_sse("assistant.delta", {"delta": assistant_response[offset:offset + 8]})
    elif not assistant_response:
        model_fallback_reason = model_fallback_reason or "MODEL_NO_TEXT_OUTPUT"
        assistant_response = verified_response
        for character in assistant_response:
            yield encode_sse("assistant.delta", {"delta": character})

    if agent_result.card is not None and not guarded_reply:
        yield encode_sse("business_card", {"card": agent_result.card})
    yield encode_sse("progress.updated", {"steps": progress_steps(labels, 3)})

    action = plan.action
    if not agent_result.card and (agent_result.safe_fallback or any(
        tool["status"] != "success" for tool in agent_result.tool_results
    )):
        action = "retry"
    assistant_message = await repository.append_message(
        conversation_id,
        user_id,
        "assistant",
        assistant_response,
        card=agent_result.card,
        request_id=request_id,
        message_id=assistant_id,
        transition=Transition(agent_result.scenario, action, user_message.id),
    )
    assistant_message = await repository.with_resume_actions(assistant_message, user_id)
    await memory_service.compact_conversation(
        user_id=user_id,
        conversation_id=conversation_id,
    )
    if agent_result.card is not None and guarded_reply:
        yield encode_sse("business_card", {"card": agent_result.card})
    yield encode_sse(
        "assistant.completed",
        {
            "requestId": request_id,
            "traceId": trace_session.id,
            "modelFallbackReason": model_fallback_reason,
            "message": assistant_message.model_dump(mode="json"),
        },
    )


def _reply_facts(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", value)
    return "".join(char for char in normalized if not char.isspace() and char not in "*\x60")


def _prior_review_card(messages: list[MessageDTO], current_user_message_id: str, content: str) -> dict[str, Any] | None:
    current = next((index for index, item in enumerate(messages) if item.id == current_user_message_id), None)
    if current is None:
        return None
    for message in reversed(messages[:current]):
        if message.role == "assistant":
            return message.card
        if confirmation_case(message.content) != confirmation_case(content):
            break
    return None
