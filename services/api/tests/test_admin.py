import asyncio
import sqlite3
from datetime import UTC, datetime, time, timedelta

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.evals.history import EvalHistory
from app.evals.types import EvalCaseResult, EvalReport
from app.main import create_app


TOKEN = "example-admin-token-for-local-tests"
ADMIN = {"Authorization": f"Bearer {TOKEN}"}
PREFIX = "/api/v1/admin"


@pytest.fixture
def admin_client(tmp_path, monkeypatch):
    path = tmp_path / "admin.db"
    monkeypatch.setenv("APP_DATABASE_PATH", str(path))
    monkeypatch.setenv("APP_ADMIN_TOKEN", TOKEN)
    with TestClient(create_app(Settings.from_environment())) as client:
        now = datetime.now(UTC)
        with sqlite3.connect(path) as database:
            database.executemany(
                """INSERT INTO turn_traces
                (id, request_id, conversation_id, user_id, scenario, status,
                 safe_fallback, total_tokens, duration_ms, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                [
                    ("trace-one", "request-one", "conversation-one", "alice",
                     "return_failure", "completed", 0, 110, 100, now.isoformat()),
                    ("trace-two", "request-two", "conversation-two", "bob",
                     "billing_dispute", "failed", 1, 20, 400, now.isoformat()),
                    ("trace-unclassified", "request-unclassified", "conversation-two", "bob",
                     None, "started", 0, 0, None, now.isoformat()),
                    ("trace-old", "request-old", "conversation-old", "bob",
                     "billing_dispute", "completed", 0, 10, 5000,
                     (now - timedelta(days=15)).isoformat()),
                ],
            )
        yield client


def test_admin_requires_separate_token(admin_client):
    assert admin_client.get(f"{PREFIX}/overview", headers={"X-Demo-User": "alice"}).status_code == 401
    assert admin_client.get(f"{PREFIX}/traces/trace-two", headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert admin_client.get(f"{PREFIX}/overview", headers=ADMIN).status_code == 200


def test_admin_routes_disabled_without_token(tmp_path):
    with TestClient(create_app(Settings(database_path=tmp_path / "disabled.db"))) as client:
        assert client.get(f"{PREFIX}/overview", headers=ADMIN).status_code == 404


def test_overview_excludes_old_traces_and_uses_nearest_rank_p95(admin_client):
    report = admin_client.get(f"{PREFIX}/overview?days=7", headers=ADMIN).json()
    assert (report["total_turns"], report["failed_turns"], report["safe_fallback_turns"]) == (3, 1, 1)
    assert report["failure_rate"] == 0.5
    assert report["safe_fallback_rate"] == 0.5
    assert report["p95_duration_ms"] == 400
    assert report["total_tokens"] == 130
    assert len(report["daily"]) == 7
    assert sum(day["total_turns"] for day in report["daily"]) == 3


def test_daily_totals_assign_fractional_timestamp_to_correct_beijing_day(admin_client):
    today = (datetime.now(UTC) + timedelta(hours=8)).date()
    yesterday = today - timedelta(days=1)
    just_before_midnight = datetime.combine(yesterday, time(15, 59, 59, 999_500), UTC)
    with sqlite3.connect(admin_client.app.state.settings.database_path) as database:
        database.execute(
            """INSERT INTO turn_traces (id, request_id, conversation_id, user_id, status, created_at)
               VALUES ('last', 'last-request', 'last-conversation', 'alice', 'completed', ?)""",
            (just_before_midnight.isoformat(),),
        )
    payload = admin_client.get(f"{PREFIX}/overview?days=7", headers=ADMIN).json()
    assert payload["daily"][-2] == {"day": yesterday.isoformat(), "total_turns": 1, "failed_turns": 0}
    assert payload["daily"][-1]["total_turns"] == 3


def test_trace_filters_pagination_and_privacy(admin_client):
    result = admin_client.get(f"{PREFIX}/traces?days=7&limit=1&page=2", headers=ADMIN).json()
    assert result["total"] == 3
    assert [row["id"] for row in result["items"]] == ["trace-two"]
    filtered = admin_client.get(
        f"{PREFIX}/traces?status=failed&scenario=billing_dispute&safe_fallback=true&trace_id=trace-t",
        headers=ADMIN,
    ).json()
    assert [row["id"] for row in filtered["items"]] == ["trace-two"]
    assert admin_client.get(f"{PREFIX}/traces?scenario=unclassified", headers=ADMIN).json()["total"] == 1
    detail = admin_client.get(f"{PREFIX}/traces/trace-two", headers=ADMIN).json()
    assert detail["trace"]["id"] == "trace-two"
    assert "user_id" not in detail["trace"]
    assert detail["tool_spans"] == []
    assert admin_client.get(f"{PREFIX}/traces/missing", headers=ADMIN).status_code == 404
    assert admin_client.get("/api/v1/observability/traces/trace-two", headers={"X-Demo-User": "alice"}).status_code == 404


def test_quality_has_empty_state_and_reads_saved_evaluations(admin_client):
    assert admin_client.get(f"{PREFIX}/eval-runs", headers=ADMIN).json() == []
    history = EvalHistory(admin_client.app.state.settings.database_path)
    result = EvalCaseResult(
        case_id="return-case", passed=False, actual_scenario="unknown",
        executed_tools=[], failures=["required tool missing: get_active_rental"],
        description="已归还但继续计费", expected_scenario="return_failure",
        required_tools=["get_active_rental"],
    )
    run_id = asyncio.run(history.save("support_cases.json", EvalReport(results=[result])))
    runs = admin_client.get(f"{PREFIX}/eval-runs", headers=ADMIN).json()
    assert (runs[0]["id"], runs[0]["total"], runs[0]["passed"]) == (run_id, 1, 0)
    detail = admin_client.get(f"{PREFIX}/eval-runs/{run_id}", headers=ADMIN).json()
    assert detail["results"][0]["expected_scenario"] == "return_failure"
    assert detail["results"][0]["failures"] == ["required tool missing: get_active_rental"]
    assert admin_client.get(f"{PREFIX}/eval-runs/missing", headers=ADMIN).status_code == 404


def test_quality_empty_suite_has_no_pass_rate(admin_client):
    history = EvalHistory(admin_client.app.state.settings.database_path)
    run_id = asyncio.run(history.save("empty.json", EvalReport(results=[])))
    assert admin_client.get(f"{PREFIX}/eval-runs", headers=ADMIN).json()[0]["pass_rate"] is None
    assert admin_client.get(f"{PREFIX}/eval-runs/{run_id}", headers=ADMIN).json()["pass_rate"] is None
