from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta, timezone

import aiosqlite

from ..observability.repository import TraceRepository
from ..schemas import TurnTraceDTO


BEIJING = timezone(timedelta(hours=8))
WINDOW = "created_at >= ? AND created_at < ?"
SCENARIO = "COALESCE(scenario, 'unclassified')"


def window(days: int) -> tuple[date, tuple[str, str]]:
    today = datetime.now(BEIJING).date()
    first_day = today - timedelta(days=days - 1)
    start = datetime.combine(first_day, time.min, BEIJING).astimezone(UTC)
    end = datetime.combine(today + timedelta(days=1), time.min, BEIJING).astimezone(UTC)
    return first_day, (start.isoformat(), end.isoformat())


class AdminTraceQueries:
    def __init__(self, repository: TraceRepository) -> None:
        self.repository = repository

    async def overview(self, days: int) -> dict[str, object]:
        first_day, bounds = window(days)
        async with aiosqlite.connect(self.repository.database_path) as database:
            database.row_factory = aiosqlite.Row
            await database.execute("BEGIN")
            cursor = await database.execute(
                f"""
                SELECT
                    COUNT(*) AS total_turns,
                    COUNT(*) FILTER (WHERE status = 'completed') AS completed_turns,
                    COUNT(*) FILTER (WHERE status = 'failed') AS failed_turns,
                    COUNT(*) FILTER (WHERE status = 'cancelled') AS cancelled_turns,
                    COUNT(*) FILTER (WHERE status = 'started') AS started_turns,
                    COUNT(*) FILTER (WHERE safe_fallback = 1) AS safe_fallback_turns,
                    COALESCE(SUM(total_tokens), 0) AS total_tokens
                FROM turn_traces WHERE {WINDOW}
                """,
                bounds,
            )
            totals = dict(await cursor.fetchone())
            cursor = await database.execute(
                f"""
                WITH durations AS (
                    SELECT duration_ms,
                           ROW_NUMBER() OVER (ORDER BY duration_ms) AS rank,
                           COUNT(*) OVER () AS sample_count
                    FROM turn_traces
                    WHERE {WINDOW} AND status != 'started' AND duration_ms IS NOT NULL
                )
                SELECT duration_ms FROM durations WHERE rank = (sample_count * 95 + 99) / 100
                """,
                bounds,
            )
            p95 = await cursor.fetchone()
            # Older SQLite versions can round fractional seconds into the next day.
            # Trace timestamps are written as ISO 8601 UTC.
            cursor = await database.execute(
                f"""
                SELECT date(substr(created_at, 1, 19), '+8 hours') AS day, COUNT(*) AS total_turns,
                       COUNT(*) FILTER (WHERE status = 'failed') AS failed_turns
                FROM turn_traces WHERE {WINDOW} GROUP BY day
                """,
                bounds,
            )
            daily = {row["day"]: dict(row) for row in await cursor.fetchall()}
            cursor = await database.execute(
                f"""
                SELECT {SCENARIO} AS scenario, COUNT(*) AS total_turns
                FROM turn_traces WHERE {WINDOW}
                GROUP BY {SCENARIO} ORDER BY total_turns DESC, scenario
                """,
                bounds,
            )
            scenarios = [dict(row) for row in await cursor.fetchall()]
        finished = totals["total_turns"] - totals["started_turns"]
        all_days = [(first_day + timedelta(days=index)).isoformat() for index in range(days)]
        return {
            **totals,
            "failure_rate": totals["failed_turns"] / finished if finished else None,
            "safe_fallback_rate": totals["safe_fallback_turns"] / finished if finished else None,
            "p95_duration_ms": p95["duration_ms"] if p95 else None,
            "daily": [daily.get(day, {"day": day, "total_turns": 0, "failed_turns": 0}) for day in all_days],
            "scenarios": scenarios,
        }

    async def traces(
        self,
        *,
        days: int,
        page: int,
        limit: int,
        status: str | None,
        scenario: str | None,
        safe_fallback: bool | None,
        trace_id: str | None,
    ) -> dict[str, object]:
        _, bounds = window(days)
        conditions = [WINDOW]
        values: list[str | int] = list(bounds)
        if status is not None:
            conditions.append("status = ?")
            values.append(status)
        if scenario is not None:
            conditions.append(f"{SCENARIO} = ?")
            values.append(scenario)
        if safe_fallback is not None:
            conditions.append("safe_fallback = ?")
            values.append(int(safe_fallback))
        if trace_id:
            conditions.append("substr(id, 1, length(?)) = ?")
            values.extend((trace_id, trace_id))
        where = " AND ".join(conditions)
        async with aiosqlite.connect(self.repository.database_path) as database:
            database.row_factory = aiosqlite.Row
            await database.execute("BEGIN")
            cursor = await database.execute(f"SELECT COUNT(*) AS total FROM turn_traces WHERE {where}", values)
            total = (await cursor.fetchone())["total"]
            cursor = await database.execute(
                f"SELECT * FROM turn_traces WHERE {where} ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?",
                (*values, limit, (page - 1) * limit),
            )
            rows = await cursor.fetchall()
        return {"total": total, "page": page, "limit": limit,
                "items": [TurnTraceDTO.model_validate(dict(row)) for row in rows]}

    async def trace_owner(self, trace_id: str) -> str | None:
        async with aiosqlite.connect(self.repository.database_path) as database:
            cursor = await database.execute("SELECT user_id FROM turn_traces WHERE id = ?", (trace_id,))
            row = await cursor.fetchone()
        return row[0] if row else None
