"""Check concurrent read-ordering executions against the Lean reconciliation model.

Runs the 18 read-ordering cases of `evaluate.py` (6 serialized reconciliation
races and 12 ticketed or cached reads applied without the journal lock) with a
recording gate. For every payment, the recorded ticket, provider-read, provider
settlement and row-application events are projected into `Reconcile.lean`: a
ticket becomes `Step.ticket`, a provider read `Step.serve` (its value must equal
the provider state at that point), a settlement `Step.settle`, and an applied
row `Step.apply`. The projected state must match the gate's recorded outcome and
its stale or applied verdict after every application. Lean then checks each
history step by step and instantiates `truthful_reads_no_conflict` for it.

The event order comes from the harness's own synchronization, and the projection
is trusted. This certifies the recorded histories, not all interleavings or the
Python code.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
import threading

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))
from research.concurrent_clients import evaluate
from research.support import require, write_report
from trustbound.stripe_gate import StripeGate

STATE = {"requires_payment_method": "pending", "requires_capture": "pending",
         "succeeded": "paid", "canceled": "canceled"}


class Recorder:
    """One totally ordered event log shared by all workers of a case."""

    def __init__(self):
        self.lock = threading.RLock()
        self.events = []
        self.local = threading.local()
        self.tickets = {}

    def add(self, **event):
        with self.lock:
            event["sequence"] = len(self.events)
            self.events.append(event)
            return event["sequence"]


RECORDER: Recorder | None = None


class RecordingGate(StripeGate):
    """Logs ticket issue and row application inside the gate's own transactions."""

    def _issue_ticket(self, payment_id):
        ticket = super()._issue_ticket(payment_id)
        with RECORDER.lock:
            read = RECORDER.add(kind="ticket", identity=payment_id, gate_version=ticket.version)
            RECORDER.local.pending = read
            RECORDER.tickets[id(ticket)] = (ticket, read)
        return ticket

    def _apply(self, row, ticket):
        error = super()._apply(row, ticket)
        record = self.db.execute("SELECT status FROM payment WHERE id=?", (ticket.payment_id,)).fetchone()
        verdict = "applied" if error is None else type(error).__name__
        RECORDER.add(kind="apply", identity=ticket.payment_id, read=RECORDER.tickets[id(ticket)][1],
                     status=row["status"], verdict=verdict, gate_recorded=record[0])
        return error


@contextmanager
def recording():
    """Hook the harness's provider log: reads, captures and cancellations."""
    original = evaluate.Trace.add

    def add(trace, actor, action, **fields):
        with RECORDER.lock:
            number = original(trace, actor, action, **fields)
            identity = fields.get("identity")
            if actor == "provider" and action == "retrieve":
                pending = getattr(RECORDER.local, "pending", None)
                if pending is not None:
                    RECORDER.local.pending = None
                    RECORDER.add(kind="serve", identity=identity, read=pending, status=fields["status"])
            elif actor == "provider" and action == "commit" and fields["status"] in {"succeeded", "canceled"}:
                RECORDER.add(kind="settle", identity=identity, status=fields["status"])
            elif actor == "operator" and action == "cancel":
                status = trace_status(trace, identity)
                if status == "canceled":
                    RECORDER.add(kind="settle", identity=identity, status=status)
            return number

    evaluate.Trace.add = add
    try:
        yield
    finally:
        evaluate.Trace.add = original


PROVIDER_PATHS: dict[int, Path] = {}


def trace_status(trace, identity):
    import sqlite3
    from contextlib import closing
    with closing(sqlite3.connect(PROVIDER_PATHS[id(trace)])) as db:
        return db.execute("SELECT status FROM payment WHERE id=?", (identity,)).fetchone()[0]


class Model:
    """Python mirror of Reconcile.lean, used to build and cross-check states."""

    def __init__(self):
        self.prov, self.recorded, self.version, self.conflict = "pending", "pending", 0, False
        self.reads = []  # [read id, ticket, value]

    def state(self):
        return (self.prov, self.recorded, self.version, self.conflict,
                [(t, v) for _, t, v in self.reads])

    def stale(self, t, r):
        return t < self.version and r == "pending" and self.recorded != "pending"

    def apply_row(self, t, r):
        if self.stale(t, r):
            return "stale"
        if self.recorded != "pending" and r != self.recorded:
            self.conflict = True
            return "conflict"
        if r != self.recorded:
            self.recorded, self.version = r, self.version + 1
        return "applied"


