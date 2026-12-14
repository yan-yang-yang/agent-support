from __future__ import annotations

from typing import Any, Protocol
from urllib.parse import quote

import httpx


BusinessRecord = dict[str, Any]


class BusinessGateway(Protocol):
    async def get_support_demo_context(self, user_id: str) -> BusinessRecord: ...

    async def get_support_demo_evidence(self, user_id: str, subject_id: str, evidence: str) -> BusinessRecord: ...

    async def create_support_demo_review(self, user_id: str, subject_id: str) -> BusinessRecord: ...

    async def get_active_rental(self, user_id: str) -> BusinessRecord | None: ...

    async def get_return_confirmation(self, user_id: str, order_id: str) -> BusinessRecord: ...

    async def get_pickup_result(self, user_id: str, order_id: str) -> BusinessRecord: ...

    async def list_recent_orders(self, user_id: str, limit: int = 10) -> list[BusinessRecord]: ...

    async def get_order_billing(self, order_id: str) -> BusinessRecord: ...

    async def get_station_status(self, station_id: str) -> BusinessRecord: ...

    async def search_stations(self, query: str) -> list[BusinessRecord]: ...

    async def report_station_fault(self, station_id: str, user_id: str, request_id: str) -> BusinessRecord: ...

    async def list_station_faults(self) -> list[BusinessRecord]: ...

    async def resolve_station_fault(self, fault_id: str) -> BusinessRecord: ...

    async def find_nearby_stations(
        self,
        *,
        lat: float,
        lng: float,
        purpose: str,
        radius_m: int = 3000,
    ) -> list[BusinessRecord]: ...

    async def create_support_ticket(self, payload: BusinessRecord) -> BusinessRecord: ...

    async def my_tickets(self, user_id: str, ticket_id: str | None) -> list[BusinessRecord]: ...

    async def ticket_feedback(self, user_id: str, ticket_id: str, payload: BusinessRecord) -> BusinessRecord: ...

    async def admin_tickets(self) -> list[BusinessRecord]: ...

    async def process_ticket(self, ticket_id: str, payload: BusinessRecord) -> BusinessRecord: ...

    async def simulate_ticket(self, ticket_id: str, stage: str, version: int) -> BusinessRecord: ...


class BusinessGatewayError(RuntimeError):
    def __init__(
        self,
        message: str,
        *,
        safe_code: str = "BUSINESS_API_ERROR",
        retryable: bool = False,
    ) -> None:
        super().__init__(message)
        self.safe_code = safe_code
        self.retryable = retryable


