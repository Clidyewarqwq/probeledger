"""SQLite history: probe results plus alert/incident state."""
from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path

from .models import ProbeResult

_SCHEMA = """
CREATE TABLE IF NOT EXISTS results (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    endpoint TEXT NOT NULL,
    ts REAL NOT NULL,
    ok INTEGER NOT NULL,
    latency_ms REAL NOT NULL,
    status INTEGER,
    error TEXT NOT NULL DEFAULT '',
    checks TEXT NOT NULL DEFAULT '{}',
    detail TEXT NOT NULL DEFAULT '{}',
    maintenance INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_results_endpoint_ts ON results(endpoint, ts);
CREATE TABLE IF NOT EXISTS state (
    endpoint TEXT PRIMARY KEY,
    alerting INTEGER NOT NULL DEFAULT 0,
    consecutive_failures INTEGER NOT NULL DEFAULT 0,
    consecutive_successes INTEGER NOT NULL DEFAULT 0,
    since REAL,
    updated REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS incidents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    endpoint TEXT NOT NULL,
    opened REAL NOT NULL,
    closed REAL,
    reason TEXT NOT NULL DEFAULT ''
);
"""


class Store:
    def __init__(self, path: str | Path):
        self.path = str(path)
        self.db = sqlite3.connect(self.path)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(_SCHEMA)
        self.db.commit()

    def close(self) -> None:
        self.db.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def record(self, r: ProbeResult) -> None:
        self.db.execute(
            "INSERT INTO results(endpoint,ts,ok,latency_ms,status,error,checks,detail,maintenance)"
            " VALUES (?,?,?,?,?,?,?,?,?)",
            (r.endpoint, r.ts, int(r.ok), r.latency_ms, r.status, r.error,
             json.dumps(r.checks), json.dumps(r.detail, default=str), int(r.maintenance)))
        self.db.commit()

    def results(self, endpoint: str | None = None, since: float | None = None,
                limit: int | None = None) -> list[ProbeResult]:
        sql, args = "SELECT * FROM results WHERE 1=1", []
        if endpoint:
            sql += " AND endpoint=?"; args.append(endpoint)
        if since is not None:
            sql += " AND ts>=?"; args.append(since)
        sql += " ORDER BY ts ASC"
        if limit:
            sql = sql.replace("ORDER BY ts ASC", "ORDER BY ts DESC") + " LIMIT ?"
            args.append(limit)
        rows = self.db.execute(sql, args).fetchall()
        out = [ProbeResult(r["endpoint"], r["ts"], bool(r["ok"]), r["latency_ms"],
                           r["status"], r["error"], json.loads(r["checks"]),
                           json.loads(r["detail"]), bool(r["maintenance"]))
               for r in rows]
        return list(reversed(out)) if limit else out

    def latest(self, endpoint: str) -> ProbeResult | None:
        rows = self.results(endpoint, limit=1)
        return rows[0] if rows else None

    def endpoints_seen(self) -> list[str]:
        return [r[0] for r in self.db.execute(
            "SELECT DISTINCT endpoint FROM results ORDER BY endpoint")]

    def prune(self, older_than_days: float, now: float | None = None) -> int:
        cutoff = (time.time() if now is None else now) - older_than_days * 86400
        cur = self.db.execute("DELETE FROM results WHERE ts<?", (cutoff,))
        self.db.commit()
        return cur.rowcount

    # -- alert state -----------------------------------------------------
    def get_state(self, endpoint: str) -> dict:
        row = self.db.execute("SELECT * FROM state WHERE endpoint=?", (endpoint,)).fetchone()
        if row is None:
            return {"endpoint": endpoint, "alerting": 0, "consecutive_failures": 0,
                    "consecutive_successes": 0, "since": None}
        return dict(row)

    def set_state(self, endpoint: str, *, alerting: bool, failures: int,
                  successes: int, since: float | None) -> None:
        self.db.execute(
            "INSERT INTO state(endpoint,alerting,consecutive_failures,consecutive_successes,since,updated)"
            " VALUES (?,?,?,?,?,?) ON CONFLICT(endpoint) DO UPDATE SET alerting=excluded.alerting,"
            " consecutive_failures=excluded.consecutive_failures,"
            " consecutive_successes=excluded.consecutive_successes, since=excluded.since,"
            " updated=excluded.updated",
            (endpoint, int(alerting), failures, successes, since, time.time()))
        self.db.commit()

    def open_incident(self, endpoint: str, ts: float, reason: str) -> int:
        cur = self.db.execute(
            "INSERT INTO incidents(endpoint,opened,reason) VALUES (?,?,?)",
            (endpoint, ts, reason))
        self.db.commit()
        return int(cur.lastrowid)

    def close_incident(self, endpoint: str, ts: float) -> bool:
        cur = self.db.execute(
            "UPDATE incidents SET closed=? WHERE endpoint=? AND closed IS NULL",
            (ts, endpoint))
        self.db.commit()
        return cur.rowcount > 0

    def incidents(self, endpoint: str | None = None) -> list[dict]:
        sql, args = "SELECT * FROM incidents", []
        if endpoint:
            sql += " WHERE endpoint=?"; args.append(endpoint)
        sql += " ORDER BY opened ASC"
        return [dict(r) for r in self.db.execute(sql, args)]
