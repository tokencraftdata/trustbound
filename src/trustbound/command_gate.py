"""Durable admission gate for actuator commands issued by an autonomous controller.

The robotics instance of the discipline: a planner (the agent) can only ask for
approved commands to be sent; the gate journals every command before granting
it, fences admission when the planner is halted, claims a command durably
before sending it, and declares closure only after the executor's telemetry
shows every journaled command executed or flushed for good.

The executor contract is a premise (A4): a command identity has at most one
effect; once the executor reports a command executed or flushed, that outcome
is final, and a flush also refuses any later delivery of that identity. A flush
request is not discharge; only the executor's report of the outcome is.
SQLite durability assumes honest stable storage. Not a flight-qualified system.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Protocol

TERMINAL = ("executed", "flushed")


class Executor(Protocol):
    """Trusted executor interface (an actuator or downstream controller)."""

    def submit(self, command_id: str, action: str) -> str: ...

    def flush(self, command_id: str) -> str: ...

    def telemetry(self, command_id: str) -> str: ...


class CommandGate:
    def __init__(self, path: str | Path, epoch: str) -> None:
        self.db = sqlite3.connect(path, isolation_level=None, timeout=10)
        self.db.execute("PRAGMA journal_mode=DELETE")
        self.db.execute("PRAGMA synchronous=EXTRA")
        self.db.executescript(
            """
            CREATE TABLE IF NOT EXISTS epoch(id TEXT PRIMARY KEY, closed INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS command(id TEXT PRIMARY KEY, action TEXT NOT NULL,
              seq INTEGER NOT NULL, granted INTEGER NOT NULL DEFAULT 0,
              claimed INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL DEFAULT 'uncertain');
            CREATE TABLE IF NOT EXISTS conflict(command_id TEXT NOT NULL, reason TEXT NOT NULL,
              PRIMARY KEY(command_id, reason));
            """
        )
        self.epoch = epoch
        with self._write():
            self.db.execute("INSERT OR IGNORE INTO epoch VALUES (?, 0)", (epoch,))

    def close(self) -> None:
        self.db.close()

    def _write(self) -> "_Transaction":
        return _Transaction(self.db)

    def _closed(self) -> bool:
        return bool(self.db.execute("SELECT closed FROM epoch WHERE id=?", (self.epoch,)).fetchone()[0])

    def _row(self, command_id: str) -> tuple[str, int, int, str]:
        row = self.db.execute("SELECT action, granted, claimed, status FROM command WHERE id=?",
                              (command_id,)).fetchone()
        if row is None:
            raise RuntimeError("unjournaled_command")
        return row

    # Admission: record and grant serialize with the fence in one write transaction.
    def register(self, command_id: str, action: str) -> None:
        with self._write():
            if self._closed():
                raise RuntimeError("epoch_fenced")
            seq = self.db.execute("SELECT COUNT(*) FROM command").fetchone()[0] + 1
            self.db.execute("INSERT INTO command(id, action, seq) VALUES (?, ?, ?)",
                            (command_id, action, seq))

    def grant(self, command_id: str) -> None:
        with self._write():
            if self._closed():
                raise RuntimeError("epoch_fenced")
            _, granted, _, status = self._row(command_id)
            if granted or status != "uncertain":
                raise RuntimeError("already_granted_or_resolved")
            self.db.execute("UPDATE command SET granted=1 WHERE id=?", (command_id,))

    def fence(self) -> None:
        with self._write():
            self.db.execute("UPDATE epoch SET closed=1 WHERE id=?", (self.epoch,))

    # Claim before send: a retry after a crash or a lost reply cannot send twice.
    # After the fence nothing new is sent, but commands already sent or claimed
    # keep their authority until the executor reports them executed or flushed.
    def claim(self, command_id: str) -> str:
        with self._write():
            if self._closed():
                raise RuntimeError("epoch_fenced")
            action, granted, claimed, status = self._row(command_id)
            if not granted or claimed or status != "uncertain":
                raise RuntimeError("not_dispatchable")
            self.db.execute("UPDATE command SET claimed=1 WHERE id=?", (command_id,))
        return action

    def dispatch(self, command_id: str, executor: Executor) -> str:
        action = self.claim(command_id)
        return executor.submit(command_id, action)

    def request_flush(self, command_id: str, executor: Executor) -> str:
        """Ask the executor to flush; this is a request, not discharge."""
        self._row(command_id)
        if not self._closed():
            raise RuntimeError("flush_requires_fence")
        return executor.flush(command_id)

    def observe(self, command_id: str, executor: Executor) -> str:
        """Read telemetry and apply it in one write transaction (ordered reads)."""
        with self._write():
            _, _, _, recorded = self._row(command_id)
            reported = executor.telemetry(command_id)
            if reported in TERMINAL:
                if recorded == "uncertain":
                    self.db.execute("UPDATE command SET status=? WHERE id=?", (reported, command_id))
                elif recorded != reported:
                    self.db.execute("INSERT OR IGNORE INTO conflict VALUES (?, ?)",
                                    (command_id, f"{recorded}->{reported}"))
            elif recorded != "uncertain":
                # A terminal outcome reported earlier cannot become non-terminal.
                self.db.execute("INSERT OR IGNORE INTO conflict VALUES (?, ?)",
                                (command_id, f"{recorded}->{reported}"))
        return reported

    def halt(self, executor: Executor) -> bool:
        """Fence, request a flush of every unresolved command, then reconcile."""
        self.fence()
        for command_id in self.unresolved():
            self.request_flush(command_id, executor)
        for command_id in self.unresolved():
            self.observe(command_id, executor)
        return self.snapshot()["resolved"]

    def unresolved(self) -> list[str]:
        return [row[0] for row in self.db.execute(
            "SELECT id FROM command WHERE status='uncertain' ORDER BY seq")]

    def snapshot(self) -> dict:
        """Read commands, conflicts and the fence in one read transaction."""
        own = not self.db.in_transaction
        if own:
            self.db.execute("BEGIN")
        try:
            commands = [dict(zip(("id", "action", "granted", "claimed", "status"), row))
                        for row in self.db.execute(
                            "SELECT id, action, granted, claimed, status FROM command ORDER BY seq")]
            conflicts = self.db.execute("SELECT COUNT(*) FROM conflict").fetchone()[0]
            closed = self._closed()
        finally:
            if own:
                self.db.execute("COMMIT")
        return {"closed": closed, "commands": commands, "conflicts": conflicts,
                "resolved": closed and not conflicts
                and all(c["status"] in TERMINAL for c in commands)}


class _Transaction:
    def __init__(self, db: sqlite3.Connection) -> None:
        self.db = db

    def __enter__(self) -> sqlite3.Connection:
        self.db.execute("BEGIN IMMEDIATE")
        return self.db

    def __exit__(self, kind, value, traceback) -> None:
        self.db.execute("ROLLBACK" if kind else "COMMIT")
