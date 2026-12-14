from __future__ import annotations

import secrets
from typing import Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, status

from .models import (
    Billing,
    Order,
    Rental,
    ReturnConfirmation,
    Station,
    StationFault,
    StationFaultCreate,
    SupportDemoContext,
    SupportDemoReview,
    SupportDemoReviewCreate,
    SupportTicket,
    SupportTicketCreate,
    TicketFeedback,
    TicketUpdate,
)
from .tickets import customer_view
from .store import BusinessRecordNotFoundError, SeedStore


router = APIRouter(prefix="/v1")


def get_store(request: Request) -> SeedStore:
    return request.app.state.store


def require_internal_token(
    request: Request,
    x_internal_token: str | None = Header(default=None),
) -> None:
    expected_token: str = request.app.state.internal_token
    if x_internal_token is None or not secrets.compare_digest(x_internal_token, expected_token):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid internal token")


def not_found(error: BusinessRecordNotFoundError) -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(error))


@router.get(
    "/users/{user_id}/active-rental",
    response_model=Rental,
    dependencies=[Depends(require_internal_token)],
)
def get_active_rental(user_id: str, store: SeedStore = Depends(get_store)) -> Rental:
    try:
        return store.get_active_rental(user_id)
    except BusinessRecordNotFoundError as error:
        raise not_found(error) from error


@router.get(
    "/users/{user_id}/orders",
    response_model=list[Order],
    dependencies=[Depends(require_internal_token)],
)
def list_orders(
    user_id: str,
    limit: int = Query(default=10, ge=1, le=50),
    store: SeedStore = Depends(get_store),
) -> list[Order]:
    try:
        return store.list_orders(user_id, limit)
    except BusinessRecordNotFoundError as error:
        raise not_found(error) from error


@router.get("/users/{user_id}/orders/{order_id}/pickup", dependencies=[Depends(require_internal_token)])
def pickup_result(user_id: str, order_id: str, store: SeedStore = Depends(get_store)) -> dict:
    try:
        return store.get_pickup_result(user_id, order_id)
    except BusinessRecordNotFoundError as error:
        raise not_found(error) from error


@router.get(
    "/users/{user_id}/orders/{order_id}/return-confirmation",
    response_model=ReturnConfirmation,
    dependencies=[Depends(require_internal_token)],
)
def get_return_confirmation(user_id: str, order_id: str, store: SeedStore = Depends(get_store)) -> ReturnConfirmation:
    try:
        return store.get_return_confirmation(user_id, order_id)
    except BusinessRecordNotFoundError as error:
        raise not_found(error) from error


@router.get(
    "/orders/{order_id}/billing",
    response_model=Billing,
    dependencies=[Depends(require_internal_token)],
)
def get_billing(order_id: str, store: SeedStore = Depends(get_store)) -> Billing:
    try:
        return store.get_billing(order_id)
    except BusinessRecordNotFoundError as error:
        raise not_found(error) from error


@router.get(
    "/stations/nearby",
    response_model=list[Station],
    dependencies=[Depends(require_internal_token)],
)
def find_nearby_stations(
    lat: float = Query(ge=-90, le=90),
    lng: float = Query(ge=-180, le=180),
    purpose: Literal["borrow", "return"] = "return",
    radius_m: int = Query(default=3000, alias="radius", ge=100, le=20_000),
    store: SeedStore = Depends(get_store),
) -> list[Station]:
    return store.find_nearby_stations(
        lat=lat,
        lng=lng,
        purpose=purpose,
        radius_m=radius_m,
    )


@router.get(
    "/stations/search",
    response_model=list[Station],
    dependencies=[Depends(require_internal_token)],
)
def search_stations(
    query: str = Query(min_length=1, max_length=500), store: SeedStore = Depends(get_store),
) -> list[Station]:
    return store.search_stations(query)


@router.get(
    "/stations/{station_id}",
    response_model=Station,
    dependencies=[Depends(require_internal_token)],
)
def get_station(station_id: str, store: SeedStore = Depends(get_store)) -> Station:
    try:
        return store.get_station(station_id)
    except BusinessRecordNotFoundError as error:
        raise not_found(error) from error


fault_router = APIRouter(prefix="/station-faults", dependencies=[Depends(require_internal_token)])


@fault_router.post("", response_model=StationFault, status_code=status.HTTP_201_CREATED)
def report_station_fault(payload: StationFaultCreate, store: SeedStore = Depends(get_store)) -> StationFault:
    try:
        return store.report_station_fault(payload)
    except BusinessRecordNotFoundError as error:
        raise not_found(error) from error


