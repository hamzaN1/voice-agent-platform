"""SQLite storage shared by the agent, eval harness and dashboard.

One file (``data/vap.db``) in WAL mode so the agent can write while the
dashboard reads. Plain ``sqlite3``: the write volume is a few rows per turn.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS calls (
    id            TEXT PRIMARY KEY,          -- AudioSocket UUID
    caller        TEXT,
    channel       TEXT,
    asterisk_id   TEXT,
    source        TEXT DEFAULT 'phone',      -- phone | sim | fast
    started_at    REAL NOT NULL,
    ended_at      REAL,
    end_reason    TEXT,
    hangup_cause  TEXT,
    next_action   TEXT DEFAULT 'hangup',     -- what the dialplan does after AudioSocket
    transfer_to   TEXT,
    llm           TEXT,
    stt           TEXT,
    tts           TEXT,
    recording     TEXT,
    meta          TEXT DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS turns (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    call_id           TEXT NOT NULL REFERENCES calls(id),
    idx               INTEGER NOT NULL,
    user_text         TEXT,
    bot_text          TEXT,
    interrupted       INTEGER DEFAULT 0,
    user_stopped_at   REAL,      -- end of user speech (VAD stop minus VAD stop_secs)
    stt_ms            REAL,      -- end of speech -> final transcript
    llm_ttft_ms       REAL,      -- LLM request -> first token
    tts_ttfb_ms       REAL,      -- first text sent to TTS -> first audio
    ttfa_ms           REAL,      -- end of user speech -> first bot audio sent
    tool_calls        TEXT DEFAULT '[]',
    service_ttfb      TEXT DEFAULT '{}',  -- Pipecat's own per-service TTFB metrics
    created_at        REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS events (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    call_id  TEXT NOT NULL,
    ts       REAL NOT NULL,
    kind     TEXT NOT NULL,
    data     TEXT DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS transcript (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    call_id  TEXT NOT NULL,
    ts       REAL NOT NULL,
    role     TEXT NOT NULL,   -- user | assistant | tool
    text     TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS appointments (
    id         TEXT PRIMARY KEY,
    patient    TEXT NOT NULL,
    phone      TEXT NOT NULL,
    service    TEXT NOT NULL,
    starts_at  TEXT NOT NULL,   -- ISO local datetime
    status     TEXT NOT NULL DEFAULT 'booked',   -- booked | cancelled
    call_id    TEXT,
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS analytics (
    call_id     TEXT PRIMARY KEY,
    transcript  TEXT,           -- post-call transcript of the recording
    summary     TEXT,
    crm_note    TEXT,
    scorecard   TEXT,           -- JSON
    model       TEXT,
    created_at  REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_turns_call ON turns(call_id, idx);
CREATE INDEX IF NOT EXISTS idx_events_call ON events(call_id, ts);
CREATE INDEX IF NOT EXISTS idx_transcript_call ON transcript(call_id, ts);
CREATE INDEX IF NOT EXISTS idx_appt_start ON appointments(starts_at, status);
"""


