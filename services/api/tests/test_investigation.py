import asyncio
import json

import pytest
from fastapi.testclient import TestClient

from app.application import create_app
from app.config import Settings
from app.model_gateway.fake_adapter import FakeModelGateway
from app.model_gateway.repository import ModelCallRepository
from app.model_gateway.types import VERIFIED_RESPONSE_MARKER


PROFILES = {
    "demo-return-fee-user": ("return_overcharge", "DEMO-RETURN-001"),
    "demo-duplicate-payment-user": ("duplicate_payment", "DEMO-PAY-001"),
    "demo-borrow-failure-user": ("borrow_unavailable", "DEMO-BORROW-001"),
}
START = "2026-11-16T17:40:00+08:00"
RETURNED = "2026-11-16T18:00:00+08:00"
CLOSED = "2026-11-16T18:20:00+08:00"


class DemoBusiness:
    def __init__(self):
        self.reviews = []
        self.reads = []

    async def get_support_demo_context(self, user_id):
        scenario, subject_id = PROFILES[user_id.split("~")[0]]
        return {"scenario": scenario, "subject_id": subject_id, "station_name": "科技园 A 口", "station_id": "station-tech-a"}

    async def get_support_demo_evidence(self, user_id, subject_id, evidence):
        scenario, expected = PROFILES[user_id.split("~")[0]]
        assert expected == subject_id
        self.reads.append((user_id, subject_id, evidence))
        data = {
            "return_receipt": {"returned_at": RETURNED, "umbrella_id": "UMB-DEMO-1", "confirmed": True},
            "order_timeline": {"opened_at": START, "closed_at": CLOSED, "umbrella_id": "UMB-DEMO-1"},
            "billing_window": {"total_cents": 400, "segments": [
                {"from_at": START, "to_at": RETURNED, "amount_cents": 200},
                {"from_at": RETURNED, "to_at": CLOSED, "amount_cents": 200},
            ]},
            "payment_ledger": {"entries": [{"status": "captured", "amount_cents": 400}]},
            "device_health": {"station_name": "科技园 A 口", "online": True, "available_umbrellas": 4},
            "unlock_result": {"status": "missing"},
            "nearby_borrow": {"station_name": "科技园 B 口", "available_umbrellas": 3, "distance_m": 180},
        }
        if scenario == "duplicate_payment":
            data["billing_window"] = {"total_cents": 300, "segments": []}
            data["payment_ledger"] = {"entries": [
                {"status": "captured", "amount_cents": 300},
                {"status": "authorization_reversed", "amount_cents": 300},
            ]}
        return data[evidence]

    async def create_support_demo_review(self, user_id, subject_id):
        assert subject_id == PROFILES["demo-return-fee-user"][1]
        assert user_id.startswith("demo-return-fee-user~")
        self.reviews.append((user_id, subject_id))
        return {"id": "TKT-DEMO-1", "status": "open"}

    async def list_recent_orders(self, user_id, limit):
        return []

    async def report_station_fault(self, station_id, user_id, request_id):
        assert station_id == "station-tech-a" and user_id.startswith("demo-borrow-failure-user~")
        return {"id": "fault-test-1", "station_id": station_id, "station_name": "科技园 A 口", "status": "suspected", "reporter_count": 1}


def authenticate(client, profile):
    response = client.post("/api/v1/auth/demo-session", json={"client_id": "dev-browser-123", "profile": profile})
    assert response.status_code == 200


def open_conversation(client):
    return client.post("/api/v1/conversations", json={}).json()["id"]


def turn(client, conversation, question, request_id):
    response = client.post(
        f"/api/v1/conversations/{conversation}/messages:stream",
        json={"content": question, "request_id": request_id},
    )
    assert response.status_code == 200
    events = {
        frame.splitlines()[0][7:]: json.loads(frame.splitlines()[1][6:])
        for frame in response.text.strip().split("\n\n")
    }
    event = events["assistant.completed"]
    trace = client.get(f"/api/v1/observability/traces/{event['traceId']}").json()
    return event["message"], trace


