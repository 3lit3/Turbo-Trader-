"""SQLite persistence: signals, audit trail, settings and backtest runs.

Approval is a single guarded transition (``PROPOSED -> EXECUTING``) executed
inside ``BEGIN IMMEDIATE``, so the dashboard and Telegram can never both
execute the same signal. Risk capacity is checked and the proposal inserted in
the same transaction.
"""
from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator

ACTIVE_STATUSES = ("PROPOSED", "APPROVED", "EXECUTING", "OPEN")
CONCURRENT_STATUSES = ("APPROVED", "EXECUTING", "OPEN")


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat()


SCHEMA = """
CREATE TABLE IF NOT EXISTS signals (
    id TEXT PRIMARY KEY,
    symbol TEXT NOT NULL,
    direction TEXT NOT NULL,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    entry REAL NOT NULL,
    sl REAL NOT NULL,
    tp REAL NOT NULL,
    volume REAL NOT NULL,
    risk_money REAL NOT NULL,
    rr REAL NOT NULL,
    dedupe_key TEXT,
    payload TEXT NOT NULL,
    actor TEXT,
    error TEXT,
    ticket INTEGER,
    pnl REAL,
    close_price REAL,
    closed_at TEXT,
    close_reason TEXT
);
CREATE INDEX IF NOT EXISTS idx_signals_status ON signals(status);
CREATE INDEX IF NOT EXISTS idx_signals_symbol ON signals(symbol);
CREATE INDEX IF NOT EXISTS idx_signals_ticket ON signals(ticket);

CREATE TABLE IF NOT EXISTS audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    event TEXT NOT NULL,
    signal_id TEXT,
    actor TEXT,
    detail TEXT
);
CREATE INDEX IF NOT EXISTS idx_audit_ts ON audit(ts);

CREATE TABLE IF NOT EXISTS kv (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS backtests (
    id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    params TEXT NOT NULL,
    summary TEXT NOT NULL,
    trades TEXT NOT NULL
);
"""


