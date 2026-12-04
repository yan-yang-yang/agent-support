import asyncio

from fastapi.testclient import TestClient

from app.application import create_app
from app.config import Settings
from app.evals.history import EvalHistory
from app.evals.reply import _trace_snapshot
from app.evals.types import EvalCaseResult, EvalReply, EvalReport
from app.observability.types import TraceDecision


def test_legacy_trace_has_no_decision_or_tool_reason(tmp_path):
    app = create_app(Settings(database_path=tmp_path / "trace.db"))

    async def create_legacy_trace():
        session = await app.state.trace_service.start_turn(
            request_id="legacy-request", conversation_id="legacy-conversation",
            user_id="demo-user", content="附近哪里有伞？",
        )
        await app.state.tool_call_repository.start(
            request_id="legacy-request", conversation_id="legacy-conversation",
            user_id="demo-user", tool_name="find_nearby_stations", arguments={"limit": 3},
        )
        await session.finish("completed")
        return session.id

    with TestClient(app) as client:
        trace_id = asyncio.run(create_legacy_trace())
        response = client.get(f"/api/v1/observability/traces/{trace_id}")

    assert response.status_code == 200
    detail = response.json()
    assert detail["decision"] is None
    assert detail["tool_spans"][0]["reason"] is None


def test_trace_decision_is_exposed_in_detail_and_saved_evidence(tmp_path):
    admin_token = "example-admin-token-for-local-tests"
    settings = Settings(database_path=tmp_path / "trace.db", admin_token=admin_token)
    app = create_app(settings)

    async def save_trace_and_eval():
        session = await app.state.trace_service.start_turn(
            request_id="demo-request", conversation_id="demo-conversation",
            user_id="demo-user", content="我还伞后怎么还在扣费？",
        )
        session.scenario = "return_overcharge"
        session.decision = TraceDecision("review_available", "账单与归还记录存在时间差。", 2)
        tools = app.state.tool_call_repository
        call_id = await tools.start(
            request_id="demo-request", conversation_id="demo-conversation",
            user_id="demo-user", tool_name="get_order_fee_breakdown",
            arguments={"_decision_reason": "核对归还后产生的费用。", "order_id": "private-order-id"},
        )
        await tools.complete(call_id, status="success", result={"reference": "private-result"})
        await session.finish("completed")
        detail = await app.state.trace_repository.get_detail(session.id, "demo-user")
        assert detail is not None
        result = EvalCaseResult(
            case_id="return-overcharge", passed=True, actual_scenario="return_overcharge",
            executed_tools=["get_order_fee_breakdown"], failures=[],
            reply=EvalReply(content="可申请复核。", trace=_trace_snapshot(detail)),
        )
        run_id = await EvalHistory(settings.database_path).save(
            "demo_cases.json", EvalReport(results=[result], mode="full_reply"),
        )
        return session.id, run_id

    admin = {"Authorization": f"Bearer {admin_token}"}
    with TestClient(app) as client:
        trace_id, run_id = asyncio.run(save_trace_and_eval())
        own = client.get(f"/api/v1/observability/traces/{trace_id}")
        assert client.get(
            f"/api/v1/observability/traces/{trace_id}", headers={"X-Demo-User": "other-user"},
        ).status_code == 404
        admin_detail = client.get(f"/api/v1/admin/traces/{trace_id}", headers=admin)
        saved = client.get(f"/api/v1/admin/eval-runs/{run_id}", headers=admin)

    assert (own.status_code, admin_detail.status_code, saved.status_code) == (200, 200, 200)
    for response in (own, admin_detail, saved):
        for private_value in ("private-order-id", "private-result", "arguments_json", "_decision_reason"):
            assert private_value not in response.text
    for detail in (own.json(), admin_detail.json(), saved.json()["results"][0]["reply"]["trace"]):
        assert detail["decision"] == {
            "outcome": "review_available",
            "reason": "账单与归还记录存在时间差。",
            "planning_rounds": 2,
        }
        assert detail["tool_spans"][0]["reason"] == "核对归还后产生的费用。"
