from fastapi.testclient import TestClient

from app.main import create_app


OWNER = "demo-return-fee-user~customer-001"
OTHER = "demo-return-fee-user~customer-002"
ORDER = "US202611160301"
URL = "/v1/support-tickets"
CONFIG = {"internal_token": "test-internal-token"}


def test_pickup_confirmation_requires_order_owner_and_is_independent_of_unlock(client):
    path = "/v1/users/demo-user/orders/US202611160201/pickup"
    assert client.get(path).json() == {"order_id": "US202611160201", "unlock": "succeeded", "pickup": "unknown"}
    assert client.get(path.replace("demo-user", "demo-billing-user")).status_code == 404


def create(client, owner=OWNER):
    response = client.post(URL, json={
        "user_id": owner, "category": "return_failure",
        "summary": "站点离线", "references": {"order_id": ORDER, "station_id": "station-offline"},
        "idempotency_key": "return-offline-001",
    })
    assert response.status_code == 201
    return response.json()["id"]


def test_internal_only_persistent_events_and_customer_privacy(tmp_path):
    config = dict(**CONFIG, maintenance_database=tmp_path / "operations.db")
    with TestClient(create_app(**config)) as client:
        assert client.get(URL).status_code == 401
        client.headers["X-Internal-Token"] = CONFIG["internal_token"]
        ticket = create(client)
        assert create(client, OTHER) != ticket
        url = f"{URL}/{ticket}/process"
        update = dict(status="needs_info", version=1, operator="op-01", note="INTERNAL_ONLY", reply="请补充时间")
        assert client.post(url, json=update).status_code == 200
        assert client.post(url, json=update).status_code == 409

    with TestClient(create_app(**config)) as client:
        client.headers["X-Internal-Token"] = CONFIG["internal_token"]
        assert create(client) == ticket
        mine = f"/v1/users/{OWNER}/tickets"
        other = f"/v1/users/{OTHER}/tickets"
        assert client.get(other, params={"ticket_id": ticket}).json() == []
        [view] = client.get(mine).json()
        assert view["reply"] == "请补充时间" and "INTERNAL_ONLY" not in str(view) and "op-01" not in str(view)
        feedback = dict(action="supplement", content="18点", version=2)
        assert client.post(f"{other}/{ticket}/feedback", json=feedback).status_code == 404
        send = f"{mine}/{ticket}/feedback"
        assert client.post(send, json=feedback).json()["status"] == "processing"
        assert client.post(send, json=feedback).status_code == 409
        result = dict(update, status="resolved", reply="已核对订单", version=3)
        assert client.post(url, json=result).status_code == 200
        assert client.post(send, json={"action": "reopen", "version": 4}).json()["status"] == "processing"
        assert client.post(url, json=dict(result, version=5)).status_code == 200
        answer = client.post(send, json={"action": "solved", "version": 6}).json()
        assert answer["customer_confirmed"] and answer["reply"] == result["reply"]
        assert client.post(send, json={"action": "reopen", "version": 7}).status_code == 409


def test_scenario_replay_separates_device_confirmation_settlement_and_customer_identity(client):
    ticket = create(client)
    base = f"{URL}/{ticket}/simulate"
    orders = f"/v1/users/{OWNER}/orders"
    receipt = f"{orders}/{ORDER}/return-confirmation"
    assert client.get(receipt).json()["confirmed_at"] is None
    assert client.post(base, params={"stage": "settle", "version": 1}).status_code == 409
    assert client.post(base, params={"stage": "receipt", "version": 1}).status_code == 200
    assert "18:00" in client.get(receipt).json()["confirmed_at"]
    assert client.get(orders).json()[0]["status"] == "active"
    assert client.post(base, params={"stage": "settle", "version": 2}).status_code == 200
    assert client.get(orders).json()[0]["status"] == "completed"
    assert client.get(f"/v1/users/{OWNER}/active-rental").status_code == 404
    assert client.get(f"/v1/users/{OTHER}/active-rental").status_code == 200
    assert client.get(receipt.replace(OWNER, OTHER)).json()["confirmed_at"] is None
    [row] = client.get(URL).json()
    event = row["reconciliation"]
    assert event["confirmed_at"] < event["received_at"] < event["closed_at"]
    assert "¥1.00" in row["events"][-1]["reply"] and "实扣 ¥3.00" in row["events"][-1]["reply"]
    assert row["status"] == "processing" and row["next_event"] is None
