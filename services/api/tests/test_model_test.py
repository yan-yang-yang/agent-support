import json
import sqlite3

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.model_gateway.protocol import ModelGatewayError


TOKEN = "model-test-admin-token-for-unit-tests"
HEADERS = {"Authorization": f"Bearer {TOKEN}"}
URL = "/api/v1/admin/model-test"


def read_events(text):
    return [
        (lines[0].removeprefix("event: "), json.loads(lines[1].removeprefix("data: ")))
        for frame in text.strip().split("\n\n")
        if (lines := frame.splitlines())
    ]


def test_model_test_stream_is_admin_only_and_does_not_write_customer_turns(tmp_path):
    database_path = tmp_path / "probe.db"
    settings = Settings(database_path=database_path, admin_token=TOKEN, stream_character_delay=0)
    with TestClient(create_app(settings)) as client:
        assert client.get(URL).status_code == 401
        assert client.post(URL, json={"prompt": "OK"}).status_code == 401
        assert client.get(URL, headers=HEADERS).json() == {"provider": "fake", "model": "fake-support-v1"}
        assert client.post(URL, headers=HEADERS, json={"prompt": " "}).status_code == 422
        response = client.post(URL, headers=HEADERS, json={"prompt": "模型测试"})
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        events = read_events(response.text)
        assert events[0][0] == "model.started"
        assert "".join(data["delta"] for name, data in events if name == "model.delta") == "模型测试"
        assert next(data for name, data in events if name == "model.usage")["totalTokens"] == 8
        assert events[-1][0] == "model.completed"
        assert events[-1][1]["elapsedMs"] >= 0

    with sqlite3.connect(database_path) as database:
        assert database.execute("SELECT COUNT(*) FROM conversations").fetchone() == (0,)
        assert database.execute("SELECT COUNT(*) FROM turn_traces").fetchone() == (0,)
        request_id, conversation_id, status = database.execute(
            "SELECT request_id, conversation_id, status FROM model_calls"
        ).fetchone()
        assert request_id.startswith("model-test-")
        assert conversation_id is None
        assert status == "completed"


class UnavailableGateway:
    provider_name = "test"
    model_name = "unavailable"

    async def stream_chat(self, request):
        raise ModelGatewayError("sensitive upstream details", safe_code="PROVIDER_TIMEOUT", retryable=True)
        yield


def test_model_test_reports_gateway_errors_without_fallback(tmp_path):
    app = create_app(
        Settings(database_path=tmp_path / "failed.db", admin_token=TOKEN),
        model_gateway=UnavailableGateway(),
    )
    with TestClient(app) as client:
        response = client.post(URL, headers=HEADERS, json={"prompt": "OK"})
    assert response.status_code == 200
    events = read_events(response.text)
    assert [name for name, _ in events] == ["model.started", "model.failed"]
    assert events[-1][1]["code"] == "PROVIDER_TIMEOUT"
    assert "sensitive upstream details" not in response.text


def test_model_test_provider_can_be_independent_of_customer_provider(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_DATABASE_PATH", str(tmp_path / "override.db"))
    monkeypatch.setenv("APP_ADMIN_TOKEN", TOKEN)
    monkeypatch.setenv("MODEL_TEST_PROVIDER", "fake")
    app = create_app(Settings.from_environment(), model_gateway=UnavailableGateway())
    with TestClient(app) as client:
        assert client.get("/health").json()["model"] == "unavailable"
        assert client.get(URL, headers=HEADERS).json()["model"] == "fake-support-v1"
