from __future__ import annotations

import json
import math
import re
from copy import deepcopy
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from unicodedata import normalize
from uuid import NAMESPACE_URL, UUID, uuid5

from .models import (
    Billing,
    Order,
    Rental,
    ReturnConfirmation,
    Station,
    StationFault,
    StationFaultCreate,
    SupportDemoContext,
    SupportDemoProfile,
    SupportTicket,
    SupportTicketCreate,
)
from .station_faults import StationFaultStore
from .tickets import TicketStore


SUPPORT_DEMO_REVIEW_NAMESPACE = uuid5(NAMESPACE_URL, "umbrella-support-demo-review")


class BusinessRecordNotFoundError(LookupError):
    pass


class SeedStore:
    def __init__(self, seed_path: Path, maintenance_database: Path | None = None) -> None:
        seed = json.loads(seed_path.read_text(encoding="utf-8"))
        self._users: dict[str, dict[str, object]] = seed["users"]
        self._rentals: dict[str, dict[str, object]] = {
            item["id"]: item for item in seed["rentals"]
        }
        self._orders: dict[str, dict[str, object]] = {
            item["id"]: item for item in seed["orders"]
        }
        self._billing: dict[str, dict[str, object]] = {
            item["order_id"]: item for item in seed["billing"]
        }
        self._return_confirmations = seed.get("return_confirmations", {})
        self._return_replay = seed.get("return_replay", {})
        self._pickup_results = seed.get("pickup_results", {})
        self._stations: dict[str, dict[str, object]] = {
            item["id"]: item for item in seed["stations"]
        }
        self._faults = StationFaultStore(maintenance_database)
        self.tickets = TicketStore(maintenance_database)

    @classmethod
    def from_default_seed(cls, maintenance_database: Path | None = None) -> "SeedStore":
        return cls(Path(__file__).with_name("seed.json"), maintenance_database)

    def close(self) -> None:
        self._faults.close()
        self.tickets.close()

    def get_active_rental(self, user_id: str) -> Rental:
        template_user_id = self._resolve_user_id(user_id)
        user = self._users[template_user_id]
        rental_id = user.get("active_rental_id")
        if not rental_id or rental_id not in self._rentals:
            raise BusinessRecordNotFoundError(f"No active rental for {user_id}")
        rental = Rental.model_validate(deepcopy(self._rentals[str(rental_id)]))
        if self.tickets.reconciliation(user_id, rental.order_id).get("closed_at"):
            raise BusinessRecordNotFoundError("Rental completed")
        return rental.model_copy(update={"user_id": user_id})

    def list_orders(self, user_id: str, limit: int) -> list[Order]:
        template_user_id = self._resolve_user_id(user_id)
        orders = [
            Order.model_validate(deepcopy(order)).model_copy(update={"user_id": user_id})
            for order in self._orders.values()
            if order["user_id"] == template_user_id
        ]
        orders.sort(key=lambda order: order.started_at, reverse=True)
        for order in orders[:limit]:
            if order.id in self._return_replay:
                event = self.tickets.reconciliation(user_id, order.id)
                if event.get("closed_at"):
                    order.status = "completed"
                    order.ended_at = datetime.fromisoformat(event["closed_at"])
                    order.duration_minutes = int((order.ended_at - order.started_at).total_seconds() / 60)
        return orders[:limit]

    def get_billing(self, order_id: str) -> Billing:
        billing = self._billing.get(order_id)
        if billing is None:
            raise BusinessRecordNotFoundError(f"Billing not found: {order_id}")
        return Billing.model_validate(deepcopy(billing))

    def get_pickup_result(self, user_id: str, order_id: str) -> dict:
        order = self._orders.get(order_id)
        if not order or order["user_id"] != self._resolve_user_id(user_id):
            raise BusinessRecordNotFoundError("Order not found for this user")
        return {"order_id": order_id, **self._pickup_results.get(order_id, {"unlock": "unknown", "pickup": "unknown"})}

    def get_return_confirmation(self, user_id: str, order_id: str) -> ReturnConfirmation:
        owner = self._resolve_user_id(user_id)
        order = self._orders.get(order_id)
        if order is None or order["user_id"] != owner:
            raise BusinessRecordNotFoundError("Order not found for this user")
        replay = self.tickets.reconciliation(user_id, order_id)
        return ReturnConfirmation.model_validate(replay or self._return_confirmations.get(order_id, {}))

    def next_event(self, ticket: SupportTicket) -> str | None:
        order_id = ticket.references.get("order_id", "")
        fixture = self._return_replay.get(order_id)
        if (not fixture or ticket.category != "return_failure" or ticket.status == "resolved"
                or ticket.references.get("station_id") != fixture["station_id"]
                or self._orders[order_id]["user_id"] != self._resolve_user_id(ticket.user_id)
                or ticket.reconciliation.get("closed_at")):
            return None
        return "settle" if ticket.reconciliation else "receipt"

    def simulate_ticket_event(self, ticket_id: str, version: int, stage: str) -> None:
        ticket = self.get_ticket(ticket_id)
        if self.next_event(ticket) != stage:
            raise ValueError
        fixture = self._return_replay[ticket.references["order_id"]]
        self.tickets.simulate(ticket_id, version, stage, fixture)

    def get_station(self, station_id: str) -> Station:
        station = self._stations.get(station_id)
        if station is None:
            raise BusinessRecordNotFoundError(f"Station not found: {station_id}")
        return self._station(station, self._faults.open_statuses())

    @staticmethod
    def _station(raw: dict[str, object], statuses: dict[str, str]) -> Station:
        return Station.model_validate({**raw, "maintenance_status": statuses.get(str(raw["id"]), "available")})

    def search_stations(self, query: str) -> list[Station]:
        def compact(value: str) -> str:
            return "".join(normalize("NFKC", value).casefold().split()).replace("出口", "口")

        text = compact(query)
        statuses = self._faults.open_statuses()
        matched: dict[int, list[Station]] = {}
        for raw in self._stations.values():
            terms = (raw["id"], raw["name"], raw["address"], *raw.get("aliases", []))
            aliases = [compact(str(term)) for term in terms]
            score = max((len(alias) for alias in aliases if alias and alias in text), default=0)
            if score:
                matched.setdefault(score, []).append(self._station(raw, statuses))
        return matched[max(matched)] if matched else []

    def find_nearby_stations(
        self,
        *,
        lat: float,
        lng: float,
        purpose: str,
        radius_m: int,
    ) -> list[Station]:
        matches: list[Station] = []
        statuses = self._faults.open_statuses()
        for raw_station in self._stations.values():
            station = self._station(raw_station, statuses)
            distance = round(self._distance_m(lat, lng, station.lat, station.lng))
            has_capacity = (
                station.available_docks > 0
                if purpose == "return"
                else station.available_umbrellas > 0
            )
            if station.online and station.maintenance_status != "unavailable" and has_capacity and distance <= radius_m:
                matches.append(station.model_copy(update={"distance_m": distance}))
        return sorted(matches, key=lambda station: station.distance_m or 0)

    def report_station_fault(self, payload: StationFaultCreate) -> StationFault:
        self._require_user(payload.user_id)
        station = self.get_station(payload.station_id)
        if payload.dry_run:
            now = datetime.now(UTC)
            return StationFault(
                id="dry-run", station_id=station.id, station_name=station.name, status="suspected",
                reporter_count=1, first_reported_at=now, last_reported_at=now,
            )
        _, separator, browser = payload.user_id.partition("~")
        identity = f"browser:{browser}" if separator else f"user:{payload.user_id}"
        fault = self._faults.report(payload.station_id, sha256(identity.encode()).hexdigest(), payload.request_id)
        return self._fault(fault)

    def list_station_faults(self) -> list[StationFault]:
        return [self._fault(fault) for fault in self._faults.open_faults()]

    def resolve_station_fault(self, fault_id: str) -> StationFault:
        try:
            return self._fault(self._faults.resolve(fault_id))
        except LookupError as error:
            raise BusinessRecordNotFoundError(str(error)) from error

    def _fault(self, fault: dict) -> StationFault:
        return StationFault.model_validate({**fault, "station_name": self._stations[fault["station_id"]]["name"]})

    def create_ticket(
        self, payload: SupportTicketCreate, *, idempotency_namespace: UUID = NAMESPACE_URL
    ) -> SupportTicket:
        self._require_user(payload.user_id)
        return self.tickets.create(payload, idempotency_namespace)

    def get_ticket(self, ticket_id: str) -> SupportTicket:
        ticket = self.tickets.get(ticket_id)
        if ticket is None:
            raise BusinessRecordNotFoundError(f"Ticket not found: {ticket_id}")
        return ticket

    def get_support_demo_context(self, user_id: str) -> SupportDemoContext:
        return self._get_support_demo_profile(user_id).context

    def get_support_demo_evidence(
        self, user_id: str, subject_id: str, evidence: str
    ) -> dict[str, object]:
        profile = self._get_support_demo_profile(user_id, subject_id)
        record = profile.evidence.get(evidence)
        if record is None:
            raise BusinessRecordNotFoundError("Support demo evidence not found")
        if evidence == "nearby_borrow" and profile.context.station_id and record.get("station_id"):
            suggested = self.get_station(str(record["station_id"]))
            if not suggested.online or suggested.maintenance_status == "unavailable" or suggested.available_umbrellas == 0:
                origin = self.get_station(profile.context.station_id)
                nearby = self.find_nearby_stations(lat=origin.lat, lng=origin.lng, purpose="borrow", radius_m=3000)
                alternative = next((station for station in nearby if station.id != origin.id), None)
                if alternative is None:
                    raise BusinessRecordNotFoundError("No usable replacement station")
                return {"station_name": alternative.name, "available_umbrellas": alternative.available_umbrellas, "distance_m": alternative.distance_m}
            return {key: value for key, value in record.items() if key != "station_id"}
        return deepcopy(record)

    def create_support_demo_review(self, user_id: str, subject_id: str) -> SupportTicket:
        context = self._get_support_demo_profile(user_id, subject_id).context
        if context.scenario != "return_overcharge":
            raise BusinessRecordNotFoundError("Support demo review not found")

        scope = json.dumps([user_id, subject_id, context.scenario])
        payload = SupportTicketCreate(
            user_id=user_id,
            category="billing_dispute",
            references={"order_id": subject_id},
            summary="复核还伞确认后产生的费用",
            idempotency_key=sha256(scope.encode()).hexdigest(),
        )
        return self.create_ticket(payload, idempotency_namespace=SUPPORT_DEMO_REVIEW_NAMESPACE)

    def _get_support_demo_profile(
        self, user_id: str, subject_id: str | None = None
    ) -> SupportDemoProfile:
        raw_profile = self._require_user(user_id).get("support_demo")
        if raw_profile is None:
            raise BusinessRecordNotFoundError("Support demo profile not found")
        profile = SupportDemoProfile.model_validate(raw_profile)
        if subject_id is not None and subject_id != profile.context.subject_id:
            raise BusinessRecordNotFoundError("Support demo subject not found")
        return profile

    def _require_user(self, user_id: str) -> dict[str, object]:
        return self._users[self._resolve_user_id(user_id)]

    def _resolve_user_id(self, user_id: str) -> str:
        if user_id in self._users:
            return user_id
        template_user_id, separator, client_id = user_id.partition("~")
        if (
            separator
            and template_user_id in self._users
            and re.fullmatch(r"[A-Za-z0-9_-]{8,80}", client_id)
        ):
            return template_user_id
        raise BusinessRecordNotFoundError(f"User not found: {user_id}")

    @staticmethod
    def _distance_m(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
        radius = 6_371_000
        phi1 = math.radians(lat1)
        phi2 = math.radians(lat2)
        delta_phi = math.radians(lat2 - lat1)
        delta_lambda = math.radians(lng2 - lng1)
        value = (
            math.sin(delta_phi / 2) ** 2
            + math.cos(phi1) * math.cos(phi2) * math.sin(delta_lambda / 2) ** 2
        )
        return radius * 2 * math.atan2(math.sqrt(value), math.sqrt(1 - value))