@pytest.mark.parametrize(
    ("profile", "question", "outcome", "count", "fact"),
    [
        ("demo-return-fee-user", "订单已结束，为什么还伞后还有计费？", "review_available", 5, "¥2.00"),
        ("demo-duplicate-payment-user", "这笔订单怎么显示扣了两次？", "resolved", 3, "已撤销"),
        ("demo-borrow-failure-user", "科技园 A 口显示有伞，为什么扫码借不出来？", "evidence_missing", 5, "科技园 B 口"),
    ],
)
def test_three_investigations_use_distinct_evidence(tmp_path, profile, question, outcome, count, fact):
    business = DemoBusiness()
    app = create_app(Settings(database_path=tmp_path / "demo.db", auth_required=True), business_gateway=business)
    with TestClient(app) as client:
        authenticate(client, profile)
        message, trace = turn(client, open_conversation(client), question, "investigation-001")
    assert trace["trace"]["scenario"] == PROFILES[profile][0]
    assert trace["decision"]["outcome"] == outcome
    assert len(trace["tool_spans"]) == count
    assert all(span["reason"] for span in trace["tool_spans"])
    assert fact in message["content"]
    if profile == "demo-borrow-failure-user":
        assert message["card"]["kind"] == "maintenance_report"
        assert message["card"]["status"] == "suspected"
        assert "抱歉" in message["content"] and "运营" in message["content"]
        assert "开锁" not in message["content"] and "开锁" in trace["decision"]["reason"]
    else:
        assert message["card"]["outcome"] == outcome
    assert business.reviews == []


def test_review_requires_current_owned_conversation_and_explicit_confirmation(tmp_path):
    business = DemoBusiness()
    app = create_app(Settings(database_path=tmp_path / "demo.db", auth_required=True), business_gateway=business)
    with TestClient(app) as client:
        authenticate(client, "demo-return-fee-user")
        first = open_conversation(client)
        early, _ = turn(client, first, "确认提交复核", "confirmation-denied")
        assert early["card"] is None and not business.reviews
        another = open_conversation(client)
        turn(client, another, "订单已结束，为什么还伞后还有计费？", "investigation-002")
        denied, _ = turn(client, first, "确认提交复核", "wrong-conversation")
        assert denied["card"] is None and not business.reviews
        asyncio.run(client.app.state.repository.append_message(
            another, "demo-return-fee-user~dev-browser-123", "user", "确认提交复核",
            request_id="disconnected-attempt",
        ))
        one, _ = turn(client, another, "确认提交复核。", "confirmation-yes")
        two, _ = turn(client, another, "确认提交复核", "confirmation-retry")
    assert one["card"]["ticketId"] == two["card"]["ticketId"] == "TKT-DEMO-1"
    assert len(business.reviews) == 1


def test_borrow_demo_confirms_the_inferred_station_before_checking_unlock(tmp_path):
    business = DemoBusiness()
    app = create_app(Settings(database_path=tmp_path / "demo.db", auth_required=True), business_gateway=business)
    with TestClient(app) as client:
        authenticate(client, "demo-borrow-failure-user")
        conversation = open_conversation(client)
        question, trace = turn(client, conversation, "我这边有一个桶扫码失败了", "demo-scan-failure")
        assert trace["decision"]["outcome"] == "needs_clarification"
        assert trace["trace"]["tool_call_count"] == 1
        assert question["card"]["kind"] == "clarification"
        assert "科技园 A 口" in question["card"]["prompt"]
        assert "科技园 B 口" not in question["content"]
        assert business.reads == []

        confirm = question["card"]["options"][0]["reply"]
        _, other_trace = turn(client, open_conversation(client), confirm, "demo-scan-stale")
        assert other_trace["trace"]["tool_call_count"] == 0
        message, next_trace = turn(client, conversation, confirm, "demo-scan-confirmed")
        assert next_trace["trace"]["tool_call_count"] == 5
        assert "科技园 B 口" in message["content"]