def project(events, identity):
    """Project one payment's events to Reconcile steps; returns states and steps."""
    model = Model()
    states, steps = [model.state()], []
    for event in events:
        if event["identity"] != identity:
            continue
        kind = event["kind"]
        if kind == "settle":
            value = STATE[event["status"]]
            if model.prov == value:
                continue  # A repeated terminal commit is not a provider change.
            require(model.prov == "pending" and value != "pending", f"unprojectable settlement {event}")
            model.prov = value
            steps.append(("settle", value))
        elif kind == "ticket":
            model.reads.insert(0, [event["sequence"], model.version, None])
            steps.append(("ticket",))
        elif kind == "serve":
            index = next(i for i, x in enumerate(model.reads) if x[0] == event["read"])
            require(model.reads[index][2] is None, "read served twice")
            value = STATE[event["status"]]
            require(value == model.prov, f"read value differs from provider state at serve: {event}")
            model.reads[index][2] = value
            steps.append(("serve", index))
        elif kind == "apply":
            index = next(i for i, x in enumerate(model.reads) if x[0] == event["read"])
            _, ticket, value = model.reads.pop(index)
            require(value is not None and value == STATE[event["status"]], "applied row was not the served read")
            steps.append(("apply", index, ticket, value))
            outcome = model.apply_row(ticket, value)
            expected = {"applied": "applied", "StaleObservation": "stale"}.get(event["verdict"], "conflict")
            require(outcome == expected, f"model verdict {outcome} differs from gate {event['verdict']}")
            gate = STATE.get(event["gate_recorded"], "pending")
            require(model.recorded == gate, "model record differs from gate record")
        states.append(model.state())
    return states, steps


def lean_state(state):
    prov, recorded, version, conflict, reads = state
    items = ", ".join(f"⟨{t}, {'none' if v is None else 'some .' + v}⟩" for t, v in reads)
    return f"⟨.{prov}, .{recorded}, {version}, {str(conflict).lower()}, [{items}]⟩"


def lean_read(t, v):
    return f"⟨{t}, {'none' if v is None else 'some .' + v}⟩"


def certificate(name, states, steps):
    out = [f"namespace {name}"]
    for i, state in enumerate(states):
        out.append(f"def s{i} : Sys := {lean_state(state)}")
    for i, step in enumerate(steps):
        reads = states[i][4]
        if step[0] == "settle":
            proof = f"Step.settle s{i} .{step[1]} rfl (by decide)"
        elif step[0] == "ticket":
            proof = f"Step.ticket s{i}"
        elif step[0] == "serve":
            k = step[1]
            pre = "[" + ", ".join(lean_read(*x) for x in reads[:k]) + "]"
            post = "[" + ", ".join(lean_read(*x) for x in reads[k + 1:]) + "]"
            proof = f"Step.serve s{i} {pre} {post} {reads[k][0]} rfl"
        else:
            _, k, t, v = step
            pre = "[" + ", ".join(lean_read(*x) for x in reads[:k]) + "]"
            post = "[" + ", ".join(lean_read(*x) for x in reads[k + 1:]) + "]"
            proof = f"Step.apply s{i} {pre} {post} {t} .{v} rfl"
        out.append(f"theorem step{i} : Step s{i} s{i + 1} := {proof}")
    chain = "Runs.refl _"
    for i in reversed(range(len(steps))):
        chain = f"Runs.next step{i} ({chain})"
    last = f"s{len(steps)}"
    out.append(f"theorem recorded_run : Runs init {last} := {chain}")
    out.append(f"theorem no_conflict : {last}.conflict = false := truthful_reads_no_conflict recorded_run")
    out.append(f"theorem terminal_record : {last}.recorded ≠ .pending := by decide")
    out.append("#print axioms no_conflict")
    out.append(f"end {name}")
    return "\n\n".join(out)


