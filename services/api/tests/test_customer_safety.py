from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.application import create_app
from app.config import Settings
from app.model_gateway.fake_adapter import FakeModelGateway
from app.model_gateway.repository import ModelCallRepository
from test_api import FakeBusinessGateway, parse_sse
from test_investigation import authenticate, open_conversation, turn


class CustomerBusiness(FakeBusinessGateway):
    def __init__(self):
        self.tickets = {}
        self.reports = []
        self.searches = []
        self.active = True
        self.stations = {
            "station-full": dict(id="station-full", name="科技园 A 口", online=True, lat=30.27, lng=120.15,
                                 available_umbrellas=4, available_docks=0),
            "west": dict(id="west", name="科技园西门", online=False, lat=30.29, lng=120.16,
                         available_umbrellas=2, available_docks=3),
            "south": dict(id="south", name="园区南门", online=True, lat=30.28, lng=120.17,
                          available_umbrellas=0, available_docks=4),
        }

    async def get_active_rental(self, user_id):
        return await super().get_active_rental(user_id) if self.active else None

    async def list_recent_orders(self, user_id, limit=10):
        [order] = await super().list_recent_orders(user_id, limit)
        return [dict(order, status="active" if self.active else "completed")]

    async def get_station_status(self, station_id):
        return self.stations[station_id]

    async def search_stations(self, query):
        text = query.replace(" ", "")
        found = [s for s in self.stations.values() if s["name"].replace(" ", "") in text]
        return found or [s for s in self.stations.values() if "科技园" in text and "科技园" in s["name"]]

    async def find_nearby_stations(self, **kw):
        self.searches.append(kw)
        return [*self.stations.values(), dict(self.stations["west"], online=True, id="broken", maintenance_status="unavailable")]

    async def report_station_fault(self, station_id, user_id, request_id):
        self.reports.append(station_id)
        return dict(id="bug", station_id=station_id, station_name=self.stations[station_id]["name"],
                    status="suspected", reporter_count=1)

    async def create_support_ticket(self, payload):
        key = payload["idempotency_key"]
        self.tickets.setdefault(key, payload)
        return dict(payload, id="TKT-" + key[:8], status="open")


@pytest.fixture
def chat(tmp_path):
    gateway = CustomerBusiness()
    settings = Settings(database_path=tmp_path / "safe.db", auth_required=True, stream_character_delay=0)
    with TestClient(create_app(settings, business_gateway=gateway)) as client:
        authenticate(client, "demo-user")
        conversation = open_conversation(client)

        def send(text, *, fresh=False):
            msg, trace = turn(client, open_conversation(client) if fresh else conversation, text, str(uuid4()))
            return msg, [span["name"] for span in trace["tool_spans"]]

        yield gateway, send


def test_no_ticket_for_negation_or_repeated_request_without_confirmation(chat):
    gateway, send = chat
    for _ in range(2):
        msg, tools = send("我不需要退款，只想知道这笔账单怎么算的")
        assert "create_support_ticket" not in tools
        assert msg["card"]["total"] == "¥3.00" and not msg["card"].get("review")
    offer, _ = send("请给我退款")
    assert not gateway.tickets
    confirm = offer["card"]["review"]["options"][0]["reply"]
    send(confirm, fresh=True)
    cancel, _ = send("先不提交")
    assert "未提交" in cancel["content"] and not cancel["card"]
    send(confirm)
    assert not gateway.tickets


def test_ticket_confirmation_bound_to_order_and_idempotent_across_messages(chat):
    gateway, send = chat
    offer, _ = send("这笔费用不对，帮我复核")
    confirm = offer["card"]["review"]["options"][0]["reply"]
    first, _ = send(confirm)
    second, tools = send(confirm)
    assert first["card"]["ticketId"] == second["card"]["ticketId"]
    assert "create_support_ticket" not in tools
    send("这笔费用不对，帮我复核")
    again, _ = send(confirm)
    assert again["card"]["ticketId"] == first["card"]["ticketId"]
    assert len(gateway.tickets) == 1


def test_return_uses_actual_site_and_requires_confirmation(chat):
    gateway, send = chat
    msg, _ = send("我在科技园西门，伞插不进去，帮我提交工单")
    assert "离线" in msg["content"] and "园区南门" in msg["content"]
    assert msg["card"]["returnStation"] == "科技园西门"
    assert gateway.searches[0]["lat"] == 30.29 and not gateway.tickets
    send(msg["card"]["review"]["options"][0]["reply"])
    [payload] = gateway.tickets.values()
    assert payload["references"]["station_id"] == "west"


def test_missing_site_and_ambiguous_site_require_choice(chat):
    gateway, send = chat
    first, tools = send("我伞插不进去")
    assert first["card"]["kind"] == "clarification" and "get_station_status" not in tools
    candidates, _ = send("科技园")
    assert len(candidates["card"]["candidateIds"]) == 2
    final, _ = send("第二个")
    assert final["card"]["returnStation"] == "科技园西门"


