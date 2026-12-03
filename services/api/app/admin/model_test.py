from __future__ import annotations

from collections.abc import AsyncIterator
from time import monotonic
from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, StringConstraints

from ..model_gateway.protocol import ModelGateway, ModelGatewayError
from ..model_gateway.types import Completed, ModelMessage, ModelRequest, TextDelta, Usage
from ..sse import encode_sse


class ModelTestRequest(BaseModel):
    prompt: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


async def stream_model_test(gateway: ModelGateway, prompt: str) -> AsyncIterator[str]:
    request_id = f"model-test-{uuid4()}"
    started_at = monotonic()
    first_text_ms = None
    has_content = False
    finish_reason = None
    yield encode_sse("model.started", {"requestId": request_id})

    try:
        async for event in gateway.stream_chat(
            ModelRequest(
                request_id=request_id,
                messages=[ModelMessage(role="user", content=prompt)],
            )
        ):
            if isinstance(event, TextDelta) and event.delta:
                has_content = has_content or bool(event.delta.strip())
                if first_text_ms is None:
                    first_text_ms = round((monotonic() - started_at) * 1000)
                yield encode_sse("model.delta", {"delta": event.delta})
            elif isinstance(event, Usage):
                yield encode_sse("model.usage", {
                    "inputTokens": event.prompt_tokens,
                    "outputTokens": event.completion_tokens,
                    "totalTokens": event.total_tokens,
                })
            elif isinstance(event, Completed):
                finish_reason = event.finish_reason
    except ModelGatewayError as error:
        yield encode_sse("model.failed", {
            "code": error.safe_code,
            "httpStatus": error.status_code,
            "elapsedMs": round((monotonic() - started_at) * 1000),
        })
        return

    elapsed_ms = round((monotonic() - started_at) * 1000)
    if finish_reason is None or not has_content:
        yield encode_sse("model.failed", {
            "code": "INCOMPLETE_STREAM" if finish_reason is None else "NO_TEXT_OUTPUT",
            "httpStatus": None,
            "elapsedMs": elapsed_ms,
        })
        return

    yield encode_sse("model.completed", {
        "elapsedMs": elapsed_ms,
        "firstTextMs": first_text_ms,
        "finishReason": finish_reason,
    })


def create_model_test_router(gateway: ModelGateway) -> APIRouter:
    router = APIRouter(prefix="/model-test")

    @router.get("")
    async def model_info() -> dict[str, str]:
        return {"provider": gateway.provider_name, "model": gateway.model_name}

    @router.post("")
    async def test_model(payload: ModelTestRequest) -> StreamingResponse:
        return StreamingResponse(
            stream_model_test(gateway, payload.prompt),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
        )

    return router
