import pytest
from fastapi.testclient import TestClient

from app.application import create_app
from app.config import Settings
from test_investigation import DemoBusiness, authenticate, open_conversation, turn


ISSUE = "我伞还了，设备怎么还在计费"
ORDER_ID = "US202611160301"


class ReturnBusiness(DemoBusiness):
    def __init__(self, confirmed_at=None):
        super().__init__()
        self.confirmed_at = confirmed_at
        self.tickets = {}

    async def get_active_rental(self, user_id):
        return {"id": "active-return", "order_id": ORDER_ID, "station_id": "tech-a",
                "started_at": "2026-11-16T17:40:00+08:00", "status": "active"}

    async def get_return_confirmation(self, user_id, order_id):
        assert user_id.startswith("demo-return-fee-user~") and order_id == ORDER_ID
        return {"confirmed_at": self.confirmed_at, "station_id": "tech-b" if self.confirmed_at else None}

    async def search_stations(self, query):
        return [await self.get_station_status("tech-b")] if "西门" in query else []

    async def get_station_status(self, station_id):
        assert station_id == "tech-b"  # The user returned at a different station than they borrowed from.
        return {"id": station_id, "name": "科技园西门", "online": False, "lat": 30.27, "lng": 120.15,
                "available_umbrellas": 3, "available_docks": 2}

    async def create_support_ticket(self, payload):
        self.tickets.setdefault(payload["idempotency_key"], payload)
        return {**payload, "id": "TKT-RETURN", "status": "open"}


@pytest.fixture
def make_chat(tmp_path):
    def make(confirmed_at=None):
        business = ReturnBusiness(confirmed_at)
        app = create_app(Settings(database_path=tmp_path / "return.db", auth_required=True), business_gateway=business)
        return TestClient(app), business
    return make


def test_active_missing_return_event_collects_observations_and_only_files_on_confirmation(make_chat):
    client, business = make_chat()
    with client:
        authenticate(client, "demo-return-fee-user")
        conversation = open_conversation(client)
        first, trace = turn(client, conversation, ISSUE, "return-check-001")
        assert trace["trace"]["scenario"] == "return_pending"
        assert first["card"]["kind"] == "clarification"
        assert "还在" in first["card"]["prompt"] or "留下" in first["card"]["prompt"]
        assert "18:00" not in first["content"] and "¥" not in first["content"]
        location, _ = turn(client, conversation, "伞已留在伞桩", "return-check-002")
        assert "网点" in location["card"]["prompt"]
        time, _ = turn(client, conversation, "科技园西门", "return-check-003")
        assert "时间" in time["card"]["prompt"]
        review, trace = turn(client, conversation, "大概18点左右", "return-check-004")
        assert "离线" in review["card"]["hint"]
        assert "缺少设备归还确认" in trace["decision"]["reason"]
        assert "已归还" not in review["content"] and not business.tickets
        confirm = review["card"]["options"][0]["reply"]
        turn(client, open_conversation(client), confirm, "other-conversation")
        assert not business.tickets
        sent, _ = turn(client, conversation, confirm, "return-check-005")
    assert sent["card"]["ticketId"] == "TKT-RETURN"
    [ticket] = business.tickets.values()
    assert ticket["references"]["station_id"] == "tech-b"
    assert "用户自述" in ticket["summary"] and "18点" in ticket["summary"]


def test_umbrella_still_held_does_not_infer_device_fault_or_create_ticket(make_chat):
    client, business = make_chat()
    with client:
        authenticate(client, "demo-return-fee-user")
        conversation = open_conversation(client)
        turn(client, conversation, ISSUE, "return-check-001")
        answer, trace = turn(client, conversation, "伞还在我手上", "return-check-002")
    assert "结束" in answer["content"] and "故障" not in answer["content"]
    assert not business.tickets
    assert {span["name"] for span in trace["tool_spans"]} == {"get_active_rental", "get_return_confirmation"}


def test_verified_return_time_with_open_order_does_not_reask_time_or_claim_a_charge(make_chat):
    client, business = make_chat("2026-11-16T17:55:00+08:00")
    with client:
        authenticate(client, "demo-return-fee-user")
        answer, trace = turn(client, open_conversation(client), ISSUE, "return-check-001")
    assert "17:55" in answer["card"]["hint"] and "仍在计费" in answer["card"]["hint"]
    assert trace["decision"]["outcome"] == "review_available"
    assert "¥" not in answer["content"] and not business.tickets


def test_unclear_charge_wording_checks_order_state_before_assuming_a_settled_order(make_chat):
    client, _ = make_chat()
    with client:
        authenticate(client, "demo-return-fee-user")
        message, trace = turn(client, open_conversation(client), "我伞还了，为什么又扣了钱？", "return-check-001")
    assert trace["trace"]["scenario"] == "return_pending"
    assert message["card"]["step"] == "physical"


def test_pending_return_cancel_expires_card_and_receipt_change_needs_new_confirmation(make_chat):
    client, business = make_chat("2026-11-16T17:55:00+08:00")
    with client:
        authenticate(client, "demo-return-fee-user")
        conversation = open_conversation(client)
        offer, _ = turn(client, conversation, ISSUE, "pending-review-001")
        confirm = offer["card"]["options"][0]["reply"]
        business.confirmed_at = "2026-11-16T18:09:00+08:00"
        new, _ = turn(client, conversation, confirm, "pending-review-002")
        assert not business.tickets and "18:09" in new["card"]["hint"]
        cancel, trace = turn(client, conversation, new["card"]["alternative"]["reply"], "pending-review-003")
        assert trace["decision"]["outcome"] == "review_cancelled" and cancel["card"] is None
        turn(client, conversation, confirm, "pending-review-004")
        assert not business.tickets