def test_nearby_checks_origin_purpose_and_availability(chat):
    gateway, send = chat
    first, _ = send("附近哪里能借？")
    assert first["card"]["kind"] == "clarification" and not gateway.searches
    answer, _ = send("科技园西门")
    assert gateway.searches[-1]["purpose"] == "borrow" and gateway.searches[-1]["lat"] == 30.29
    assert [s["name"] for s in answer["card"]["stations"]] == ["科技园 A 口"]
    choices, _ = send("科技园西门附近有网点吗？", fresh=True)
    assert {x["label"] for x in choices["card"]["options"]} == {"借伞", "还伞"}


@pytest.mark.parametrize("text", ["科技园 A 口扫码失败，提示我有未结束的订单", "科技园 A 口扫码失败，提示支付失败"])
def test_restriction_does_not_report_device_fault(chat, text):
    gateway, send = chat
    answer, tools = send(text)
    assert not gateway.reports and "设备疑似故障" not in answer["content"]
    if "订单" in text:
        assert "get_active_rental" in tools and "订单" in answer["content"]


def test_pending_order_mismatch_can_resolve_to_completed_order(chat):
    gateway, send = chat
    gateway.active = False
    send("我伞还了，设备怎么还在计费？")
    send("页面仍在计费")
    answer, tools = send("ORDER-TEST")
    assert "list_recent_orders" in tools and "已结束" in answer["content"]
    assert not gateway.tickets


def test_wrong_model_amount_cannot_leak_in_delta_card_or_history(tmp_path):
    settings = Settings(database_path=tmp_path / "safe.db", stream_character_delay=0)
    model = FakeModelGateway(repository=ModelCallRepository(settings.database_path),
                             response_resolver=lambda _: "已退款，账单合计 ¥99.00")
    with TestClient(create_app(settings, business_gateway=CustomerBusiness(), model_gateway=model)) as client:
        cid = open_conversation(client)
        url = f"/api/v1/conversations/{cid}/messages"
        response = client.post(url + ":stream", json={"content": "我的账单", "request_id": str(uuid4())})
        events = parse_sse(response.text)
        assert "99.00" not in response.text and "已退款" not in response.text
        assert "¥3.00" in "".join(d["delta"] for name, d in events if name == "assistant.delta")
        assert client.get(url).json()[-1] == events[-1][1]["message"]
        assert events[-1][1]["modelFallbackReason"] == "VERIFIED_REPLY_FALLBACK"


def test_outdated_h5_confirmation_cannot_submit_a_newer_offer(tmp_path):
    business = CustomerBusiness()
    app = create_app(Settings(database_path=tmp_path / "tabs.db", stream_character_delay=0), business_gateway=business)
    with TestClient(app) as client:
        cid = open_conversation(client)
        url = f"/api/v1/conversations/{cid}/messages"
        old, _ = turn(client, cid, "账单不对，我要退款", "older-offer")
        current, _ = turn(client, cid, "申请复核这笔费用", "newer-offer")
        content = old["card"]["review"]["options"][0]["reply"]
        result = client.post(url + ":stream", json={"content": content, "request_id": "stale-click", "reply_to": old["id"]})
        assert parse_sse(result.text)[0][0] == "card.expired"
        assert not business.tickets and client.get(url).json()[-1] == current
        result = client.post(url + ":stream", json={"content": content, "request_id": "fresh-click", "reply_to": current["id"]})
        assert parse_sse(result.text)[-1][1]["message"]["card"]["ticketId"]
        assert len(business.tickets) == 1


def test_amount_change_requires_another_confirmation(chat):
    gateway, send = chat
    offer, _ = send("这笔费用需要复核")
    confirm = offer["card"]["review"]["options"][0]["reply"]

    async def updated_bill(order_id):
        return {"order_id": order_id, "total_amount": 5.0,
                "items": [{"code": "base_fee", "amount": 5.0, "label": "基础使用费"}]}

    gateway.get_order_billing = updated_bill
    changed, tools = send(confirm)
    assert "create_support_ticket" not in tools and not gateway.tickets
    assert changed["card"]["total"] == "¥5.00" and changed["card"]["review"]
    assert "尚未提交" in changed["content"]
    send(confirm)
    assert len(gateway.tickets) == 1


def test_zero_inventory_and_active_rental_do_not_increment_fault_threshold(chat):
    gateway, send = chat
    for station in ("园区南门", "科技园 A 口"):
        _, tools = send(f"{station}扫码失败", fresh=True)
        assert "report_station_fault" not in tools
    assert not gateway.reports
    gateway.active = False
    _, tools = send("科技园 A 口扫码失败", fresh=True)
    assert "report_station_fault" in tools and gateway.reports == ["station-full"]


def test_follow_up_uses_site_from_previous_purpose_question(chat):
    gateway, send = chat
    send("科技园西门附近有网点吗？")
    msg, _ = send("还伞")
    assert msg["card"]["stations"][0]["name"] == "园区南门"
    assert gateway.searches[0]["lat"] == 30.29 and gateway.searches[0]["purpose"] == "return"
