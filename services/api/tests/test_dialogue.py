import json
import sqlite3
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.application import create_app
from app.config import Settings
from app.model_gateway.fake_adapter import FakeModelGateway
from app.model_gateway.repository import ModelCallRepository
from test_customer_safety import CustomerBusiness
from test_investigation import authenticate, open_conversation, turn
from test_return_pending import ISSUE


class Business(CustomerBusiness):
    confirmed_at = None

    async def get_return_confirmation(self, user_id, order_id):
        return {"confirmed_at": self.confirmed_at, "station_id": "west" if self.confirmed_at else None}


class Understanding(FakeModelGateway):
    provider_name = "controlled"


def chat(path, business, payload=None):
    model = None
    if payload:
        model = Understanding(repository=ModelCallRepository(path), structured_payload={
            "intent": "return_pending", "confidence": 0.95, "station": None, "reported_time": None,
            "possession": None, "possession_quote": None, "purpose": None, "declines_action": False, **payload,
        })
    return TestClient(create_app(Settings(database_path=path, auth_required=True, stream_character_delay=0),
                                 business_gateway=business, model_gateway=model))


def send(client, conversation, text):
    return turn(client, conversation, text, str(uuid4()))


def test_switch_resume_reopen_and_correct_return_clues(tmp_path):
    path, business = tmp_path / "tasks.db", Business()
    with chat(path, business) as client:
        authenticate(client, "demo-user")
        cid = open_conversation(client)
        send(client, cid, ISSUE)
        prompt, _ = send(client, cid, "伞已留在伞桩")
        assert prompt["card"]["step"] == "station"
        other, trace = send(client, cid, "附近哪里有可以还伞的网点？")
        assert trace["routing"]["action"] == "switch"
        assert other["paused_tasks"] == ["归还核查"] and other["card"]["case"] == "nearby_station"
        nearby, _ = send(client, cid, "科技园 A 口")
        assert nearby["paused_tasks"] == ["归还核查"] and business.searches[-1]["purpose"] == "return"
    with chat(path, business) as client:
        authenticate(client, "demo-user")
        history = client.get(f"/api/v1/conversations/{cid}/messages").json()
        assert history[-1]["paused_tasks"] == ["归还核查"]
        no_task, _ = send(client, open_conversation(client), "继续归还核查")
        assert "没有找到" in no_task["content"]
        resumed, trace = send(client, cid, "继续刚才的问题，我半小时前在科技园 A 口还的")
        assert trace["routing"]["action"] == "resume"
        assert resumed["card"]["step"] == "submit" and "半小时前" in resumed["card"]["hint"]
        correction, trace = send(client, cid, "说错了，不是科技园 A 口，是科技园西门，时间改成18:10")
        assert trace["routing"]["action"] == "correct"
        assert "科技园西门" in correction["card"]["hint"] and "18:10" in correction["card"]["hint"]
        assert not business.tickets
        send(client, cid, "确认提交归还核查")
        [ticket] = business.tickets.values()
        assert ticket["references"]["station_id"] == "west" and "18:10" in ticket["summary"]


def test_pause_blocks_approval_resume_checks_new_receipt_and_expiry(tmp_path):
    path, business = tmp_path / "tasks.db", Business()
    business.confirmed_at = "2026-12-14T18:02:00+08:00"
    with chat(path, business) as client:
        authenticate(client, "demo-user")
        cid = open_conversation(client)
        prompt, _ = send(client, cid, ISSUE)
        assert prompt["can_pause"] and "18:02" in prompt["card"]["hint"]
        paused, _ = send(client, cid, "稍后处理")
        assert paused["paused_tasks"] == ["归还核查"] and not paused["can_pause"]
        confirm = "确认提交归还核查"
        blocked, _ = send(client, cid, confirm)
        assert "没有可提交" in blocked["content"] and not business.tickets
        business.confirmed_at = "2026-12-14T18:06:00+08:00"
        reviewed, _ = send(client, cid, "继续归还核查")
        assert "18:06" in reviewed["card"]["hint"] and not business.tickets
        with sqlite3.connect(path) as db:
            db.execute("UPDATE conversation_tasks SET expires_at='2020-01-01'")
        blocked, _ = send(client, cid, confirm)
        assert "没有可提交" in blocked["content"] and not business.tickets


def test_model_grounds_compound_answer_without_granting_consent(tmp_path):
    business = Business()
    payload = dict(station="科技园西门", reported_time="一刻钟前", possession="left", possession_quote="搁在桶里没拿走")
    with chat(tmp_path / "tasks.db", business, payload) as client:
        authenticate(client, "demo-user")
        cid = open_conversation(client)
        msg, trace = send(client, cid, "一刻钟前在科技园西门搁在桶里没拿走，表怎么还在走？")
        assert msg["card"]["step"] == "submit" and "一刻钟前" in msg["card"]["hint"]
        assert trace["routing"]["source"] == "model" and len(trace["model_spans"]) == 1
        assert set(trace["routing"]["slots"]) == {"station", "reported_time", "physical"}
        assert "科技园" not in json.dumps(trace["routing"], ensure_ascii=False) and not business.tickets
        _, confirmation = send(client, cid, "确认提交归还核查")
        assert confirmation["model_spans"] == [] and len(business.tickets) == 1


