import pytest
from fastapi.testclient import TestClient

from app.application import create_app
from app.config import Settings
from test_investigation import authenticate, open_conversation, turn


class ClarificationBusiness:
    orders = [
        {"id": "US202611160201", "started_at": "2026-11-16T08:30:00+08:00", "status": "active", "duration_minutes": 42, "total_amount": 3},
        {"id": "US202611150101", "started_at": "2026-11-15T15:30:00+08:00", "status": "completed", "duration_minutes": 30, "total_amount": 2.5},
        {"id": "US202611160083", "started_at": "2026-11-15T08:10:00+08:00", "status": "completed", "duration_minutes": 20, "total_amount": 2},
    ]
    stations = [
        {"id": "tech-a", "name": "科技园 A 口", "lat": 30.27, "lng": 120.15, "online": True, "available_umbrellas": 4, "available_docks": 0},
        {"id": "tech-b", "name": "科技园 B 口", "lat": 30.28, "lng": 120.16, "online": True, "available_umbrellas": 3, "available_docks": 2},
    ]

    async def list_recent_orders(self, user_id, limit):
        assert user_id == "demo-user~dev-browser-123"
        return self.orders[:limit]

    async def get_order_billing(self, order_id):
        order = next(order for order in self.orders if order["id"] == order_id)
        return {"order_id": order_id, "items": [], "total_amount": order["total_amount"]}

    async def get_active_rental(self, user_id):
        return None

    async def search_stations(self, query):
        query = "".join(query.lower().split())
        if "a口" in query:
            return self.stations[:1]
        if "b口" in query:
            return self.stations[1:]
        return self.stations if "科技园" in query else []

    async def find_nearby_stations(self, *, lat, lng, purpose, radius_m):
        assert purpose == "borrow" and (lat, lng) in {(30.27, 120.15), (30.28, 120.16)}
        return self.stations

    async def get_station_status(self, station_id):
        return next(station for station in self.stations if station["id"] == station_id)

    async def report_station_fault(self, station_id, user_id, request_id):
        station = await self.get_station_status(station_id)
        return {"id": "fault-test", "station_id": station_id, "station_name": station["name"], "status": "suspected", "reporter_count": 1}


@pytest.fixture
def chat(tmp_path):
    app = create_app(Settings(database_path=tmp_path / "clarify.db", auth_required=True), business_gateway=ClarificationBusiness())
    with TestClient(app) as client:
        authenticate(client, "demo-user")

        def send(conversation, question):
            send.turn_count += 1
            return turn(client, conversation, question, f"clarify-{send.turn_count:03d}")

        send.turn_count = 0
        yield send, lambda: open_conversation(client)


def test_unspecified_scan_failure_asks_for_location_then_uses_reply(chat):
    send, new = chat
    conversation = new()
    question, trace = send(conversation, "我这边有一个桶扫码失败了")
    assert trace["trace"]["scenario"] == "borrow_unavailable"
    assert trace["decision"]["outcome"] == "needs_clarification"
    assert trace["trace"]["model_call_count"] == 0
    assert "网点" in question["content"] and "桶身" in question["card"]["hint"]
    assert not any(span["name"] == "find_nearby_stations" for span in trace["tool_spans"])
    reply, _ = send(conversation, "科技园 A 口那个")
    assert "科技园 A 口" in reply["content"] and "科技园 B 口" in reply["content"]
    assert "开锁" not in reply["content"] and reply["card"]["status"] == "suspected"


def test_scan_failure_uses_existing_location_and_asks_when_landmark_is_ambiguous(chat):
    send, new = chat
    conversation = new()
    send(conversation, "我刚到科技园 B 口")
    candidate, trace = send(conversation, "这个桶扫不上")
    assert "科技园 B 口" in candidate["card"]["prompt"]
    assert "find_nearby_stations" not in {span["name"] for span in trace["tool_spans"]}
    reply, _ = send(conversation, "是")
    assert "科技园 B 口" in reply["content"] and "疑似故障" in reply["content"]
    ambiguous = new()
    question, _ = send(ambiguous, "科技园的桶扫码失败")
    assert [option["label"] for option in question["card"]["options"]] == ["科技园 A 口", "科技园 B 口"]
    assert question["content"].endswith("？")
    selected, _ = send(ambiguous, question["card"]["options"][1]["reply"])
    assert "科技园 B 口" in selected["content"] and selected["card"]["status"] == "suspected"


def test_billing_clarifies_which_owned_order_then_uses_time_in_short_reply(chat):
    send, new = chat
    conversation = new()
    reply, trace = send(conversation, "我的费用有问题")
    assert reply["card"]["kind"] == "clarification"
    assert reply["card"]["prompt"] == "要查哪笔订单？"
    assert len(reply["card"]["options"]) == 3
    assert {span["name"] for span in trace["tool_spans"]} == {"list_recent_orders"}
    answer, _ = send(conversation, "11月15日早上那单")
    assert answer["card"]["orderId"] == "US202611160083"
    assert "¥2.00" in answer["content"]
    followup, _ = send(conversation, "这笔为什么扣费？")
    assert followup["card"]["orderId"] == "US202611160083"


def test_explicit_order_conflict_does_not_fall_back_to_recent_order(chat):
    send, new = chat
    answer, trace = send(new(), "订单号 US202611160999 为什么扣费？")
    assert answer["card"]["kind"] == "clarification"
    assert {span["name"] for span in trace["tool_spans"]} == {"list_recent_orders"}


def test_billing_can_infer_order_from_earlier_borrow_time(chat):
    send, new = chat
    conversation = new()
    send(conversation, "我是在11月15日早上借的伞")
    reply, _ = send(conversation, "想查一下费用")
    assert reply["card"]["orderId"] == "US202611160083"


def test_billing_resolves_currently_accruing_charge_from_order_status(chat):
    send, new = chat
    reply, _ = send(new(), "为什么还在计费？")
    assert reply["card"]["orderId"] == "US202611160201"


def test_billing_reuses_partial_clues_across_clarification_turns(chat):
    send, new = chat
    conversation = new()
    send(conversation, "我的费用有问题")
    question, _ = send(conversation, "11月15日那天")
    assert "US202611160201" not in question["card"]["candidateIds"]
    reply, _ = send(conversation, "上午那单")
    assert reply["card"]["orderId"] == "US202611160083"
