from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Literal
from uuid import uuid4

import aiosqlite
from pydantic import BaseModel, computed_field

from .types import EvalCaseResult, EvalReport


class EvalRunSummary(BaseModel):
    id: str
    suite: str
    created_at: datetime
    total: int
    passed: int
    mode: Literal["agent", "full_reply"] = "agent"
    model_provider: str | None = None
    model: str | None = None

    @computed_field
    @property
    def pass_rate(self) -> float | None:
        return round(self.passed / self.total, 4) if self.total else None


class EvalRun(EvalRunSummary):
    results: list[EvalCaseResult]


class EvalHistory:
    def __init__(self, path: Path) -> None:
        self.path = path

    async def initialize(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        async with aiosqlite.connect(self.path) as database:
            await database.execute(
                """CREATE TABLE IF NOT EXISTS eval_runs (
                    id TEXT PRIMARY KEY,
                    suite TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    total INTEGER NOT NULL,
                    passed INTEGER NOT NULL,
                    pass_rate REAL NOT NULL,
                    report_json TEXT NOT NULL
                )"""
            )
            await database.execute("CREATE INDEX IF NOT EXISTS idx_eval_runs_created ON eval_runs(created_at DESC, id DESC)")
            await database.commit()

    async def save(self, suite: str, report: EvalReport) -> str:
        await self.initialize()
        run_id = str(uuid4())
        async with aiosqlite.connect(self.path) as database:
            await database.execute(
                """INSERT INTO eval_runs (id, suite, created_at, total, passed, pass_rate, report_json)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (run_id, suite, datetime.now(UTC).isoformat(), report.total, report.passed,
                 report.pass_rate, report.model_dump_json()),
            )
            await database.commit()
        return run_id

    async def list_runs(self, limit: int) -> list[EvalRunSummary]:
        async with aiosqlite.connect(self.path) as database:
            database.row_factory = aiosqlite.Row
            cursor = await database.execute(
                """SELECT id, suite, created_at, total, passed,
                          COALESCE(json_extract(report_json, '$.mode'), 'agent') AS mode,
                          json_extract(report_json, '$.model_provider') AS model_provider,
                          json_extract(report_json, '$.model') AS model
                   FROM eval_runs ORDER BY created_at DESC, id DESC LIMIT ?""",
                (limit,),
            )
            return [EvalRunSummary.model_validate(dict(row)) for row in await cursor.fetchall()]

    async def get_run(self, run_id: str) -> EvalRun | None:
        async with aiosqlite.connect(self.path) as database:
            database.row_factory = aiosqlite.Row
            cursor = await database.execute("SELECT * FROM eval_runs WHERE id = ?", (run_id,))
            row = await cursor.fetchone()
        if row is None:
            return None
        record = dict(row)
        report = EvalReport.model_validate_json(record.pop("report_json"))
        return EvalRun(
            **record,
            results=report.results,
            mode=report.mode,
            model_provider=report.model_provider,
            model=report.model,
        )
