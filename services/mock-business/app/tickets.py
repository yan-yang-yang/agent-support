"""Durable mock work orders. Each change is checked against the version shown to the caller."""
from datetime import UTC, datetime
from pathlib import Path
import sqlite3
from threading import Lock
from uuid import UUID, uuid5

from .models import SupportTicket, SupportTicketCreate, TicketEvent, TicketFeedback, TicketUpdate


class TicketStore:
    def __init__(self, path: Path | None):
        self.db = sqlite3.connect(str(path) if path else ":memory:", check_same_thread=False)
        self.lock = Lock()
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS support_tickets (
                id TEXT PRIMARY KEY, user_id TEXT NOT NULL, updated TEXT NOT NULL, payload TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS tickets_owner ON support_tickets(user_id, updated DESC);
        """)

    def close(self):
        self.db.close()

    def create(self, data: SupportTicketCreate, namespace: UUID) -> SupportTicket:
        key = uuid5(namespace, data.user_id + "\n" + data.idempotency_key)
        ticket_id = f"TKT-{key.hex[:12].upper()}"
        with self.lock, self.db:
            self.db.execute("BEGIN IMMEDIATE")
            existing = self._get(ticket_id)
            if existing:
                return existing
            now = datetime.now(UTC)
            ticket = SupportTicket(
                id=ticket_id, user_id=data.user_id, category=data.category, references=data.references,
                summary=data.summary, created_at=now, status="open",
                events=[TicketEvent(at=now, status="open", operator="系统", reply="已收到申请，等待运营处理。")],
            )
            self.db.execute("INSERT INTO support_tickets VALUES (?,?,?,?)",
                            (ticket_id, data.user_id, now.isoformat(), ticket.model_dump_json()))
            return ticket

    def _get(self, ticket_id: str) -> SupportTicket | None:
        row = self.db.execute("SELECT payload FROM support_tickets WHERE id=?", (ticket_id,)).fetchone()
        return SupportTicket.model_validate_json(row[0]) if row else None

    def get(self, ticket_id: str) -> SupportTicket | None:
        with self.lock:
            return self._get(ticket_id)

    def reconciliation(self, user_id: str, order_id: str) -> dict:
        with self.lock:
            row = self.db.execute(
                """SELECT payload FROM support_tickets WHERE user_id=? AND
                   json_extract(payload,'$.references.order_id')=? AND
                   json_extract(payload,'$.reconciliation.confirmed_at') IS NOT NULL
                   ORDER BY updated DESC LIMIT 1""", (user_id, order_id),
            ).fetchone()
            return SupportTicket.model_validate_json(row[0]).reconciliation if row else {}

    def simulate(self, ticket_id: str, version: int, stage: str, replay: dict) -> SupportTicket:
        with self.lock, self.db:
            self.db.execute("BEGIN IMMEDIATE")
            ticket = self._get(ticket_id)
            if not ticket or ticket.status == "resolved" or version != len(ticket.events):
                raise ValueError
            if stage == "receipt" and not ticket.reconciliation:
                ticket.reconciliation = {k: replay[k] for k in ("station_id", "confirmed_at", "received_at")}
                happened = replay["confirmed_at"][11:16]
                received = replay["received_at"][11:16]
                reply = f"设备于 {happened} 确认归还，平台于 {received} 收到记录。订单尚未关闭，费用待核对。"
            elif stage == "settle" and ticket.reconciliation and not ticket.reconciliation.get("closed_at"):
                ticket.reconciliation = dict(replay)
                amount = sum(part["cents"] for part in replay["segments"])
                paid = replay["captured_cents"]
                intervals = "，".join(f"{p['from']}–{p['to']} ¥{p['cents']/100:.2f}" for p in replay["segments"])
                reply = f"订单在 {replay['closed_at'][11:16]} 关闭。计费明细为 {intervals}。实扣 ¥{paid/100:.2f}。"
                if amount == paid and replay["segments"][-1]["from"] == replay["confirmed_at"][11:16]:
                    reply += "归还后产生的费用可申请复核，尚未退款。"
                else:
                    reply += "费用需进一步核对。"
            else:
                raise ValueError
            event = TicketEvent(at=datetime.now(UTC), operator="模拟业务", status="processing", reply=reply)
            ticket.events.append(event)
            ticket.status = event.status
            self.db.execute("UPDATE support_tickets SET payload=?,updated=? WHERE id=?",
                            (ticket.model_dump_json(), event.at.isoformat(), ticket.id))
            return ticket

    def list_tickets(self, user_id: str | None = None, ticket_id: str | None = None) -> list[SupportTicket]:
        with self.lock:
            if user_id is None:
                rows = self.db.execute("SELECT payload FROM support_tickets ORDER BY updated DESC")
            else:
                rows = self.db.execute(
                    """SELECT payload FROM support_tickets WHERE user_id=? AND (? IS NULL OR id=?)
                       ORDER BY updated DESC LIMIT 5""", (user_id, ticket_id, ticket_id),
                )
            return [SupportTicket.model_validate_json(row[0]) for row in rows]

    def change(self, ticket_id: str, update: TicketUpdate | TicketFeedback, user_id: str | None = None) -> SupportTicket:
        with self.lock, self.db:
            self.db.execute("BEGIN IMMEDIATE")
            ticket = self._get(ticket_id)
            if not ticket or (isinstance(update, TicketFeedback) and ticket.user_id != user_id):
                raise LookupError
            if ticket.customer_confirmed or update.version != len(ticket.events):
                raise ValueError
            now = datetime.now(UTC)
            if isinstance(update, TicketUpdate):
                if not update.operator.strip() or not update.reply.strip() or ticket.status == "resolved":
                    raise ValueError
                event = TicketEvent(at=now, operator=update.operator.strip(), status=update.status,
                                    reply=update.reply.strip(), note=update.note.strip())
            elif update.action == "supplement":
                if ticket.status == "resolved" or not update.content.strip():
                    raise ValueError
                event = TicketEvent(at=now, operator="客户", status="processing", reply="客户补充：" + update.content.strip())
            else:
                if ticket.status != "resolved":
                    raise ValueError
                ticket.customer_confirmed = update.action == "solved"
                event = TicketEvent(at=now, operator="客户", status="resolved" if ticket.customer_confirmed else "processing",
                                    reply="客户已确认解决。" if ticket.customer_confirmed else "客户反馈仍有疑问，请继续核查。")
            ticket.events.append(event)
            ticket.status = event.status
            self.db.execute("UPDATE support_tickets SET payload=?,updated=? WHERE id=?",
                            (ticket.model_dump_json(), now.isoformat(), ticket_id))
            return ticket


def customer_view(ticket: SupportTicket) -> dict:
    """Only public responses leave the mock business boundary."""
    return {
        "id": ticket.id, "status": ticket.status, "category": ticket.category,
        "order_id": ticket.references.get("order_id"), "version": len(ticket.events),
        "reply": ticket.events[-2 if ticket.customer_confirmed else -1].reply,
        "customer_confirmed": ticket.customer_confirmed,
        "updated_at": ticket.events[-1].at,
    }
