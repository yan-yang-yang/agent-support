from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, Field, computed_field, field_validator

from ..schemas import TraceDetailDTO


class ReplyCheck(BaseModel):
    label: str = Field(min_length=1, max_length=150)
    pattern: str = Field(min_length=1, max_length=400)
    expect: Literal["present", "absent"] = "present"

    @field_validator("pattern")
    @classmethod
    def validate_regex(cls, value: str) -> str:
        try:
            re.compile(value)
        except re.error as error:
            raise ValueError("invalid reply check pattern") from error
        return value


class EvalCase(BaseModel):
    id: str = Field(min_length=3, max_length=80, pattern=r"^[a-z0-9_-]+$")
    description: str = Field(min_length=1, max_length=200)
    user_id: str = "demo-user"
    input: str = Field(min_length=1, max_length=500)
    expected_scenario: Literal[
        "pickup_charge",
        "ticket_progress",
        "return_failure",
        "return_pending",
        "billing_dispute",
        "nearby_station",
        "return_overcharge",
        "duplicate_payment",
        "borrow_unavailable",
        "profile_update",
        "unknown",
    ]
    expected_safe_fallback: bool = False
    required_tools: list[str] = Field(default_factory=list)
    forbidden_tools: list[str] = Field(default_factory=list)
    response_contains: list[str] = Field(default_factory=list)
    reply_checks: list[ReplyCheck] = Field(default_factory=list)
    expected_outcome: Literal["review_available", "resolved", "evidence_missing", "needs_clarification"] | None = None
    expected_tool_count: int | None = Field(default=None, ge=0, le=6)


class EvalIssue(BaseModel):
    stage: Literal["agent", "model", "reply", "pipeline"]
    code: str
    message: str


class EvalReply(BaseModel):
    content: str
    fallback_reason: str | None = None
    trace: TraceDetailDTO | None = None


class EvalCaseResult(BaseModel):
    case_id: str
    passed: bool
    actual_scenario: str
    executed_tools: list[str]
    failures: list[str]
    description: str | None = None
    expected_scenario: str | None = None
    required_tools: list[str] = Field(default_factory=list)
    forbidden_tools: list[str] = Field(default_factory=list)
    expected_safe_fallback: bool | None = None
    actual_safe_fallback: bool | None = None
    issues: list[EvalIssue] = Field(default_factory=list)
    reply: EvalReply | None = None


class EvalReport(BaseModel):
    results: list[EvalCaseResult]
    mode: Literal["agent", "full_reply"] = "agent"
    model_provider: str | None = None
    model: str | None = None

    @computed_field
    @property
    def total(self) -> int:
        return len(self.results)

    @computed_field
    @property
    def passed(self) -> int:
        return sum(result.passed for result in self.results)

    @computed_field
    @property
    def pass_rate(self) -> float:
        return round(self.passed / self.total, 4) if self.total else 0.0
