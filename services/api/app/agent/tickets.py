"""A status query is read-only. Feedback requires the latest server-issued ticket and version."""
import re

from .clarification import clarification_card
from .state import AgentState, PlannedTool


TICKET_ID = re.compile(r"\bTKT-[A-Z0-9]{5,32}(?![A-Z0-9])", re.I | re.ASCII)
QUERY = re.compile(r"(?:工单|申请|复核|核查).{0,12}(?:进度|状态|到哪|结果|处理了|处理完|怎么样|有消息|好了吗)"
                   r"|(?:查看|查询|查下|查一下|我的|最近的).{0,4}工单")
FEEDBACK = {"问题已解决": "solved", "仍未解决": "reopen"}
STATUS = {"open": "待处理", "processing": "核查中", "needs_info": "待补充", "resolved": "已处理"}


def about_ticket(text: str, previous: dict) -> bool:
    return bool(QUERY.search(text) or TICKET_ID.search(text) or (
        previous.get("case") == "ticket_progress" and (
            text in FEEDBACK or text.startswith(("补充说明：", "补充说明:", "补充：", "补充:"))
        )
    ))


def ticket_tool(state: AgentState) -> PlannedTool | None:
    if state["executed_tools"]:
        return None
    text = state["user_message"].strip()
    previous = state.get("previous_card") or {}
    match = TICKET_ID.search(text)
    if (previous.get("case") == "ticket_progress" and previous.get("ticketId")
            and (not match or match[0].upper() == previous["ticketId"])):
        action = FEEDBACK.get(text) if any(o.get("reply") == text for o in previous.get("options", [])) else None
        supplement = re.fullmatch(r"补充(?:说明)?[：:](.+)", text, re.S)
        if action or supplement:
            return {"name": "ticket_feedback", "arguments": {
                "ticket_id": previous["ticketId"], "version": previous["version"],
                "action": action or "supplement", "content": supplement[1].strip() if supplement else "",
            }}
    return {"name": "my_tickets", "arguments": {"ticket_id": match[0].upper() if match else None}}


def ticket_reply(state: AgentState) -> tuple[str, dict | None]:
    tickets = state["tool_results"][-1]["data"]
    if not tickets:
        return "当前账号下没有找到对应工单，请核对工单号。", None
    if len(tickets) > 1:
        prompt = "您想查看哪一笔工单？"
        options = [{"label": f"{row['id']} · {STATUS[row['status']]}", "reply": f"查看工单 {row['id']}",
                    "detail": row.get("order_id") or ""} for row in tickets]
        return prompt, clarification_card("ticket_progress", "最近工单", prompt, [], options)

    ticket = tickets[0]
    status = "客户已确认解决" if ticket["customer_confirmed"] else STATUS[ticket["status"]]
    options = []
    hint = ticket["id"]
    if ticket.get("order_id"):
        hint += f" · 订单 {ticket['order_id']}"
    if ticket["status"] != "resolved":
        hint += "。如需补充，请发送「补充说明：具体情况」。"
    elif not ticket["customer_confirmed"]:
        options = [{"label": label, "reply": label} for label in FEEDBACK]
    card = clarification_card("ticket_progress", f"工单 · {status}", ticket["reply"], [], options, hint=hint)
    card.update(ticketId=ticket["id"], version=ticket["version"], orderId=ticket.get("order_id"))
    return f"{status}。{ticket['reply']}", card