class Database:
    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(
            str(self.path), check_same_thread=False, isolation_level=None, timeout=10
        )
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA synchronous=NORMAL")
            self._conn.execute("PRAGMA foreign_keys=ON")
            self._conn.execute("PRAGMA busy_timeout=5000")
            self._conn.executescript(SCHEMA)
            self._migrate()

    def _migrate(self) -> None:
        cols = {r["name"] for r in self._conn.execute("PRAGMA table_info(signals)")}
        if "dedupe_key" not in cols:
            self._conn.execute("ALTER TABLE signals ADD COLUMN dedupe_key TEXT")
        if "opened_at" not in cols:
            # Additive migration: older rows keep NULL rather than a guessed time.
            self._conn.execute("ALTER TABLE signals ADD COLUMN opened_at TEXT")
        self._conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_signals_dedupe ON signals(dedupe_key)"
        )

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # ------------------------------------------------------------------
    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                yield self._conn
            except Exception:
                self._conn.execute("ROLLBACK")
                raise
            else:
                self._conn.execute("COMMIT")

    def _fetchall(self, sql: str, args: tuple = ()) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(sql, args).fetchall()
        return [dict(r) for r in rows]

    def _fetchone(self, sql: str, args: tuple = ()) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(sql, args).fetchone()
        return dict(row) if row else None

    # ------------------------------------------------------------------
    # Audit
    # ------------------------------------------------------------------
    def audit(self, event: str, signal_id: str | None = None, actor: str = "system",
              detail: Any = None) -> None:
        payload = json.dumps(detail, default=str) if detail is not None else None
        with self._lock:
            self._conn.execute(
                "INSERT INTO audit(ts, event, signal_id, actor, detail) VALUES (?,?,?,?,?)",
                (iso(now_utc()), event, signal_id, actor, payload),
            )

    def list_audit(self, limit: int = 200) -> list[dict[str, Any]]:
        rows = self._fetchall("SELECT * FROM audit ORDER BY id DESC LIMIT ?", (limit,))
        for row in rows:
            try:
                row["detail"] = json.loads(row["detail"]) if row["detail"] else None
            except json.JSONDecodeError:
                pass
        return rows

    # ------------------------------------------------------------------
    # Signals
    # ------------------------------------------------------------------
    def create_proposal(
        self,
        proposal: dict[str, Any],
        *,
        equity: float,
        max_aggregate_risk_pct: float,
        max_concurrent_trades: int,
        max_per_symbol: int,
    ) -> tuple[bool, str]:
        """Atomically check exposure and reserve risk for a new proposal."""
        now = now_utc()
        budget = equity * max_aggregate_risk_pct / 100.0
        placeholders = ",".join("?" for _ in ACTIVE_STATUSES)
        conc = ",".join("?" for _ in CONCURRENT_STATUSES)

        with self.tx() as conn:
            current_risk = conn.execute(
                f"SELECT COALESCE(SUM(risk_money),0) FROM signals WHERE status IN ({placeholders})",
                ACTIVE_STATUSES,
            ).fetchone()[0]
            open_count = conn.execute(
                f"SELECT COUNT(*) FROM signals WHERE status IN ({conc})", CONCURRENT_STATUSES
            ).fetchone()[0]
            symbol_count = conn.execute(
                f"SELECT COUNT(*) FROM signals WHERE symbol=? AND status IN ({placeholders})",
                (proposal["symbol"], *ACTIVE_STATUSES),
            ).fetchone()[0]

            if symbol_count >= max_per_symbol:
                return False, f"per-symbol limit reached ({max_per_symbol})"
            if open_count >= max_concurrent_trades:
                return False, f"concurrent trade limit reached ({max_concurrent_trades})"
            if current_risk + proposal["risk_money"] > budget + 1e-6:
                return False, (f"aggregate risk would be "
                               f"{current_risk + proposal['risk_money']:.2f} > {budget:.2f}")

            try:
                conn.execute(
                    """INSERT INTO signals
                       (id, symbol, direction, status, created_at, updated_at, expires_at,
                        entry, sl, tp, volume, risk_money, rr, dedupe_key, payload)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        proposal["id"], proposal["symbol"], proposal["direction"],
                        "PROPOSED", iso(now), iso(now), proposal["expires_at"],
                        proposal["entry"], proposal["stop_loss"], proposal["take_profit"],
                        proposal["volume"], proposal["risk_money"], proposal["rr"],
                        proposal.get("dedupe_key"),
                        json.dumps(proposal, default=str),
                    ),
                )
            except sqlite3.IntegrityError:
                return False, "duplicate signal for this order block"
        return True, ""

    def get(self, signal_id: str) -> dict[str, Any] | None:
        row = self._fetchone("SELECT * FROM signals WHERE id=?", (signal_id,))
        return self._decode(row)

    def list_signals(self, status: str | None = None, limit: int = 200) -> list[dict[str, Any]]:
        if status:
            rows = self._fetchall(
                "SELECT * FROM signals WHERE status=? ORDER BY created_at DESC LIMIT ?",
                (status, limit),
            )
        else:
            rows = self._fetchall("SELECT * FROM signals ORDER BY created_at DESC LIMIT ?", (limit,))
        return [self._decode(r) for r in rows]

    def open_signals(self) -> list[dict[str, Any]]:
        rows = self._fetchall("SELECT * FROM signals WHERE status='OPEN' ORDER BY created_at")
        return [self._decode(r) for r in rows]

    def find_by_ticket(self, ticket: int) -> dict[str, Any] | None:
        return self._decode(self._fetchone("SELECT * FROM signals WHERE ticket=?", (ticket,)))

    def find_by_dedupe(self, dedupe_key: str | None) -> dict[str, Any] | None:
        if not dedupe_key:
            return None
        return self._decode(
            self._fetchone("SELECT * FROM signals WHERE dedupe_key=?", (dedupe_key,)))

    def claim_for_execution(self, signal_id: str, actor: str) -> dict[str, Any] | None:
        """Atomically move PROPOSED -> EXECUTING. Returns the decoded row or None."""
        now = iso(now_utc())
        with self.tx() as conn:
            row = conn.execute("SELECT * FROM signals WHERE id=?", (signal_id,)).fetchone()
            if row is None or row["status"] != "PROPOSED":
                return None
            cur = conn.execute(
                "UPDATE signals SET status='EXECUTING', actor=?, updated_at=? "
                "WHERE id=? AND status='PROPOSED'",
                (actor, now, signal_id),
            )
            if cur.rowcount != 1:
                return None
            row = conn.execute("SELECT * FROM signals WHERE id=?", (signal_id,)).fetchone()
        return self._decode(dict(row)) if row else None

    def transition(self, signal_id: str, from_status: str, to_status: str, actor: str = "system",
                   **fields: Any) -> bool:
        sets = ["status=?", "updated_at=?", "actor=?"]
        args: list[Any] = [to_status, iso(now_utc()), actor]
        for key, value in fields.items():
            sets.append(f"{key}=?")
            args.append(value)
        args.extend([signal_id, from_status])
        with self._tx_execute(
            f"UPDATE signals SET {', '.join(sets)} WHERE id=? AND status=?", tuple(args)
        ) as cur:
            return cur.rowcount == 1

    @contextmanager
    def _tx_execute(self, sql: str, args: tuple):
        with self.tx() as conn:
            yield conn.execute(sql, args)

    def update_execution(self, signal_id: str, *, entry: float, sl: float, tp: float,
                         volume: float, risk_money: float, rr: float,
                         ticket: int | None = None, error: str | None = None) -> None:
        with self.tx() as conn:
            row = conn.execute("SELECT payload FROM signals WHERE id=?", (signal_id,)).fetchone()
            payload = json.loads(row["payload"]) if row else {}
            payload.update({
                "entry": entry, "stop_loss": sl, "take_profit": tp, "volume": volume,
                "risk_money": round(risk_money, 2), "rr": round(rr, 2),
            })
            conn.execute(
                """UPDATE signals SET entry=?, sl=?, tp=?, volume=?, risk_money=?, rr=?,
                   ticket=?, error=?, payload=?, updated_at=? WHERE id=?""",
                (entry, sl, tp, volume, risk_money, rr, ticket, error,
                 json.dumps(payload, default=str), iso(now_utc()), signal_id),
            )

    def merge_payload(self, signal_id: str, updates: dict[str, Any]) -> None:
        """Merge runtime metadata into a signal's stored payload."""
        with self.tx() as conn:
            row = conn.execute("SELECT payload FROM signals WHERE id=?", (signal_id,)).fetchone()
            if row is None:
                return
            payload = json.loads(row["payload"]) if row["payload"] else {}
            payload.update(updates)
            conn.execute(
                "UPDATE signals SET payload=?, updated_at=? WHERE id=?",
                (json.dumps(payload, default=str), iso(now_utc()), signal_id),
            )

    def mark_open(self, signal_id: str, *, entry: float, sl: float, tp: float, volume: float,
                  risk_money: float, rr: float, ticket: int | None) -> None:
        now = iso(now_utc())
        with self.tx() as conn:
            conn.execute(
                """UPDATE signals SET status='OPEN', entry=?, sl=?, tp=?, volume=?,
                   risk_money=?, rr=?, ticket=?, opened_at=?, updated_at=?
                   WHERE id=? AND status='EXECUTING'""",
                (entry, sl, tp, volume, risk_money, rr, ticket, now, now, signal_id),
            )

    def close_signal(self, signal_id: str, *, pnl: float, close_price: float,
                     reason: str) -> None:
        with self.tx() as conn:
            conn.execute(
                """UPDATE signals SET status='CLOSED', pnl=?, close_price=?, close_reason=?,
                   closed_at=?, updated_at=? WHERE id=?""",
                (pnl, close_price, reason, iso(now_utc()), iso(now_utc()), signal_id),
            )

    def expire_stale(self) -> list[str]:
        now = iso(now_utc())
        with self.tx() as conn:
            rows = conn.execute(
                "SELECT id FROM signals WHERE status='PROPOSED' AND expires_at < ?", (now,)
            ).fetchall()
            ids = [r[0] for r in rows]
            if ids:
                conn.executemany(
                    "UPDATE signals SET status='EXPIRED', updated_at=?, close_reason='expired' "
                    "WHERE id=? AND status='PROPOSED'",
                    [(now, sid) for sid in ids],
                )
        return ids

    def aggregate_risk(self, exclude_id: str | None = None) -> float:
        placeholders = ",".join("?" for _ in ACTIVE_STATUSES)
        sql = f"SELECT COALESCE(SUM(risk_money),0) AS total FROM signals WHERE status IN ({placeholders})"
        args: list[Any] = list(ACTIVE_STATUSES)
        if exclude_id:
            sql += " AND id<>?"
            args.append(exclude_id)
        row = self._fetchone(sql, tuple(args))
        return float(row["total"]) if row else 0.0

    def counts(self) -> dict[str, int]:
        rows = self._fetchall("SELECT status, COUNT(*) c FROM signals GROUP BY status")
        return {r["status"]: r["c"] for r in rows}

    def count_concurrent(self, exclude_id: str | None = None) -> int:
        placeholders = ",".join("?" for _ in CONCURRENT_STATUSES)
        sql = f"SELECT COUNT(*) c FROM signals WHERE status IN ({placeholders})"
        args: list[Any] = list(CONCURRENT_STATUSES)
        if exclude_id:
            sql += " AND id<>?"
            args.append(exclude_id)
        row = self._fetchone(sql, tuple(args))
        return int(row["c"]) if row else 0

    def count_active_symbol(self, symbol: str, exclude_id: str | None = None) -> int:
        placeholders = ",".join("?" for _ in ACTIVE_STATUSES)
        sql = f"SELECT COUNT(*) c FROM signals WHERE symbol=? AND status IN ({placeholders})"
        args: list[Any] = [symbol, *ACTIVE_STATUSES]
        if exclude_id:
            sql += " AND id<>?"
            args.append(exclude_id)
        row = self._fetchone(sql, tuple(args))
        return int(row["c"]) if row else 0

    def pending_count(self) -> int:
        row = self._fetchone("SELECT COUNT(*) c FROM signals WHERE status='PROPOSED'")
        return int(row["c"]) if row else 0

    def closed_since(self, hours: int = 24) -> list[dict[str, Any]]:
        since = iso(now_utc() - timedelta(hours=hours))
        rows = self._fetchall(
            "SELECT * FROM signals WHERE status='CLOSED' AND closed_at >= ? ORDER BY closed_at",
            (since,),
        )
        return [self._decode(r) for r in rows]

    # ------------------------------------------------------------------
    # Settings / backtests
    # ------------------------------------------------------------------
    def get_settings(self) -> dict[str, Any]:
        row = self._fetchone("SELECT value FROM kv WHERE key='runtime'")
        if not row:
            return {}
        try:
            return json.loads(row["value"])
        except json.JSONDecodeError:
            return {}

    def save_settings(self, values: dict[str, Any]) -> None:
        with self.tx() as conn:
            conn.execute(
                "INSERT INTO kv(key, value, updated_at) VALUES ('runtime', ?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
                (json.dumps(values, default=str), iso(now_utc())),
            )

    def save_backtest(self, run_id: str, params: dict[str, Any], summary: dict[str, Any],
                      trades: list[dict[str, Any]]) -> None:
        with self.tx() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO backtests(id, created_at, params, summary, trades) "
                "VALUES (?,?,?,?,?)",
                (run_id, iso(now_utc()), json.dumps(params, default=str),
                 json.dumps(summary, default=str), json.dumps(trades, default=str)),
            )

    def list_backtests(self, limit: int = 20) -> list[dict[str, Any]]:
        rows = self._fetchall(
            "SELECT id, created_at, params, summary FROM backtests ORDER BY created_at DESC LIMIT ?",
            (limit,),
        )
        return [self._decode_json_fields(r) for r in rows]

    def get_backtest(self, run_id: str) -> dict[str, Any] | None:
        row = self._fetchone("SELECT * FROM backtests WHERE id=?", (run_id,))
        return self._decode_json_fields(row) if row else None

    # ------------------------------------------------------------------
    @staticmethod
    def _decode(row: dict[str, Any] | None) -> dict[str, Any] | None:
        if row is None:
            return None
        if isinstance(row.get("payload"), str):
            try:
                row["payload"] = json.loads(row["payload"])
            except json.JSONDecodeError:
                row["payload"] = {}
        return row

    @staticmethod
    def _decode_json_fields(row: dict[str, Any]) -> dict[str, Any]:
        for key in ("params", "summary", "trades"):
            if isinstance(row.get(key), str):
                try:
                    row[key] = json.loads(row[key])
                except json.JSONDecodeError:
                    row[key] = None
        return row


def make_expiry(minutes: int) -> str:
    return iso(now_utc() + timedelta(minutes=minutes))
