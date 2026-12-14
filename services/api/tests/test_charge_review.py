import pytest

from app.agent.investigation_evidence import BillingWindow, Payments
from app.agent.investigation_verdict import _duplicate_payment
from test_dialogue import Business, chat, send
from test_investigation import DemoBusiness, authenticate, open_conversation


class ChargeBusiness(Business, DemoBusiness):
    changed = False

    def __init__(self):
        Business.__init__(self)
        self.reads = []

    async def get_pickup_result(self, user_id, order_id):
        assert user_id.startswith("demo-user~") and order_id == "ORDER-TEST"
        return dict(order_id=order_id, unlock="succeeded", pickup="taken" if self.changed else "unknown")

    async def get_support_demo_evidence(self, user_id, subject_id, evidence):
        result = await super().get_support_demo_evidence(user_id, subject_id, evidence)
        if self.changed and evidence == "payment_ledger":
            result["entries"][1]["status"] = "captured"
        return result


@pytest.mark.parametrize("question", ["伞没弹出来，钱却在扣", "没拿到伞怎么就开始计费了"])
def test_pickup_confirm_refresh_and_version_guard(tmp_path, question):
    business = ChargeBusiness()
    with chat(tmp_path / "charge.db", business) as client:
        authenticate(client, "demo-user")
        cid = open_conversation(client)
        pending, trace = send(client, cid, question)
        assert trace["trace"]["scenario"] == "pickup_charge"
        assert [s["name"] for s in trace["tool_spans"]] == [
            "get_active_rental", "list_recent_orders", "get_pickup_result", "get_order_billing"]
        assert "暂时无法确认" in pending["card"]["hint"] and "别重复扫码" in pending["card"]["hint"]
        assert "开锁记录" in pending["card"]["hint"] and not business.reports
        offer, _ = send(client, cid, pending["card"]["options"][0]["reply"])
        assert offer["card"]["step"] == "submit" and not business.tickets
        confirm = offer["card"]["options"][0]["reply"]
        business.changed = True
        updated, _ = send(client, cid, confirm)
        assert "记录已变化" in updated["card"]["hint"] and not business.tickets
        submitted, _ = send(client, cid, confirm)
        assert submitted["card"]["ticketId"] and len(business.tickets) == 1 and not business.reports
        assert next(iter(business.tickets.values()))["references"]["order_id"] == "ORDER-TEST"


def test_pickup_followup_links_both_messages_and_retires_borrow_question(tmp_path):
    business = ChargeBusiness()
    with chat(tmp_path / "charge.db", business) as client:
        authenticate(client, "demo-user")
        cid = open_conversation(client)
        send(client, cid, "伞没弹出来")
        result, trace = send(client, cid, "钱怎么还在扣")
        assert trace["routing"]["action"] == "refine"
        assert result["card"]["case"] == "pickup_charge" and not result["paused_tasks"]
        assert not business.reports and not business.tickets


def test_pickup_no_wrong_order_or_replay(tmp_path):
    business = ChargeBusiness()
    with chat(tmp_path / "charge.db", business) as client:
        authenticate(client, "demo-user")
        cid = open_conversation(client)
        msg, trace = send(client, cid, "ORDER-FOREIGN 没拿到伞怎么就开始计费了")
        assert msg["card"]["step"] == "order"
        assert "get_pickup_result" not in [s["name"] for s in trace["tool_spans"]]
        send(client, cid, "确认提交取伞核查")
        assert not business.reports and not business.tickets


def test_recheck_disputed_payment_without_losing_order_or_using_old_authorization(tmp_path):
    business = ChargeBusiness()
    with chat(tmp_path / "charge.db", business) as client:
        authenticate(client, "demo-duplicate-payment-user")
        cid = open_conversation(client)
        msg, _ = send(client, cid, "这笔订单怎么显示扣了两次？")
        assert "已撤销" in msg["content"]
        offer, trace = send(client, cid, "我确定两笔都扣了，帮我复核")
        assert {s["name"] for s in trace["tool_spans"]} == {
            "get_support_demo_context", "get_billing_window", "get_payment_ledger"}
        assert "已撤销" in offer["card"]["hint"] and offer["card"]["orderId"] == "DEMO-PAY-001"
        confirm = offer["card"]["options"][0]["reply"]
        send(client, open_conversation(client), confirm)
        send(client, cid, "稍后处理")
        resumed, _ = send(client, cid, "继续扣款复核")
        assert resumed["card"]["step"] == "submit" and not business.tickets
        business.changed = True
        new, _ = send(client, cid, confirm)
        assert "记录已变化" in new["card"]["hint"] and "¥6.00" in new["card"]["hint"] and not business.tickets
        submitted, _ = send(client, cid, confirm)
        repeated, _ = send(client, cid, confirm)
        assert submitted["card"]["ticketId"] == repeated["card"]["ticketId"] and len(business.tickets) == 1
        assert next(iter(business.tickets.values()))["references"]["order_id"] == "DEMO-PAY-001"


@pytest.mark.parametrize("status,label", [("pending", "处理中"), ("authorized", "预授权中"), ("refunded", "已退款")])
def test_payment_states_are_not_a_second_completed_charge(status, label):
    verdict = _duplicate_payment({
        "billing_window": BillingWindow(total_cents=300, segments=[]),
        "payment_ledger": Payments(entries=[dict(status="captured", amount_cents=300), dict(status=status, amount_cents=300)]),
    })
    assert label in verdict.reply and verdict.outcome == "resolved"