class Store:
    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._local = threading.local()
        with self.conn() as c:
            c.executescript(SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        c = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA foreign_keys=ON")
        c.execute("PRAGMA busy_timeout=10000")
        return c

    @contextmanager
    def conn(self) -> Iterator[sqlite3.Connection]:
        c = getattr(self._local, "conn", None)
        if c is None:
            c = self._local.conn = self._connect()
        yield c

    # -- calls ------------------------------------------------------------
    def create_call(self, call_id: str, **fields: Any) -> None:
        fields.setdefault("started_at", time.time())
        if "meta" in fields and not isinstance(fields["meta"], str):
            fields["meta"] = json.dumps(fields["meta"])
        cols = ["id", *fields]
        with self.conn() as c:
            c.execute(
                f"INSERT OR IGNORE INTO calls ({','.join(cols)}) "
                f"VALUES ({','.join('?' * len(cols))})",
                [call_id, *fields.values()],
            )

    def update_call(self, call_id: str, **fields: Any) -> None:
        if not fields:
            return
        if "meta" in fields and not isinstance(fields["meta"], str):
            fields["meta"] = json.dumps(fields["meta"])
        sets = ",".join(f"{k}=?" for k in fields)
        with self.conn() as c:
            c.execute(f"UPDATE calls SET {sets} WHERE id=?", [*fields.values(), call_id])

    def get_call(self, call_id: str) -> dict | None:
        with self.conn() as c:
            row = c.execute("SELECT * FROM calls WHERE id=?", (call_id,)).fetchone()
        return dict(row) if row else None

    def list_calls(self, limit: int = 100, source: str | None = None) -> list[dict]:
        q = "SELECT * FROM calls"
        args: list[Any] = []
        if source:
            q += " WHERE source=?"
            args.append(source)
        q += " ORDER BY started_at DESC LIMIT ?"
        args.append(limit)
        with self.conn() as c:
            return [dict(r) for r in c.execute(q, args).fetchall()]

    # -- turns / events / transcript ----------------------------------------
    def add_turn(self, call_id: str, **fields: Any) -> None:
        for k in ("tool_calls", "service_ttfb"):
            if k in fields and not isinstance(fields[k], str):
                fields[k] = json.dumps(fields[k])
        fields.setdefault("created_at", time.time())
        cols = ["call_id", *fields]
        with self.conn() as c:
            c.execute(
                f"INSERT INTO turns ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                [call_id, *fields.values()],
            )

    def turns(self, call_id: str) -> list[dict]:
        with self.conn() as c:
            rows = c.execute("SELECT * FROM turns WHERE call_id=? ORDER BY idx", (call_id,))
            out = []
            for r in rows.fetchall():
                d = dict(r)
                d["tool_calls"] = json.loads(d["tool_calls"] or "[]")
                d["service_ttfb"] = json.loads(d["service_ttfb"] or "{}")
                out.append(d)
            return out

    def add_event(self, call_id: str, kind: str, data: dict | None = None) -> None:
        with self.conn() as c:
            c.execute(
                "INSERT INTO events (call_id, ts, kind, data) VALUES (?,?,?,?)",
                (call_id, time.time(), kind, json.dumps(data or {})),
            )

    def events(self, call_id: str) -> list[dict]:
        with self.conn() as c:
            rows = c.execute("SELECT * FROM events WHERE call_id=? ORDER BY ts", (call_id,))
            return [{**dict(r), "data": json.loads(r["data"])} for r in rows.fetchall()]

    def add_transcript(self, call_id: str, role: str, text: str) -> None:
        with self.conn() as c:
            c.execute(
                "INSERT INTO transcript (call_id, ts, role, text) VALUES (?,?,?,?)",
                (call_id, time.time(), role, text),
            )

    def transcript(self, call_id: str) -> list[dict]:
        with self.conn() as c:
            rows = c.execute("SELECT * FROM transcript WHERE call_id=? ORDER BY ts, id", (call_id,))
            return [dict(r) for r in rows.fetchall()]

    # -- analytics ---------------------------------------------------------
    def save_analytics(self, call_id: str, **fields: Any) -> None:
        if "scorecard" in fields and not isinstance(fields["scorecard"], str):
            fields["scorecard"] = json.dumps(fields["scorecard"])
        fields.setdefault("created_at", time.time())
        cols = ["call_id", *fields]
        with self.conn() as c:
            c.execute(
                f"INSERT OR REPLACE INTO analytics ({','.join(cols)}) "
                f"VALUES ({','.join('?' * len(cols))})",
                [call_id, *fields.values()],
            )

    def get_analytics(self, call_id: str) -> dict | None:
        with self.conn() as c:
            row = c.execute("SELECT * FROM analytics WHERE call_id=?", (call_id,)).fetchone()
        if not row:
            return None
        d = dict(row)
        d["scorecard"] = json.loads(d["scorecard"] or "{}")
        return d
