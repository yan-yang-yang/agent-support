from fastapi.testclient import TestClient

from app.main import create_app


def report(client, user, request_id):
    response = client.post("/v1/station-faults", json={
        "station_id": "station-tech-b", "user_id": user, "request_id": request_id,
    })
    assert response.status_code == 201
    return response.json()


def alternatives(client, purpose):
    return client.get("/v1/stations/nearby", params={"lat": 30.2741, "lng": 120.1551, "purpose": purpose}).json()


def test_distinct_reports_latch_unavailability_and_repair_restores_station(tmp_path):
    config = {"internal_token": "test-token", "maintenance_database": tmp_path / "faults.sqlite3"}
    headers = {"X-Internal-Token": "test-token"}
    with TestClient(create_app(**config), headers=headers) as client:
        first = report(client, "demo-user~browser-0001", "fault-request-1")
        duplicate = report(client, "demo-borrow-failure-user~browser-0001", "fault-request-2")
        assert first["status"] == "suspected" and duplicate["reporter_count"] == 1
        assert report(client, "demo-user~browser-0002", "fault-request-3")["status"] == "suspected"
        final = report(client, "demo-user~browser-0003", "fault-request-4")
        assert final["status"] == "unavailable" and final["reporter_count"] == 3
    with TestClient(create_app(**config), headers=headers) as client:
        fault = client.get("/v1/station-faults").json()[0]
        assert fault["id"] == first["id"] and fault["status"] == "unavailable"
        assert client.get("/v1/stations/station-tech-b").json()["maintenance_status"] == "unavailable"
        for purpose in ("borrow", "return"):
            assert "station-tech-b" not in {station["id"] for station in alternatives(client, purpose)}
        repair = client.post(f"/v1/station-faults/{fault['id']}/resolve")
        assert repair.json()["status"] == "resolved"
        assert "station-tech-b" in {station["id"] for station in alternatives(client, "borrow")}
        replay = report(client, "demo-user~browser-0003", "fault-request-4")
        assert replay["status"] == "resolved" and client.get("/v1/station-faults").json() == []


def test_report_routes_require_internal_token_and_only_known_stations(client):
    assert client.get("/v1/station-faults", headers={"X-Internal-Token": "wrong"}).status_code == 401
    response = client.post("/v1/station-faults", json={
        "station_id": "unknown-station", "user_id": "demo-user", "request_id": "fault-request-1",
    })
    assert response.status_code == 404


def test_expired_reports_and_evaluation_do_not_count_toward_disabling(client, monkeypatch):
    clock = [10_000.0]
    monkeypatch.setattr("app.station_faults.time", lambda: clock[0])
    report(client, "demo-user~browser-0001", "fault-request-1")
    clock[0] += 24 * 60 * 60 + 1
    report(client, "demo-user~browser-0002", "fault-request-2")
    response = client.post("/v1/station-faults", json={
        "station_id": "station-tech-b", "user_id": "demo-user~browser-0003", "request_id": "fault-eval-001", "dry_run": True,
    })
    assert response.status_code == 201
    actual = report(client, "demo-user~browser-0004", "fault-request-3")
    assert actual["status"] == "suspected" and actual["reporter_count"] == 2


def test_borrow_demo_does_not_recommend_an_unavailable_alternative(client):
    for index in range(3):
        report(client, f"demo-user~browser-000{index}", f"fault-request-{index}")
    response = client.get("/v1/support-demo/users/demo-borrow-failure-user/evidence/nearby_borrow", params={
        "subject_id": "DEMO-BORROW-001",
    })
    assert response.status_code == 200
    assert response.json()["station_name"] == "文三路园区南门"
