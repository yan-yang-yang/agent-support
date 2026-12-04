from __future__ import annotations

import pytest
from fastapi.testclient import TestClient


def test_routes_require_internal_token(client: TestClient) -> None:
    response = client.get("/v1/stations/station-tech-a", headers={"X-Internal-Token": "wrong"})
    assert response.status_code == 401


def test_return_user_has_active_rental_with_full_online_station(client: TestClient) -> None:
    rental_response = client.get("/v1/users/demo-return-user/active-rental")
    assert rental_response.status_code == 200
    rental = rental_response.json()

    station_response = client.get(f"/v1/stations/{rental['station_id']}")
    assert station_response.status_code == 200
    station = station_response.json()

    assert rental["status"] == "active"
    assert station["online"] is True
    assert station["available_docks"] == 0


def test_billing_user_has_explainable_line_items(client: TestClient) -> None:
    orders = client.get("/v1/users/demo-billing-user/orders").json()
    assert len(orders) == 1

    billing = client.get(f"/v1/orders/{orders[0]['id']}/billing").json()
    assert billing["total_amount"] == sum(item["amount"] for item in billing["items"])
    assert {item["code"] for item in billing["items"]} == {"base_fee", "overtime_fee"}


def test_return_confirmation_distinguishes_missing_event_and_checks_order_ownership(client: TestClient) -> None:
    base = "/v1/users"
    missing = client.get(f"{base}/demo-return-fee-user/orders/US202611160301/return-confirmation")
    confirmed = client.get(f"{base}/demo-return-user/orders/US202611160101/return-confirmation")
    other = client.get(f"{base}/demo-user/orders/US202611160101/return-confirmation")
    assert missing.json() == {"confirmed_at": None, "station_id": None}
    assert confirmed.json() == {"confirmed_at": "2026-11-16T08:50:00+08:00", "station_id": "station-tech-b"}
    assert other.status_code == 404


def test_demo_browser_alias_uses_seeded_business_profile(client: TestClient) -> None:
    user_id = "demo-user~browser-client-001"
    rental = client.get(f"/v1/users/{user_id}/active-rental").json()
    orders = client.get(f"/v1/users/{user_id}/orders").json()

    assert rental["user_id"] == user_id
    assert orders[0]["user_id"] == user_id
    assert rental["order_id"] == orders[0]["id"]


def test_nearby_search_filters_and_sorts_return_capacity(client: TestClient) -> None:
    stations = client.get(
        "/v1/stations/nearby",
        params={"lat": 30.2741, "lng": 120.1551, "purpose": "return"},
    ).json()

    assert [station["id"] for station in stations] == ["station-tech-b", "station-south-gate"]
    assert all(station["online"] for station in stations)
    assert all(station["available_docks"] > 0 for station in stations)
    assert [station["distance_m"] for station in stations] == sorted(
        station["distance_m"] for station in stations
    )


@pytest.mark.parametrize(("query", "ids"), [
    ("我这边有一个桶扫码失败了", set()),
    ("科技园", {"station-tech-a", "station-tech-b", "station-offline"}),
    ("我在科技园站 Ａ 出口", {"station-tech-a"}),
    ("桶身编号是 UMB-B001", {"station-tech-b"}),
])
def test_station_search_returns_only_matching_candidates(client: TestClient, query: str, ids: set[str]) -> None:
    response = client.get("/v1/stations/search", params={"query": query})
    assert response.status_code == 200
    assert {station["id"] for station in response.json()} == ids


def test_ticket_creation_is_idempotent_and_queryable(client: TestClient) -> None:
    payload = {
        "user_id": "demo-return-user",
        "category": "return_failure",
        "references": {"rental_id": "rental-return-active"},
        "summary": "网点已满，用户仍无法还伞",
        "idempotency_key": "conversation-001:return-failure",
    }

    first = client.post("/v1/support-tickets", json=payload)
    second = client.post("/v1/support-tickets", json=payload)

    assert first.status_code == 201
    assert second.status_code == 201
    assert first.json() == second.json()
    assert first.json()["status"] == "open"
    assert client.get(f"/v1/support-tickets/{first.json()['id']}").json() == first.json()


def test_unknown_records_return_404(client: TestClient) -> None:
    assert client.get("/v1/users/unknown/active-rental").status_code == 404
    assert client.get("/v1/orders/unknown/billing").status_code == 404
    assert client.get("/v1/stations/unknown").status_code == 404