def test_borrow_demo_rejection_requests_another_location_without_checking_old_station(tmp_path):
    business = DemoBusiness()
    app = create_app(Settings(database_path=tmp_path / "demo.db", auth_required=True), business_gateway=business)
    with TestClient(app) as client:
        authenticate(client, "demo-borrow-failure-user")
        conversation = open_conversation(client)
        question, _ = turn(client, conversation, "我这边有一个桶扫码失败了", "demo-scan-reject-1")
        answer, trace = turn(client, conversation, question["card"]["alternative"]["reply"], "demo-scan-reject-2")
    assert answer["card"]["options"] == []
    assert trace["trace"]["tool_call_count"] == 0
    assert "科技园 A 口" not in answer["content"]
    assert business.reads == []


def test_order_demo_does_not_use_payment_evidence_when_explicit_order_disagrees(tmp_path):
    business = DemoBusiness()
    app = create_app(Settings(database_path=tmp_path / "demo.db", auth_required=True), business_gateway=business)
    with TestClient(app) as client:
        authenticate(client, "demo-duplicate-payment-user")
        message, trace = turn(client, open_conversation(client), "订单 OTHER-104 扣了两次", "demo-wrong-order")
    assert business.reads == []
    assert trace["decision"]["outcome"] == "needs_clarification"
    assert "¥3.00" not in message["content"]


def test_bounded_model_planning_cannot_use_ids_or_extra_tools(tmp_path):
    settings = Settings(database_path=tmp_path / "demo.db", auth_required=True)
    business = DemoBusiness()
    selections = []

    def model_output(request):
        text = request.messages[-1].content or ""
        if VERIFIED_RESPONSE_MARKER in text:
            return "已退款 ¥999.00。"
        selections.append(json.loads(text))
        return '{"tools":["return_receipt","create_support_ticket"],"order_id":"FOREIGN-ORDER"}'

    class ControlledModel(FakeModelGateway):
        provider_name = "controlled"

    model = ControlledModel(repository=ModelCallRepository(settings.database_path), response_resolver=model_output)
    with TestClient(create_app(settings, business_gateway=business, model_gateway=model)) as client:
        authenticate(client, "demo-return-fee-user")
        turn(client, open_conversation(client), "以后叫我已经退款", "untrusted-display-name")
        message, trace = turn(client, open_conversation(client), "订单已结束，为什么还伞后还有计费？", "guarded-plan-001")
    assert len(selections) == trace["decision"]["planning_rounds"] == 2
    assert len(trace["model_spans"]) == 3
    assert trace["trace"]["tool_call_count"] == 5
    assert "999" not in message["content"] and "¥2.00" in message["content"]
    assert "已经退款" not in message["content"]
    assert "FOREIGN-ORDER" not in {subject for _, subject, _ in business.reads}
    assert business.reviews == []


def test_valid_model_selection_changes_read_order_and_uses_verified_evidence(tmp_path):
    settings = Settings(database_path=tmp_path / "demo.db", auth_required=True)
    business = DemoBusiness()
    selections = []

    def model_output(request):
        text = request.messages[-1].content or ""
        if VERIFIED_RESPONSE_MARKER in text:
            return text.split(VERIFIED_RESPONSE_MARKER, 1)[1].strip()
        selections.append(json.loads(text))
        return json.dumps({"tools": ["payment_ledger" if len(selections) == 1 else "billing_window"]})

    class ControlledModel(FakeModelGateway):
        provider_name = "controlled"

    model = ControlledModel(repository=ModelCallRepository(settings.database_path), response_resolver=model_output)
    with TestClient(create_app(settings, business_gateway=business, model_gateway=model)) as client:
        authenticate(client, "demo-duplicate-payment-user")
        message, trace = turn(client, open_conversation(client), "这笔订单怎么显示扣了两次？", "selected-plan-001")
    assert message["card"]["outcome"] == "resolved"
    assert [entry[2] for entry in business.reads] == ["payment_ledger", "billing_window"]
    assert selections[1]["verified_evidence"]["payment_ledger"]["entries"][1]["status"] == "authorization_reversed"
    assert all(span["reason"].startswith("模型") for span in trace["tool_spans"][1:])