class HttpUmbrellaBusinessGateway:
    def __init__(
        self,
        *,
        base_url: str,
        internal_token: str,
        timeout_seconds: float,
        transport: httpx.AsyncBaseTransport | None = None,
        dry_run_faults: bool = False,
    ) -> None:
        self._dry_run_faults = dry_run_faults
        self._client = httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            headers={"X-Internal-Token": internal_token},
            timeout=timeout_seconds,
            transport=transport,
        )

    async def close(self) -> None:
        await self._client.aclose()

    async def get_support_demo_context(self, user_id: str) -> BusinessRecord:
        path = f"/v1/support-demo/users/{quote(user_id, safe='')}/context"
        return self._json(await self._request("GET", path))

    async def get_support_demo_evidence(self, user_id: str, subject_id: str, evidence: str) -> BusinessRecord:
        path = f"/v1/support-demo/users/{quote(user_id, safe='')}/evidence/{quote(evidence, safe='')}"
        return self._json(await self._request("GET", path, params={"subject_id": subject_id}))

    async def create_support_demo_review(self, user_id: str, subject_id: str) -> BusinessRecord:
        path = f"/v1/support-demo/users/{quote(user_id, safe='')}/review"
        return self._json(await self._request("POST", path, json={"subject_id": subject_id}))

    async def get_active_rental(self, user_id: str) -> BusinessRecord | None:
        response = await self._request("GET", f"/v1/users/{user_id}/active-rental")
        if response.status_code == 404:
            return None
        return self._json(response)

    async def get_pickup_result(self, user_id: str, order_id: str) -> BusinessRecord:
        path = f"/v1/users/{quote(user_id, safe='')}/orders/{quote(order_id, safe='')}/pickup"
        return self._json(await self._request("GET", path))

    async def get_return_confirmation(self, user_id: str, order_id: str) -> BusinessRecord:
        path = f"/v1/users/{quote(user_id, safe='')}/orders/{quote(order_id, safe='')}/return-confirmation"
        return self._json(await self._request("GET", path))

    async def list_recent_orders(self, user_id: str, limit: int = 10) -> list[BusinessRecord]:
        response = await self._request(
            "GET",
            f"/v1/users/{user_id}/orders",
            params={"limit": limit},
        )
        if response.status_code == 404:
            return []
        payload = self._json(response)
        if not isinstance(payload, list):
            raise BusinessGatewayError("Business API returned an invalid orders payload")
        return payload

    async def get_order_billing(self, order_id: str) -> BusinessRecord:
        return self._json(await self._request("GET", f"/v1/orders/{order_id}/billing"))

    async def get_station_status(self, station_id: str) -> BusinessRecord:
        return self._json(await self._request("GET", f"/v1/stations/{station_id}"))

    async def search_stations(self, query: str) -> list[BusinessRecord]:
        payload = self._json(await self._request("GET", "/v1/stations/search", params={"query": query}))
        if not isinstance(payload, list):
            raise BusinessGatewayError("Business API returned an invalid station search payload")
        return payload

    async def report_station_fault(self, station_id: str, user_id: str, request_id: str) -> BusinessRecord:
        payload = {"station_id": station_id, "user_id": user_id, "request_id": request_id, "dry_run": self._dry_run_faults}
        return self._json(await self._request("POST", "/v1/station-faults", json=payload))

    async def list_station_faults(self) -> list[BusinessRecord]:
        payload = self._json(await self._request("GET", "/v1/station-faults"))
        if not isinstance(payload, list):
            raise BusinessGatewayError("Business API returned an invalid station faults payload")
        return payload

    async def resolve_station_fault(self, fault_id: str) -> BusinessRecord:
        path = f"/v1/station-faults/{quote(fault_id, safe='')}/resolve"
        return self._json(await self._request("POST", path))

    async def find_nearby_stations(
        self,
        *,
        lat: float,
        lng: float,
        purpose: str,
        radius_m: int = 3000,
    ) -> list[BusinessRecord]:
        response = await self._request(
            "GET",
            "/v1/stations/nearby",
            params={
                "lat": lat,
                "lng": lng,
                "purpose": purpose,
                "radius": radius_m,
            },
        )
        payload = self._json(response)
        if not isinstance(payload, list):
            raise BusinessGatewayError("Business API returned an invalid stations payload")
        return payload

    async def create_support_ticket(self, payload: BusinessRecord) -> BusinessRecord:
        return self._json(await self._request("POST", "/v1/support-tickets", json=payload))

    async def my_tickets(self, user_id: str, ticket_id: str | None) -> list[BusinessRecord]:
        path = f"/v1/users/{quote(user_id, safe='')}/tickets"
        return self._json(await self._request("GET", path, params={"ticket_id": ticket_id} if ticket_id else {}))

    async def ticket_feedback(self, user_id: str, ticket_id: str, payload: BusinessRecord) -> BusinessRecord:
        path = f"/v1/users/{quote(user_id, safe='')}/tickets/{quote(ticket_id, safe='')}/feedback"
        return self._json(await self._request("POST", path, json=payload))

    async def admin_tickets(self) -> list[BusinessRecord]:
        return self._json(await self._request("GET", "/v1/support-tickets"))

    async def process_ticket(self, ticket_id: str, payload: BusinessRecord) -> BusinessRecord:
        path = f"/v1/support-tickets/{quote(ticket_id, safe='')}/process"
        return self._json(await self._request("POST", path, json=payload))

    async def simulate_ticket(self, ticket_id: str, stage: str, version: int) -> BusinessRecord:
        path = f"/v1/support-tickets/{quote(ticket_id, safe='')}/simulate"
        return self._json(await self._request("POST", path, params={"stage": stage, "version": version}))

    async def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        try:
            return await self._client.request(method, path, **kwargs)
        except httpx.TimeoutException as error:
            raise BusinessGatewayError(
                "Business API timeout",
                safe_code="BUSINESS_API_TIMEOUT",
                retryable=True,
            ) from error
        except httpx.RequestError as error:
            raise BusinessGatewayError(
                "Business API unavailable",
                safe_code="BUSINESS_API_UNAVAILABLE",
                retryable=True,
            ) from error

    @staticmethod
    def _json(response: httpx.Response) -> Any:
        try:
            response.raise_for_status()
        except httpx.HTTPStatusError as error:
            retryable = response.status_code >= 500 or response.status_code in {408, 429}
            raise BusinessGatewayError(
                f"Business API request failed with status {response.status_code}",
                safe_code=("BUSINESS_API_UNAVAILABLE" if retryable else "BUSINESS_API_REJECTED"),
                retryable=retryable,
            ) from error
        try:
            return response.json()
        except ValueError as error:
            raise BusinessGatewayError(
                "Business API returned invalid JSON",
                safe_code="BUSINESS_API_INVALID_RESPONSE",
            ) from error
