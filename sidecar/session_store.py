"""
Session persistence — SQLite store for call sessions, transcripts, and Q&A.

Every session (start → utterances → answers → summary) is written to
{CF_DATA_DIR}/sessions.db as it happens, so a crash mid-call loses at most
the in-flight utterance. stdlib sqlite3 only — no new dependencies, nothing
leaves the machine.

Threading model: writes (start/utterance/answer/end) run on the asyncio
event-loop thread, while reads (list/get) are dispatched to worker threads via
asyncio.to_thread so a large history load never blocks the loop. Because a
sqlite3 connection is bound to its creating thread, the connection is opened
with check_same_thread=False and EVERY method serialises access through a single
Lock — so the shared connection is used safely from either thread. Writes are
single-row INSERTs/UPDATEs (micro-seconds, WAL mode) on utterance/answer
boundaries — never the per-token hot path — so the latency budget is untouched.

Failure model: persistence must NEVER break the live call path. Callers in
main.py wrap each write in try/except and log; this module raises normally.
"""

import json
import logging
import os
import sqlite3
import threading
from datetime import datetime, timezone
from typing import Any, Optional

log = logging.getLogger("cf-sidecar.store")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at  TEXT NOT NULL,
    ended_at    TEXT,
    vault_path  TEXT NOT NULL DEFAULT '',
    utterances  INTEGER NOT NULL DEFAULT 0,
    summary     TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS utterances (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id  INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    ts          TEXT NOT NULL,
    text        TEXT NOT NULL,
    is_question INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS answers (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id  INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    ts          TEXT NOT NULL,
    question    TEXT NOT NULL,
    answer      TEXT NOT NULL,
    sources     TEXT NOT NULL DEFAULT '[]'
);
CREATE INDEX IF NOT EXISTS idx_utterances_session ON utterances(session_id);
CREATE INDEX IF NOT EXISTS idx_answers_session ON answers(session_id);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class SessionStore:
    """SQLite-backed store for call-session history."""

    def __init__(self, db_path: str):
        self.db_path = db_path
        os.makedirs(os.path.dirname(db_path) or ".", exist_ok=True)
        # check_same_thread=False so the event-loop thread (writes) and worker
        # threads (reads via asyncio.to_thread) can share one connection; the
        # Lock below serialises every access to keep that safe.
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._lock = threading.Lock()
        self._conn.row_factory = sqlite3.Row
        # WAL survives process kills without corrupting; NORMAL sync is the
        # standard WAL pairing (fsync on checkpoint, not on every commit).
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=NORMAL")
        self._conn.execute("PRAGMA foreign_keys=ON")
        self._conn.executescript(_SCHEMA)
        self._conn.commit()
        log.info("Session store ready at %s", db_path)

    # ------------------------------------------------------------------
    # Writes (one tiny statement each; called on utterance/answer boundaries)
    # ------------------------------------------------------------------

    def start_session(self, vault_path: str = "") -> int:
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO sessions (started_at, vault_path) VALUES (?, ?)",
                (_now(), vault_path),
            )
            self._conn.commit()
            session_id = int(cur.lastrowid or 0)
        log.info("Session %d started in store", session_id)
        return session_id

    def add_utterance(
        self, session_id: int, text: str, is_question: bool = False
    ) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO utterances (session_id, ts, text, is_question) "
                "VALUES (?, ?, ?, ?)",
                (session_id, _now(), text, 1 if is_question else 0),
            )
            self._conn.execute(
                "UPDATE sessions SET utterances = utterances + 1 WHERE id = ?",
                (session_id,),
            )
            self._conn.commit()

    def add_answer(
        self, session_id: int, question: str, answer: str, sources: list[str]
    ) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO answers (session_id, ts, question, answer, sources) "
                "VALUES (?, ?, ?, ?, ?)",
                (session_id, _now(), question, answer, json.dumps(sources)),
            )
            self._conn.commit()

    def end_session(self, session_id: int, summary: str = "") -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE sessions SET ended_at = ?, summary = ? WHERE id = ?",
                (_now(), summary, session_id),
            )
            self._conn.commit()
        log.info("Session %d ended in store", session_id)

    # ------------------------------------------------------------------
    # Reads (for the history UI / list_sessions + get_session WS messages)
    # ------------------------------------------------------------------

    def list_sessions(self, limit: int = 20) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, started_at, ended_at, vault_path, utterances, "
                "       summary != '' AS has_summary "
                "FROM sessions ORDER BY id DESC LIMIT ?",
                (max(1, min(int(limit), 200)),),
            ).fetchall()
            return [dict(r) for r in rows]

    def get_session(self, session_id: int) -> Optional[dict[str, Any]]:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM sessions WHERE id = ?", (session_id,)
            ).fetchone()
            if row is None:
                return None
            session = dict(row)
            session["transcript"] = [
                dict(r)
                for r in self._conn.execute(
                    "SELECT ts, text, is_question FROM utterances "
                    "WHERE session_id = ? ORDER BY id",
                    (session_id,),
                ).fetchall()
            ]
            session["answers"] = [
                {**dict(r), "sources": json.loads(r["sources"] or "[]")}
                for r in self._conn.execute(
                    "SELECT ts, question, answer, sources FROM answers "
                    "WHERE session_id = ? ORDER BY id",
                    (session_id,),
                ).fetchall()
            ]
            return session

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.commit()
                self._conn.close()
            except sqlite3.Error:  # pragma: no cover - close is best-effort
                log.warning("Session store close failed", exc_info=True)
