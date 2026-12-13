"""Durable simulated actuator controller: the executor of the robotics case study.

It models a downstream motion/propulsion controller with a FIFO command queue,
the contract that the gate's closure argument assumes (A4):
* one effect per command identity: a duplicate delivery is acknowledged but not
  queued again;
* `tick` executes the command at the head of the queue (the physical effect);
* `flush` removes a queued command, or tombstones an identity it has not yet
  received so that a late delivery of it is refused; executed and flushed are
  final;
* `telemetry` reports unknown, queued, executed or flushed.
State lives in its own SQLite file so it survives restarts independently of the
gate. Faults (lost acknowledgements, lost flush requests) are injected here.
"""
from __future__ import annotations

import sqlite3


class ActuatorController:
    def __init__(self, path):
        self.db = sqlite3.connect(path)
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS queue(seq INTEGER PRIMARY KEY AUTOINCREMENT,
              command_id TEXT UNIQUE NOT NULL, action TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS outcome(command_id TEXT PRIMARY KEY,
              status TEXT NOT NULL CHECK(status IN ('executed', 'flushed')));
            CREATE TABLE IF NOT EXISTS deliveries(command_id TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS effects(command_id TEXT NOT NULL);
        """)
        self.lose_ack = False
        self.lose_flush = False

    def close(self):
        self.db.close()

    def telemetry(self, command_id):
        row = self.db.execute("SELECT status FROM outcome WHERE command_id=?", (command_id,)).fetchone()
        if row:
            return row[0]
        queued = self.db.execute("SELECT 1 FROM queue WHERE command_id=?", (command_id,)).fetchone()
        return "queued" if queued else "unknown"

    def submit(self, command_id, action):
        with self.db:
            self.db.execute("INSERT INTO deliveries VALUES (?)", (command_id,))
            status = self.telemetry(command_id)
            if status == "flushed":
                raise RuntimeError("refused_flushed_identity")
            if status == "unknown":
                self.db.execute("INSERT INTO queue(command_id, action) VALUES (?, ?)", (command_id, action))
        if self.lose_ack:
            raise TimeoutError("injected lost acknowledgement after enqueue")
        return self.telemetry(command_id)

    def tick(self):
        """Execute the head of the queue; returns its identity or None."""
        with self.db:
            head = self.db.execute("SELECT seq, command_id FROM queue ORDER BY seq LIMIT 1").fetchone()
            if head is None:
                return None
            self.db.execute("DELETE FROM queue WHERE seq=?", (head[0],))
            self.db.execute("INSERT INTO outcome VALUES (?, 'executed')", (head[1],))
            self.db.execute("INSERT INTO effects VALUES (?)", (head[1],))
            return head[1]

    def flush(self, command_id):
        if self.lose_flush:
            raise TimeoutError("injected lost flush request")
        with self.db:
            if self.telemetry(command_id) in ("queued", "unknown"):
                self.db.execute("DELETE FROM queue WHERE command_id=?", (command_id,))
                self.db.execute("INSERT INTO outcome VALUES (?, 'flushed')", (command_id,))
        return self.telemetry(command_id)

    def effects(self):
        return [row[0] for row in self.db.execute("SELECT command_id FROM effects ORDER BY rowid")]

    def deliveries(self):
        return [row[0] for row in self.db.execute("SELECT command_id FROM deliveries ORDER BY rowid")]

    def terminal(self):
        return {row[0]: row[1] for row in self.db.execute("SELECT command_id, status FROM outcome")}
