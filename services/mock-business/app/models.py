from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class Rental(BaseModel):
    id: str
    user_id: str
    order_id: str
    umbrella_id: str
    station_id: str
    started_at: datetime
    status: Literal["active", "completed"]


class Order(BaseModel):
    id: str
    user_id: str
    rental_id: str | None = None
    status: Literal["active", "completed", "cancelled"]
    started_at: datetime
    ended_at: datetime | None = None
    duration_minutes: int = Field(ge=0)
    total_amount: float = Field(ge=0)
    currency: str = "CNY"


class ReturnConfirmation(BaseModel):
    confirmed_at: datetime | None = None
    station_id: str | None = None


class BillingItem(BaseModel):
    code: str
    label: str
    amount: float = Field(ge=0)


class Billing(BaseModel):
    order_id: str
    currency: str = "CNY"
    items: list[BillingItem]
    total_amount: float = Field(ge=0)
    rule_version: str


class Station(BaseModel):
    id: str
    name: str
    address: str
    lat: float
    lng: float
    online: bool
    available_umbrellas: int = Field(ge=0)
    available_docks: int = Field(ge=0)
    updated_at: datetime
    distance_m: int | None = Field(default=None, ge=0)
    maintenance_status: Literal["available", "suspected", "unavailable"] = "available"


class StationFaultCreate(BaseModel):
    station_id: str = Field(min_length=1, max_length=80)
    user_id: str = Field(min_length=1, max_length=180)
    request_id: str = Field(min_length=8, max_length=80)
    dry_run: bool = False


class StationFault(BaseModel):
    id: str
    station_id: str
    station_name: str
    status: Literal["suspected", "unavailable", "resolved"]
    reporter_count: int
    first_reported_at: datetime
    last_reported_at: datetime


class SupportTicketCreate(BaseModel):
    user_id: str
    category: Literal["return_failure", "billing_dispute", "other"]
    references: dict[str, str] = Field(default_factory=dict)
    summary: str = Field(min_length=1, max_length=1000)
    idempotency_key: str = Field(min_length=8, max_length=120)


TicketStatus = Literal["open", "processing", "needs_info", "resolved"]


class TicketUpdate(BaseModel):
    status: Literal["processing", "needs_info", "resolved"]
    operator: str = Field(min_length=1, max_length=48)
    reply: str = Field(min_length=1, max_length=500)
    note: str = Field(default="", max_length=500)
    version: int = Field(ge=1)


class TicketFeedback(BaseModel):
    action: Literal["supplement", "solved", "reopen"]
    content: str = Field(default="", max_length=420)
    version: int = Field(ge=1)


class TicketEvent(BaseModel):
    at: datetime
    status: TicketStatus
    operator: str
    reply: str
    note: str = ""


class SupportTicket(BaseModel):
    id: str
    user_id: str
    category: Literal["return_failure", "billing_dispute", "other"]
    references: dict[str, str]
    summary: str
    status: TicketStatus
    created_at: datetime
    events: list[TicketEvent] = Field(default_factory=list)
    customer_confirmed: bool = False
    reconciliation: dict = Field(default_factory=dict)


class SupportDemoContext(BaseModel):
    scenario: Literal["return_overcharge", "duplicate_payment", "borrow_unavailable"]
    subject_id: str
    station_name: str
    station_id: str | None = None


class SupportDemoProfile(BaseModel):
    context: SupportDemoContext
    evidence: dict[str, dict[str, object]]


class SupportDemoReviewCreate(BaseModel):
    subject_id: str


class SupportDemoReview(BaseModel):
    id: str
    status: str