def run_cases():
    global RECORDER
    histories = []
    families = [(evaluate.stale_reconciliation, (t,)) for t in ("succeeded", "canceled")]
    families += [(evaluate.ticketed_observation, (t, m)) for t in ("succeeded", "canceled")
                 for m in ("direct", "cached")]
    original_init = evaluate.Experiment.__init__

    def init(self, directory, *args, **kwargs):
        original_init(self, directory, *args, **kwargs)
        PROVIDER_PATHS[id(self.trace)] = self.provider.path

    evaluate.Experiment.__init__ = init
    try:
        with recording():
            for repetition in range(3):
                for function, arguments in families:
                    RECORDER = Recorder()
                    with tempfile.TemporaryDirectory(prefix="trustbound-reconcile-trace-") as directory:
                        result = function(directory, *arguments, gate_type=RecordingGate)
                    events = RECORDER.events
                    identities = sorted({e["identity"] for e in events if e["kind"] == "ticket"})
                    require(identities, "no reconciliation events recorded")
                    for identity in identities:
                        states, steps = project(events, identity)
                        stale = sum(1 for e in events if e["identity"] == identity
                                    and e["kind"] == "apply" and e["verdict"] == "StaleObservation")
                        histories.append({"family": result["family"], "arguments": list(arguments),
                                          "repetition": repetition, "identity": identity,
                                          "states": states, "steps": steps, "stale_refusals": stale})
    finally:
        evaluate.Experiment.__init__ = original_init
    return histories


def certify(histories, lean, workdir):
    (workdir / "Reconcile.lean").write_bytes((ROOT / "formal/Reconcile.lean").read_bytes())
    env = dict(os.environ, LEAN_PATH=str(workdir))
    built = subprocess.run([str(lean), "-o", "Reconcile.olean", "Reconcile.lean"], cwd=workdir,
                           env=env, capture_output=True, text=True, timeout=300)
    require(built.returncode == 0, built.stdout + built.stderr)
    body = [certificate(f"history{i}", h["states"], h["steps"]) for i, h in enumerate(histories)]
    source = "import Reconcile\n\nopen TrustBoundReconcile\n\n" + "\n\n".join(body) + "\n"
    (workdir / "ReconcileTraces.lean").write_text(source)
    checked = subprocess.run([str(lean), "ReconcileTraces.lean"], cwd=workdir, env=env,
                             capture_output=True, text=True, timeout=1200)
    output = checked.stdout + checked.stderr
    require(checked.returncode == 0 and "error:" not in output and "sorryAx" not in output, output[:4000])
    reports = [line for line in output.splitlines() if "depends on axioms" in line or "does not depend" in line]
    for line in reports:
        if "[" in line:
            require(set(line.split("[", 1)[1].rstrip("]").split(", ")) <= {"propext", "Quot.sound"}, line)
    require(len(reports) == len(histories), "missing Lean certificates")
    # Negative control: a read served with a value older than the provider state.
    bad = certificate("invalid_old_read", [("paid", "pending", 0, False, []),
                                           ("paid", "pending", 0, False, [(0, None)]),
                                           ("paid", "pending", 0, False, [(0, "pending")])],
                      [("ticket",), ("serve", 0)])
    (workdir / "InvalidRead.lean").write_text("import Reconcile\n\nopen TrustBoundReconcile\n\n" + bad + "\n")
    rejected = subprocess.run([str(lean), "InvalidRead.lean"], cwd=workdir, env=env,
                              capture_output=True, text=True, timeout=300)
    require(rejected.returncode != 0, "an untruthful read was accepted")
    return {"lean_certified_histories": len(histories), "lean_invalid_controls_rejected": 1}


def run(lean):
    histories = run_cases()
    with tempfile.TemporaryDirectory(prefix="trustbound-reconcile-lean-") as workdir:
        lean_result = certify(histories, Path(lean).resolve(), Path(workdir))
    return {"checks_passed": True, "executed_cases": 18,
            "projected_payment_histories": len(histories),
            "projected_steps": sum(len(h["steps"]) for h in histories),
            "stale_refusals": sum(h["stale_refusals"] for h in histories),
            **lean_result, "python": platform.python_version(),
            "scope": "The 18 read-ordering cases of the concurrent-worker experiment, every payment projected into Reconcile.lean and checked in Lean. Event order and projection are trusted; not all interleavings, and the Python code is not proved to refine the model.",
            "source_sha256": {name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest() for name in (
                "research/concurrent_clients/check_reconcile_traces.py", "research/concurrent_clients/evaluate.py",
                "formal/Reconcile.lean", "src/trustbound/stripe_gate.py")},
            "histories": histories}


def main():
    if not __debug__:
        raise SystemExit("Assertions must be enabled; do not use python -O or PYTHONOPTIMIZE.")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lean", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = write_report(args.output, lambda: run(args.lean))
    print(json.dumps({k: v for k, v in report.items() if k not in {"histories", "source_sha256"}}))


if __name__ == "__main__":
    main()
