"""Unfinished support tasks point at server-authored cards, separate from model memory."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
import json
from typing import Any

import aiosqlite

LABELS = {
    "pickup_charge": "取伞计费核查", "duplicate_payment": "扣款复核",
    "return_pending": "归还核查", "return_failure": "还伞求助", "nearby_station": "网点查询",
    "billing_dispute": "费用核对", "borrow_unavailable": "借伞排查", "return_overcharge": "费用复核",
}
LIFETIME = timedelta(hours=24)

SCHEMA = """
CREATE TABLE IF NOT EXISTS conversation_tasks (
    conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    user_id TEXT NOT NULL,
    scenario TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('waiting','paused','completed','cancelled','expired')),
    step TEXT NOT NULL,
    message_id TEXT NOT NULL REFERENCES messages(id),
    updated_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    PRIMARY KEY (conversation_id, user_id, scenario)
);
CREATE UNIQUE INDEX IF NOT EXISTS one_waiting_task ON conversation_tasks(conversation_id, user_id)
    WHERE status = 'waiting';
"""


@dataclass(frozen=True)
class PendingTask:
    scenario: str
    status: str
    step: str
    card: dict[str, Any]


@dataclass(frozen=True)
class Transition:
    scenario: str
    action: str
    user_message_id: str


def pending_step(card: dict | None) -> str | None:
    if not card or card.get("case") not in LABELS:
        return None
    if card.get("review") or card.get("outcome") == "review_available":
        return "submit"
    if card.get("kind") == "clarification":
        return card.get("step") or ("order" if card["case"] == "billing_dispute" else "station")
    return None


async def load_tasks(db: aiosqlite.Connection, conversation_id: str, user_id: str) -> list[PendingTask]:
    cursor = await db.execute(
        """SELECT t.scenario,t.status,t.step,m.card_json FROM conversation_tasks t
           JOIN messages m ON m.id=t.message_id AND m.conversation_id=t.conversation_id AND m.role='assistant'
           WHERE t.conversation_id=? AND t.user_id=? AND t.status IN ('waiting','paused') AND t.expires_at>?
           ORDER BY t.updated_at DESC, t.rowid DESC""",
        (conversation_id, user_id, datetime.now(UTC).isoformat()),
    )
    return [PendingTask(row[0], row[1], row[2], json.loads(row[3])) for row in await cursor.fetchall()]


async def save_transition(
    db: aiosqlite.Connection, conversation_id: str, user_id: str, change: Transition,
    message_id: str, card: dict | None, now: datetime,
) -> None:
    # Run inside the assistant message transaction. An older response must not replace a newer task.
    cursor = await db.execute(
        """SELECT id FROM messages WHERE conversation_id=? AND role='user' ORDER BY rowid DESC LIMIT 1""",
        (conversation_id,),
    )
    last = await cursor.fetchone()
    if not last or last[0] != change.user_message_id:
        return
    key = (conversation_id, user_id)
    stamp = now.isoformat()
    await db.execute(
        """UPDATE conversation_tasks SET status='expired' WHERE conversation_id=? AND user_id=?
           AND status IN ('waiting','paused') AND expires_at<=?""", (*key, stamp),
    )
    await db.execute(
        """UPDATE conversation_tasks SET status=?, updated_at=?
           WHERE conversation_id=? AND user_id=? AND status='waiting'""",
        ("completed" if change.action == "refine" else "paused", stamp, *key),
    )
    if change.action == "pause":
        return
    step = pending_step(card)
    if step:
        await db.execute(
            """INSERT INTO conversation_tasks
               (conversation_id,user_id,scenario,status,step,message_id,updated_at,expires_at)
               VALUES (?,?,?,'waiting',?,?,?,?)
               ON CONFLICT(conversation_id,user_id,scenario) DO UPDATE SET
               status='waiting',step=excluded.step,message_id=excluded.message_id,
               updated_at=excluded.updated_at,expires_at=excluded.expires_at""",
            (*key, card["case"], step, message_id, stamp, (now + LIFETIME).isoformat()),
        )
    elif change.action != "retry":
        status = "cancelled" if change.action == "cancel" else "completed"
        await db.execute(
            """UPDATE conversation_tasks SET status=?, updated_at=?
               WHERE conversation_id=? AND user_id=? AND scenario=? AND status='paused'""",
            (status, stamp, *key, change.scenario),
        )
