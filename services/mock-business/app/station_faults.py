from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from threading import Lock
from time import time
from uuid import uuid4


REPORT_WINDOW_SECONDS = 24 * 60 * 60
UNAVAILABLE_REPORTERS = 3


class StationFaultStore:
    def __init__(self, path: Path | None) -> None:
        if path is not None:
            path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(str(path) if path else ":memory:", check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._lock = Lock()
        self._db.executescript("""
            PRAGMA journal_mode = WAL;
            PRAGMA foreign_keys = ON;
            CREATE TABLE IF NOT EXISTS station_faults (
                id TEXT PRIMARY KEY,
                station_id TEXT NOT NULL,
                status TEXT NOT NULL CHECK(status IN ('suspected', 'unavailable', 'resolved')),
                first_reported_at REAL NOT NULL,
                last_reported_at REAL NOT NULL
            );
            CREATE UNIQUE INDEX IF NOT EXISTS station_open_fault
                ON station_faults(station_id) WHERE status <> 'resolved';
            CREATE TABLE IF NOT EXISTS station_fault_reports (
                fault_id TEXT NOT NULL REFERENCES station_faults(id),
                station_id TEXT NOT NULL,
                reporter TEXT NOT NULL,
                request_id TEXT NOT NULL,
                reported_at REAL NOT NULL,
                PRIMARY KEY (station_id, reporter, request_id)
            );
            CREATE INDEX IF NOT EXISTS station_recent_fault_reports
                ON station_fault_reports(fault_id, reported_at, reporter);
        """)

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def report(self, station_id: str, reporter: str, request_id: str) -> dict:
        with self._lock, self._db:
            self._db.execute("BEGIN IMMEDIATE")
            now = time()
            replay = self._db.execute(
                "SELECT fault_id FROM station_fault_reports WHERE station_id = ? AND reporter = ? AND request_id = ?",
                (station_id, reporter, request_id),
            ).fetchone()
            if replay:
                return self._get(replay["fault_id"], now)

            current = self._db.execute(
                "SELECT id FROM station_faults WHERE station_id = ? AND status <> 'resolved'", (station_id,),
            ).fetchone()
            fault_id = current["id"] if current else str(uuid4())
            if current is None:
                self._db.execute(
                    "INSERT INTO station_faults VALUES (?, ?, 'suspected', ?, ?)", (fault_id, station_id, now, now),
                )
            self._db.execute(
                "INSERT INTO station_fault_reports VALUES (?, ?, ?, ?, ?)",
                (fault_id, station_id, reporter, request_id, now),
            )
            self._db.execute("""
                UPDATE station_faults SET last_reported_at = ?, status = CASE WHEN
                    status = 'unavailable' OR (
                        SELECT COUNT(DISTINCT reporter) FROM station_fault_reports
                        WHERE fault_id = ? AND reported_at >= ?
                    ) >= ? THEN 'unavailable' ELSE 'suspected' END
                WHERE id = ?
                """, (now, fault_id, now - REPORT_WINDOW_SECONDS, UNAVAILABLE_REPORTERS, fault_id),
            )
            return self._get(fault_id, now)

    def open_statuses(self) -> dict[str, str]:
        with self._lock:
            return dict(self._db.execute("SELECT station_id, status FROM station_faults WHERE status <> 'resolved'"))

    def open_faults(self) -> list[dict]:
        with self._lock:
            now = time()
            return self._select("status <> 'resolved' ORDER BY status = 'unavailable' DESC, last_reported_at DESC", (), now)

    def resolve(self, fault_id: str) -> dict:
        with self._lock, self._db:
            self._db.execute("BEGIN IMMEDIATE")
            self._db.execute("UPDATE station_faults SET status = 'resolved' WHERE id = ?", (fault_id,))
            return self._get(fault_id, time())

    def _get(self, fault_id: str, now: float) -> dict:
        items = self._select("id = ?", (fault_id,), now)
        if not items:
            raise LookupError("Station fault not found")
        return items[0]

    def _select(self, where: str, values: tuple, now: float) -> list[dict]:
        # The WHERE fragments are fixed SQL chosen by the callers above.
        rows = self._db.execute(f"""
            SELECT station_faults.*, (
                SELECT COUNT(DISTINCT reporter) FROM station_fault_reports
                WHERE fault_id = station_faults.id AND reported_at >= ?
            ) AS reporter_count
            FROM station_faults WHERE {where}
            """, (now - REPORT_WINDOW_SECONDS, *values),
        ).fetchall()
        return [
            {
                **row,
                "first_reported_at": datetime.fromtimestamp(row["first_reported_at"], UTC),
                "last_reported_at": datetime.fromtimestamp(row["last_reported_at"], UTC),
            }
            for row in rows
        ]
