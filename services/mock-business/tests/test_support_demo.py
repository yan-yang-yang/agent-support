from __future__ import annotations

import pytest
from fastapi.testclient import TestClient


DEMO_USERS = "/v1/support-demo/users"
RETURN_USER = "demo-return-fee-user"
PAYMENT_USER = "demo-duplicate-payment-user"
BORROW_USER = "demo-borrow-failure-user"
RETURN_ORDER = "DEMO-RETURN-001"
PAYMENT_ORDER = "DEMO-PAY-001"
BORROW_ATTEMPT = "DEMO-BORROW-001"


@pytest.mark.parametrize(
    ("user_id", "scenario", "subject_id"),
    [
        (RETURN_USER, "return_overcharge", RETURN_ORDER),
        (PAYMENT_USER, "duplicate_payment", PAYMENT_ORDER),
        (BORROW_USER, "borrow_unavailable", BORROW_ATTEMPT),
    ],
)
@pytest.mark.parametrize("client_suffix", ["", "~browser-client-001"])
def test_context_returns_the_scoped_profile(
    client: TestClient,
    user_id: str,
    scenario: str,
    subject_id: str,
    client_suffix: str,
) -> None:
    response = client.get(f"{DEMO_USERS}/{user_id}{client_suffix}/context")

    assert response.status_code == 200
    assert response.json() == {
        "scenario": scenario,
        "subject_id": subject_id,
        "station_name": "科技园 A 口",
        **({"station_id": "station-tech-a"} if scenario == "borrow_unavailable" else {}),
    }


@pytest.mark.parametrize(
    "user_id", ["demo-user", "unknown", f"{RETURN_USER}~short", f"{RETURN_USER}~client~extra"]
)
def test_context_rejects_non_demo_or_invalid_users(client: TestClient, user_id: str) -> None:
    assert client.get(f"{DEMO_USERS}/{user_id}/context").status_code == 404


@pytest.mark.parametrize(
    ("user_id", "subject_id", "evidence", "expected"),
    [
        (
            RETURN_USER,
            RETURN_ORDER,
            "return_receipt",
            {
                "returned_at": "2026-11-16T18:00:00+08:00",
                "umbrella_id": "UMB-DEMO-1",
                "confirmed": True,
            },
        ),
        (
            RETURN_USER,
            RETURN_ORDER,
            "order_timeline",
            {
                "opened_at": "2026-11-16T17:40:00+08:00",
                "closed_at": "2026-11-16T18:20:00+08:00",
                "umbrella_id": "UMB-DEMO-1",
            },
        ),
        (
            RETURN_USER,
            RETURN_ORDER,
            "billing_window",
            {
                "total_cents": 400,
                "segments": [
                    {
                        "from_at": "2026-11-16T17:40:00+08:00",
                        "to_at": "2026-11-16T18:00:00+08:00",
                        "amount_cents": 200,
                    },
                    {
                        "from_at": "2026-11-16T18:00:00+08:00",
                        "to_at": "2026-11-16T18:20:00+08:00",
                        "amount_cents": 200,
                    },
                ],
            },
        ),
        (
            RETURN_USER,
            RETURN_ORDER,
            "payment_ledger",
            {"entries": [{"status": "captured", "amount_cents": 400}]},
        ),
        (PAYMENT_USER, PAYMENT_ORDER, "billing_window", {"total_cents": 300, "segments": []}),
        (
            PAYMENT_USER,
            PAYMENT_ORDER,
            "payment_ledger",
            {
                "entries": [
                    {"status": "captured", "amount_cents": 300},
                    {"status": "authorization_reversed", "amount_cents": 300},
                ],
            },
        ),
        (
            BORROW_USER,
            BORROW_ATTEMPT,
            "device_health",
            {"station_name": "科技园 A 口", "online": True, "available_umbrellas": 4},
        ),
        (BORROW_USER, BORROW_ATTEMPT, "unlock_result", {"status": "missing"}),
        (
            BORROW_USER,
            BORROW_ATTEMPT,
            "nearby_borrow",
            {"station_name": "科技园 B 口", "available_umbrellas": 3, "distance_m": 180},
        ),
    ],
)
def test_evidence_matches_the_scoped_subject(
    client: TestClient,
    user_id: str,
    subject_id: str,
    evidence: str,
    expected: dict[str, object],
) -> None:
    response = client.get(
        f"{DEMO_USERS}/{user_id}~browser-client-001/evidence/{evidence}",
        params={"subject_id": subject_id},
    )

    assert response.status_code == 200
    assert response.json() == expected