def test_rule_fills_missed_possession_without_turning_negation_into_a_fact(tmp_path):
    business = Business()
    with chat(tmp_path / "tasks.db", business, {"station": "科技园西门", "reported_time": "一刻钟前"}) as client:
        authenticate(client, "demo-user")
        cid = open_conversation(client)
        msg, _ = send(client, cid, "一刻钟前在科技园西门把伞搁在桶里，人已经走了，表怎么还在走？")
        assert msg["card"]["step"] == "submit"
        corrected, _ = send(client, cid, "记错了，我没有把伞搁在桶里。")
        assert corrected["card"]["step"] == "physical" and not business.tickets


@pytest.mark.parametrize("payload,expected", [
    ({"confidence": 0.3}, "LOW_CONFIDENCE"), ({"submit": True}, "INVALID_INTENT"),
    ({"intent": "unknown"}, "UNKNOWN_INTENT"),
])
def test_invalid_or_uncertain_model_does_not_authorize_actions(tmp_path, payload, expected):
    business = Business()
    with chat(tmp_path / "tasks.db", business, payload) as client:
        authenticate(client, "demo-user")
        msg, trace = send(client, open_conversation(client), "那个东西怎么回事？")
        assert trace["routing"]["fallback_code"] == expected
        assert not msg["card"] and not business.tickets and not business.reports


def test_semantic_borrow_requires_user_to_confirm_real_station(tmp_path):
    business = Business()
    business.active = False
    with chat(tmp_path / "tasks.db", business, dict(intent="borrow_unavailable", station="科技园 A 口")) as client:
        authenticate(client, "demo-user")
        cid = open_conversation(client)
        msg, _ = send(client, cid, "科技园 A 口这玩意儿一点动静都没，根本拿不到")
        assert msg["card"]["kind"] == "clarification" and not business.reports
        _, trace = send(client, cid, "是这个网点")
        assert business.reports == ["station-full"] and not trace["model_spans"]


def test_billing_resume_restores_offer_but_never_submits(tmp_path):
    business = Business()
    with chat(tmp_path / "tasks.db", business) as client:
        authenticate(client, "demo-user")
        cid = open_conversation(client)
        send(client, cid, "申请复核这笔费用")
        send(client, cid, "先暂停")
        offer, trace = send(client, cid, "继续费用核对")
        assert offer["card"]["review"] and "get_order_billing" in [s["name"] for s in trace["tool_spans"]]
        assert not business.tickets
        send(client, cid, "先不提交")
        _, trace = send(client, cid, "继续费用核对")
        assert trace["decision"]["outcome"] == "task_unavailable"


def test_ticket_progress_uses_current_identity_and_only_latest_card_allows_feedback(tmp_path):
    class Tickets(Business):
        sent = []

        async def my_tickets(self, user_id, ticket_id):
            assert user_id.startswith("demo-user~")
            return [dict(id="TKT-ABC123", order_id="ORDER-TEST", version=4, status="resolved",
                         customer_confirmed=False, reply="已核实", note="private", category="return_failure",
                         updated_at="2026-12-14T09:00:00+08:00")]

        async def ticket_feedback(self, user_id, ticket_id, payload):
            assert user_id.startswith("demo-user~") and ticket_id == "TKT-ABC123"
            self.sent.append(payload)
            return dict((await self.my_tickets(user_id, ticket_id))[0], customer_confirmed=True)

    business = Tickets()
    with chat(tmp_path / "ticket.db", business) as client:
        authenticate(client, "demo-user")
        cid = open_conversation(client)
        send(client, cid, "问题已解决")
        assert not business.sent
        message, trace = send(client, cid, "我的工单到哪一步了？")
        assert "private" not in str(message) and trace["tool_spans"][0]["name"] == "my_tickets"
        assert trace["decision"]["outcome"] == "ticket_lookup"
        assert message["card"]["version"] == 4
        answer, _ = send(client, cid, "问题已解决")
        assert "已确认解决" in answer["card"]["title"]
        assert business.sent == [dict(version=4, action="solved", content="")]


def test_operations_uses_separate_admin_auth_and_validates_form(tmp_path):
    class Operations(Business):
        async def admin_tickets(self):
            return [{"id": "TKT-TEST", "user_id": "private", "next_event": "receipt"}]

        async def process_ticket(self, ticket_id, payload):
            assert payload["version"] == 2 and ticket_id == "TKT-TEST"

    settings = Settings(database_path=tmp_path / "admin.db", admin_token="x" * 40, auth_required=True)
    with TestClient(create_app(settings, business_gateway=Operations())) as client:
        authenticate(client, "demo-user")
        path = "/api/v1/admin/tickets"
        assert client.get(path).status_code == 401
        client.headers["Authorization"] = "Bearer " + settings.admin_token
        assert client.get(path).json() == [{"id": "TKT-TEST", "next_event": "receipt"}]
        data = {"operator": "op", "reply": "已处理", "note": "internal", "status": "resolved", "version": 2}
        assert client.post(path + "/TKT-TEST/process", json=data).status_code == 200
        assert client.post(path + "/TKT-TEST/process", json=dict(data, reply="   ")).status_code == 422