@fault_router.get("", response_model=list[StationFault])
def list_station_faults(store: SeedStore = Depends(get_store)) -> list[StationFault]:
    return store.list_station_faults()


@fault_router.post("/{fault_id}/resolve", response_model=StationFault)
def resolve_station_fault(fault_id: str, store: SeedStore = Depends(get_store)) -> StationFault:
    try:
        return store.resolve_station_fault(fault_id)
    except BusinessRecordNotFoundError as error:
        raise not_found(error) from error


router.include_router(fault_router)


@router.post(
    "/support-tickets",
    response_model=SupportTicket,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_internal_token)],
)
def create_support_ticket(
    payload: SupportTicketCreate,
    store: SeedStore = Depends(get_store),
) -> SupportTicket:
    try:
        return store.create_ticket(payload)
    except BusinessRecordNotFoundError as error:
        raise not_found(error) from error


@router.get(
    "/support-tickets/{ticket_id}",
    response_model=SupportTicket,
    dependencies=[Depends(require_internal_token)],
)
def get_support_ticket(ticket_id: str, store: SeedStore = Depends(get_store)) -> SupportTicket:
    try:
        return store.get_ticket(ticket_id)
    except BusinessRecordNotFoundError as error:
        raise not_found(error) from error


ticket_router = APIRouter(dependencies=[Depends(require_internal_token)])


@ticket_router.get("/support-tickets")
def admin_tickets(store: SeedStore = Depends(get_store)) -> list[dict]:
    return [dict(ticket.model_dump(), next_event=store.next_event(ticket)) for ticket in store.tickets.list_tickets()]


@ticket_router.post("/support-tickets/{ticket_id}/simulate")
def simulate_ticket(ticket_id: str, stage: Literal["receipt", "settle"], version: int,
                    store: SeedStore = Depends(get_store)) -> dict:
    try:
        store.simulate_ticket_event(ticket_id, version, stage)
        return {"ok": True}
    except (LookupError, ValueError):
        raise HTTPException(409, "Event not applicable")


@ticket_router.post("/support-tickets/{ticket_id}/process")
def process_ticket(ticket_id: str, payload: TicketUpdate, store: SeedStore = Depends(get_store)) -> SupportTicket:
    try:
        return store.tickets.change(ticket_id, payload)
    except LookupError:
        raise HTTPException(404, "Ticket not found")
    except ValueError:
        raise HTTPException(409, "Ticket changed or transition invalid")


@ticket_router.get("/users/{user_id}/tickets")
def customer_tickets(user_id: str, ticket_id: str | None = None, store: SeedStore = Depends(get_store)) -> list[dict]:
    return [customer_view(ticket) for ticket in store.tickets.list_tickets(user_id, ticket_id)]


@ticket_router.post("/users/{user_id}/tickets/{ticket_id}/feedback")
def ticket_feedback(user_id: str, ticket_id: str, payload: TicketFeedback, store: SeedStore = Depends(get_store)) -> dict:
    try:
        return customer_view(store.tickets.change(ticket_id, payload, user_id))
    except LookupError:
        raise HTTPException(404, "Ticket not found")
    except ValueError:
        raise HTTPException(409, "Ticket changed or transition invalid")


router.include_router(ticket_router)


support_demo_router = APIRouter(
    prefix="/support-demo/users/{user_id}", dependencies=[Depends(require_internal_token)]
)


@support_demo_router.get("/context", response_model=SupportDemoContext, response_model_exclude_none=True)
def get_support_demo_context(
    user_id: str, store: SeedStore = Depends(get_store)
) -> SupportDemoContext:
    try:
        return store.get_support_demo_context(user_id)
    except BusinessRecordNotFoundError as error:
        raise not_found(error) from error


@support_demo_router.get("/evidence/{evidence}")
def get_support_demo_evidence(
    user_id: str, evidence: str, subject_id: str, store: SeedStore = Depends(get_store)
) -> dict[str, object]:
    try:
        return store.get_support_demo_evidence(user_id, subject_id, evidence)
    except BusinessRecordNotFoundError as error:
        raise not_found(error) from error


@support_demo_router.post(
    "/review", response_model=SupportDemoReview, status_code=status.HTTP_201_CREATED
)
def create_support_demo_review(
    user_id: str, payload: SupportDemoReviewCreate, store: SeedStore = Depends(get_store)
) -> SupportDemoReview:
    try:
        ticket = store.create_support_demo_review(user_id, payload.subject_id)
    except BusinessRecordNotFoundError as error:
        raise not_found(error) from error
    return SupportDemoReview(id=ticket.id, status=ticket.status)


router.include_router(support_demo_router)