@pytest.mark.parametrize(
    ("user_id", "subject_id", "evidence"),
    [
        (RETURN_USER, PAYMENT_ORDER, "payment_ledger"),
        (PAYMENT_USER, PAYMENT_ORDER, "return_receipt"),
        ("demo-user", RETURN_ORDER, "return_receipt"),
        (f"{RETURN_USER}~short", RETURN_ORDER, "return_receipt"),
    ],
)
def test_evidence_rejects_out_of_scope_requests(
    client: TestClient, user_id: str, subject_id: str, evidence: str
) -> None:
    response = client.get(
        f"{DEMO_USERS}/{user_id}/evidence/{evidence}",
        params={"subject_id": subject_id},
    )

    assert response.status_code == 404


def test_review_reuses_the_ticket_for_the_same_scoped_user(client: TestClient) -> None:
    user_id = f"{RETURN_USER}~browser-client-001"
    path = f"{DEMO_USERS}/{user_id}/review"
    payload = {"subject_id": RETURN_ORDER}

    first = client.post(path, json=payload)
    again = client.post(path, json=payload)

    assert first.status_code == 201
    assert again.status_code == 201
    result = first.json()
    assert result == again.json() == {"id": result["id"], "status": "open"}

    ticket = client.get(f"/v1/support-tickets/{result['id']}")
    assert ticket.status_code == 200
    assert ticket.json()["user_id"] == user_id
    assert ticket.json()["category"] == "billing_dispute"
    assert ticket.json()["references"]["order_id"] == RETURN_ORDER


def test_review_allocates_independent_tickets_to_each_client(client: TestClient) -> None:
    users = [RETURN_USER, f"{RETURN_USER}~browser-client-001", f"{RETURN_USER}~browser-client-002"]
    responses = [
        client.post(f"{DEMO_USERS}/{user_id}/review", json={"subject_id": RETURN_ORDER})
        for user_id in users
    ]

    assert all(response.status_code == 201 for response in responses)
    assert len({response.json()["id"] for response in responses}) == len(users)


@pytest.mark.parametrize(
    ("user_id", "subject_id"),
    [
        (RETURN_USER, PAYMENT_ORDER),
        (PAYMENT_USER, PAYMENT_ORDER),
        (BORROW_USER, BORROW_ATTEMPT),
        ("demo-user", RETURN_ORDER),
        (f"{RETURN_USER}~short", RETURN_ORDER),
    ],
)
def test_review_rejects_ineligible_subjects(client: TestClient, user_id: str, subject_id: str) -> None:
    response = client.post(f"{DEMO_USERS}/{user_id}/review", json={"subject_id": subject_id})

    assert response.status_code == 404


def test_support_demo_routes_require_internal_token(client: TestClient) -> None:
    user_path = f"{DEMO_USERS}/{RETURN_USER}"
    headers = {"X-Internal-Token": "wrong"}

    assert client.get(f"{user_path}/context", headers=headers).status_code == 401
    assert client.get(
        f"{user_path}/evidence/return_receipt", params={"subject_id": RETURN_ORDER}, headers=headers
    ).status_code == 401
    assert client.post(
        f"{user_path}/review", json={"subject_id": RETURN_ORDER}, headers=headers
    ).status_code == 401
