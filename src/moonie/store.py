"""Durable Gateway state in SQLite (WAL): intents, ownership, stop, counters.

Everything that must survive a restart lives here (plan §2.3):
intents and idempotency keys, bot tickets with their modify counters,
the stop flag, and the equity at the start of each day/week (C1).
"""

import json
import sqlite3
import threading
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import Any


class IntentState(StrEnum):
    NEW = "NEW"
    BLOCKED = "BLOCKED"
    SUBMITTING = "SUBMITTING"
    ACCEPTED = "ACCEPTED"
    REJECTED = "REJECTED"
    UNKNOWN = "UNKNOWN"
    RECONCILED = "RECONCILED"


FINAL_STATES = frozenset(
    {IntentState.BLOCKED, IntentState.ACCEPTED, IntentState.REJECTED, IntentState.RECONCILED}
)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS intents (
    intent_id       TEXT PRIMARY KEY,
    idempotency_key TEXT NOT NULL UNIQUE,
    request_hash    TEXT NOT NULL,
    account_ref     TEXT NOT NULL,
    action          TEXT NOT NULL,
    symbol          TEXT NOT NULL,
    target_ticket   INTEGER NOT NULL DEFAULT 0,
    comment         TEXT NOT NULL,
    state           TEXT NOT NULL,
    reason          TEXT,
    retcode         INTEGER,
    broker_ticket   INTEGER,
    risk_amount     REAL NOT NULL DEFAULT 0,
    request_json    TEXT NOT NULL,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS intents_account_state ON intents(account_ref, state);

CREATE TABLE IF NOT EXISTS bot_tickets (
    account_ref     TEXT NOT NULL,
    ticket          INTEGER NOT NULL,
    symbol          TEXT NOT NULL,
    intent_id       TEXT NOT NULL REFERENCES intents(intent_id),
    active          INTEGER NOT NULL DEFAULT 1,
    risk_amount     REAL NOT NULL DEFAULT 0,
    modify_count    INTEGER NOT NULL DEFAULT 0,
    last_modify_at  TEXT,
    PRIMARY KEY (account_ref, ticket)
);

CREATE TABLE IF NOT EXISTS controls (
    account_ref TEXT PRIMARY KEY,
    stop_on     INTEGER NOT NULL DEFAULT 0,
    confirmed_build INTEGER,
    updated_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS period_anchors (
    account_ref  TEXT NOT NULL,
    period       TEXT NOT NULL,
    period_key   TEXT NOT NULL,
    start_equity REAL NOT NULL,
    PRIMARY KEY (account_ref, period, period_key)
);

CREATE TABLE IF NOT EXISTS events (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    at          TEXT NOT NULL,
    account_ref TEXT NOT NULL,
    intent_id   TEXT,
    kind        TEXT NOT NULL,
    detail_json TEXT NOT NULL
);
"""


@dataclass(frozen=True)
class IntentRow:
    intent_id: str
    idempotency_key: str
    request_hash: str
    account_ref: str
    action: str
    symbol: str
    target_ticket: int
    comment: str
    state: IntentState
    reason: str | None
    retcode: int | None
    broker_ticket: int | None
    risk_amount: float
    request_json: str
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class BotTicket:
    account_ref: str
    ticket: int
    symbol: str
    intent_id: str
    active: bool
    risk_amount: float
    modify_count: int
    last_modify_at: str | None


def _intent(row: sqlite3.Row) -> IntentRow:
    data = dict(row)
    data["state"] = IntentState(data["state"])
    return IntentRow(**data)


def _ticket(row: sqlite3.Row) -> BotTicket:
    data = dict(row)
    data["active"] = bool(data["active"])
    return BotTicket(**data)


class Store:
    """Thread-safe wrapper around one SQLite connection."""

    def __init__(self, path: Path | str) -> None:
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._db = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA synchronous=FULL")
        self._db.execute("PRAGMA foreign_keys=ON")
        self._db.executescript(_SCHEMA)

    def close(self) -> None:
        with self._lock:
            self._db.close()

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                yield self._db
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
            self._db.execute("COMMIT")

    def _query(self, sql: str, params: Iterable[Any] = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self._db.execute(sql, tuple(params)).fetchall()

    # --- intents -------------------------------------------------------

    def claim_intent(
        self,
        *,
        intent_id: str,
        idempotency_key: str,
        request_hash: str,
        account_ref: str,
        action: str,
        symbol: str,
        target_ticket: int,
        comment: str,
        request_json: str,
        now: datetime,
    ) -> tuple[IntentRow, bool]:
        """Insert a NEW intent, or return the existing one for this key.

        Returns (row, created). The UNIQUE key makes the claim atomic.
        """
        stamp = now.isoformat()
        with self._tx() as db:
            existing = db.execute(
                "SELECT * FROM intents WHERE idempotency_key = ?", (idempotency_key,)
            ).fetchone()
            if existing is not None:
                return _intent(existing), False
            db.execute(
                """INSERT INTO intents (intent_id, idempotency_key, request_hash, account_ref,
                       action, symbol, target_ticket, comment, state, request_json,
                       created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    intent_id,
                    idempotency_key,
                    request_hash,
                    account_ref,
                    action,
                    symbol,
                    target_ticket,
                    comment,
                    IntentState.NEW.value,
                    request_json,
                    stamp,
                    stamp,
                ),
            )
            row = db.execute("SELECT * FROM intents WHERE intent_id = ?", (intent_id,)).fetchone()
        return _intent(row), True

    def update_intent(
        self,
        intent_id: str,
        state: IntentState,
        now: datetime,
        *,
        reason: str | None = None,
        retcode: int | None = None,
        broker_ticket: int | None = None,
        risk_amount: float | None = None,
    ) -> IntentRow:
        with self._tx() as db:
            db.execute(
                """UPDATE intents SET state = ?, reason = COALESCE(?, reason),
                       retcode = COALESCE(?, retcode), broker_ticket = COALESCE(?, broker_ticket),
                       risk_amount = COALESCE(?, risk_amount), updated_at = ?
                   WHERE intent_id = ?""",
                (
                    state.value,
                    reason,
                    retcode,
                    broker_ticket,
                    risk_amount,
                    now.isoformat(),
                    intent_id,
                ),
            )
            row = db.execute("SELECT * FROM intents WHERE intent_id = ?", (intent_id,)).fetchone()
            db.execute(
                "INSERT INTO events (at, account_ref, intent_id, kind, detail_json)"
                " VALUES (?, ?, ?, ?, ?)",
                (
                    now.isoformat(),
                    row["account_ref"],
                    intent_id,
                    f"INTENT_{state.value}",
                    json.dumps({"reason": reason, "retcode": retcode, "ticket": broker_ticket}),
                ),
            )
        return _intent(row)

    def get_intent(self, intent_id: str) -> IntentRow | None:
        rows = self._query("SELECT * FROM intents WHERE intent_id = ?", (intent_id,))
        return _intent(rows[0]) if rows else None

    def intents_in_states(self, account_ref: str, states: Iterable[IntentState]) -> list[IntentRow]:
        values = [s.value for s in states]
        marks = ",".join("?" for _ in values)
        rows = self._query(
            f"SELECT * FROM intents WHERE account_ref = ? AND state IN ({marks})"
            " ORDER BY created_at",
            [account_ref, *values],
        )
        return [_intent(r) for r in rows]

    def count_market_opens(self, account_ref: str) -> int:
        """OPEN intents of kind MARKET that may have reached the broker."""
        rows = self._query(
            "SELECT request_json FROM intents WHERE account_ref = ? AND action = 'OPEN'"
            " AND state IN ('SUBMITTING', 'ACCEPTED', 'UNKNOWN', 'RECONCILED')",
            [account_ref],
        )
        return sum(1 for r in rows if json.loads(r["request_json"]).get("kind") == "MARKET")

    # --- bot tickets (ownership) ----------------------------------------

    def add_bot_ticket(
        self, account_ref: str, ticket: int, symbol: str, intent_id: str, risk_amount: float
    ) -> None:
        with self._tx() as db:
            db.execute(
                """INSERT INTO bot_tickets (account_ref, ticket, symbol, intent_id, risk_amount)
                   VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT(account_ref, ticket) DO UPDATE SET active = 1""",
                (account_ref, ticket, symbol, intent_id, risk_amount),
            )

    def bot_ticket(self, account_ref: str, ticket: int) -> BotTicket | None:
        rows = self._query(
            "SELECT * FROM bot_tickets WHERE account_ref = ? AND ticket = ?", (account_ref, ticket)
        )
        return _ticket(rows[0]) if rows else None

    def active_bot_tickets(self, account_ref: str) -> list[BotTicket]:
        rows = self._query(
            "SELECT * FROM bot_tickets WHERE account_ref = ? AND active = 1 ORDER BY ticket",
            (account_ref,),
        )
        return [_ticket(r) for r in rows]

    def deactivate_ticket(self, account_ref: str, ticket: int) -> None:
        with self._tx() as db:
            db.execute(
                "UPDATE bot_tickets SET active = 0 WHERE account_ref = ? AND ticket = ?",
                (account_ref, ticket),
            )

    def set_ticket_risk(self, account_ref: str, ticket: int, risk_amount: float) -> None:
        with self._tx() as db:
            db.execute(
                "UPDATE bot_tickets SET risk_amount = ? WHERE account_ref = ? AND ticket = ?",
                (risk_amount, account_ref, ticket),
            )

    def record_modify(self, account_ref: str, ticket: int, now: datetime) -> None:
        with self._tx() as db:
            db.execute(
                """UPDATE bot_tickets SET modify_count = modify_count + 1, last_modify_at = ?
                   WHERE account_ref = ? AND ticket = ?""",
                (now.isoformat(), account_ref, ticket),
            )

    # --- stop ------------------------------------------------------------

    def stop_on(self, account_ref: str) -> bool:
        rows = self._query("SELECT stop_on FROM controls WHERE account_ref = ?", (account_ref,))
        return bool(rows[0]["stop_on"]) if rows else False

    def set_stop(self, account_ref: str, on: bool, now: datetime) -> None:
        with self._tx() as db:
            db.execute(
                """INSERT INTO controls (account_ref, stop_on, updated_at) VALUES (?, ?, ?)
                   ON CONFLICT(account_ref) DO UPDATE SET stop_on = excluded.stop_on,
                       updated_at = excluded.updated_at""",
                (account_ref, int(on), now.isoformat()),
            )
            db.execute(
                "INSERT INTO events (at, account_ref, kind, detail_json) VALUES (?, ?, ?, ?)",
                (now.isoformat(), account_ref, "STOP_ON" if on else "STOP_OFF", "{}"),
            )

    def confirmed_build(self, account_ref: str) -> int | None:
        rows = self._query(
            "SELECT confirmed_build FROM controls WHERE account_ref = ?", (account_ref,)
        )
        return int(rows[0]["confirmed_build"]) if rows and rows[0]["confirmed_build"] else None

    def confirm_build(self, account_ref: str, build: int, now: datetime) -> None:
        """Host confirms a terminal build after smoke tests T01 and T11."""
        with self._tx() as db:
            db.execute(
                """INSERT INTO controls (account_ref, confirmed_build, updated_at) VALUES (?, ?, ?)
                   ON CONFLICT(account_ref) DO UPDATE SET
                       confirmed_build = excluded.confirmed_build,
                       updated_at = excluded.updated_at""",
                (account_ref, build, now.isoformat()),
            )
            db.execute(
                "INSERT INTO events (at, account_ref, kind, detail_json) VALUES (?, ?, ?, ?)",
                (now.isoformat(), account_ref, "BUILD_CONFIRMED", json.dumps({"build": build})),
            )

    # --- profile counters (C1) -------------------------------------------

    def period_start_equity(
        self, account_ref: str, period: str, period_key: str, current_equity: float
    ) -> float:
        """Equity at the start of the period; first call in a period records it."""
        with self._tx() as db:
            db.execute(
                """INSERT OR IGNORE INTO period_anchors
                       (account_ref, period, period_key, start_equity) VALUES (?, ?, ?, ?)""",
                (account_ref, period, period_key, current_equity),
            )
            row = db.execute(
                """SELECT start_equity FROM period_anchors
                   WHERE account_ref = ? AND period = ? AND period_key = ?""",
                (account_ref, period, period_key),
            ).fetchone()
        return float(row["start_equity"])

    # --- audit -------------------------------------------------------------

    def log_event(
        self, account_ref: str, kind: str, now: datetime, detail: dict[str, Any] | None = None
    ) -> None:
        with self._tx() as db:
            db.execute(
                "INSERT INTO events (at, account_ref, kind, detail_json) VALUES (?, ?, ?, ?)",
                (now.isoformat(), account_ref, kind, json.dumps(detail or {})),
            )

    def events(self, account_ref: str) -> list[dict[str, Any]]:
        rows = self._query(
            "SELECT at, intent_id, kind, detail_json FROM events WHERE account_ref = ? ORDER BY id",
            (account_ref,),
        )
        return [dict(r) for r in rows]
