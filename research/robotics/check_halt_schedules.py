"""Generated halt schedules for the robotics instance, checked against an oracle and in Lean.

A planner has three journaled, approved actuator commands; the first is already
in the controller's queue. Every order of {send command 2, send command 3,
controller tick, halt (fence), telemetry read} runs under four faults (none, a
lost acknowledgement for command 2, a claim for command 3 abandoned before send,
lost flush requests) with and without reopening both databases after every
action: 5! x 4 x 2 = 960 cases. A common suffix then fences, tries a late
registration and a repeat send, halts (flush request for every unresolved
command, then telemetry), replays a delayed delivery of command 3 if it was
claimed, and reads telemetry again.

An independent oracle predicts every outcome. With --lean, the committed gate
and controller rows are projected after each action into the actuator-contract
model (formal/Actuator.lean), and each history is checked in Lean: every
non-stuttering change must be one CtrlStep, resolved cases instantiate
`halted_queue_closes` (exact closure for every continuation), and unresolved
ones must still hold a right. The projection itself is trusted.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass, field
import itertools
import json
from pathlib import Path
import sqlite3
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))
from research.robotics.controller import ActuatorController
from concurrent.futures import ThreadPoolExecutor
import os
import subprocess
from research.support import require, write_report
from trustbound.command_gate import CommandGate

FAULTS = ("normal", "lost_ack", "abandoned_claim", "lost_flush")
COMMANDS = {"cmd1": 1, "cmd2": 2, "cmd3": 3}
ACTIONS = ("dispatch2", "dispatch3", "tick", "fence", "observe")
SUFFIX = ("fence", "register4", "redispatch2", "halt", "tick", "late_delivery3", "tick", "observe")


def initial():
    return {"journal": [], "issued": [], "rights": [], "effects": [], "closed": False,
            "queued": [], "terminal": []}


def advance(state, kind, i):
    s = {k: (list(v) if isinstance(v, list) else v) for k, v in state.items()}
    if kind == "register":
        s["journal"].insert(0, i)
    elif kind == "grant":
        s["issued"].insert(0, i)
        s["rights"].insert(0, i)
    elif kind == "send":
        s["queued"].insert(0, i)
    elif kind in ("execute", "flush"):
        s["queued"] = [x for x in s["queued"] if x != i]
        s["rights"] = [x for x in s["rights"] if x != i]
        s["terminal"].insert(0, i)
        if kind == "execute":
            s["effects"].insert(0, i)
    elif kind == "fence":
        s["closed"] = True
    else:
        raise ValueError(kind)
    return s


def guard(s, kind, i):
    """The CtrlStep premises, so the Python side only proposes Lean-valid steps."""
    return {
        "register": lambda: not s["closed"] and i not in s["journal"],
        "grant": lambda: (not s["closed"] and i in s["journal"] and i not in s["issued"]
                          and i not in s["terminal"]),
        "send": lambda: i in s["rights"],
        "execute": lambda: i in s["queued"],
        "flush": lambda: i not in s["terminal"],
        "fence": lambda: True,
    }[kind]()


def project(gate, controller):
    """Model state read from committed gate and controller rows (order-free)."""
    snapshot = gate.snapshot()
    terminal = controller.terminal()
    issued = [COMMANDS[c["id"]] for c in snapshot["commands"] if c["granted"]]
    queued = [COMMANDS[row[0]] for row in controller.db.execute("SELECT command_id FROM queue")]
    return {"journal": [COMMANDS[c["id"]] for c in snapshot["commands"]], "issued": issued,
            "rights": [i for i in issued if f"cmd{i}" not in terminal],
            "effects": [COMMANDS[c] for c in controller.effects()], "closed": snapshot["closed"],
            "queued": queued, "terminal": [COMMANDS[c] for c in terminal]}


def normalize(state):
    return {k: (sorted(v) if isinstance(v, list) else v) for k, v in state.items()}


class RobotProjection:
    """Model history of one executed case; stuttering steps are not certified."""

    def __init__(self):
        self.states = [initial()]
        self.steps = []
        self.events = 0

    def record(self, event, observed):
        self.events += 1
        before = self.states[-1]
        if normalize(before) == normalize(observed):
            return
        for kind in ("register", "grant", "send", "execute", "flush", "fence"):
            for i in ([None] if kind == "fence" else list(COMMANDS.values())):
                if guard(before, kind, i):
                    after = advance(before, kind, i)
                    if normalize(after) == normalize(observed):
                        self.steps.append({"source_event": event, "identity": i, "model_step": kind})
                        self.states.append(after)
                        return
        raise ValueError(json.dumps({"unprojectable_transition": [before, observed, event]}))


GUARDS = {"register": 2, "grant": 4, "send": 1, "execute": 1, "flush": 1, "fence": 0}


def lean_state(s):
    core = ", ".join(f"{k} := {str(s[k]).lower() if k == 'closed' else s[k]}"
                     for k in ("journal", "issued", "rights", "effects", "closed"))
    return f"{{ core := {{ {core} }}, queued := {s['queued']}, terminal := {s['terminal']} }}"


def certificate(name, states, steps, resolved):
    out = [f"namespace {name}"]
    for i, state in enumerate(states):
        out.append(f"def s{i} : Ctrl := {lean_state(state)}")
    for i, step in enumerate(steps):
        kind, identity = step["model_step"], step["identity"]
        args = f"s{i}" + ("" if kind == "fence" else f" {identity}") + " (by decide)" * GUARDS[kind]
        out.append(f"theorem step{i} : CtrlStep s{i} s{i + 1} := CtrlStep.{kind} {args}")
    last = f"s{len(steps)}"
    chain = "ExternalRuns.refl _"
    for i in reversed(range(len(steps))):
        chain = f"ExternalRuns.next step{i} ({chain})"
    out.append(f"theorem recorded_run : ExternalRuns CtrlStep start {last} := {chain}")
    out.append("#print axioms recorded_run")
    if resolved:
        out += [f"def reported (id : Nat) : Prop := id ∈ {last}.core.effects",
                f"theorem checked_exact {{t : Ctrl}} (future : ExternalRuns CtrlStep {last} t) :",
                f"    (∀ id, id ∈ t.core.effects ↔ id ∈ {last}.core.journal ∧ reported id) ∧",
                "      t.core.rights = [] ∧ t.queued = [] :=",
                f"  halted_queue_closes recorded_run (by decide) (by decide) reported",
                "    (fun _ _ => Iff.rfl) future",
                "#print axioms checked_exact"]
    else:
        out += [f"theorem remains_undrained : {last}.core.rights ≠ [] := by decide",
                "#print axioms remains_undrained"]
    return "\n\n".join(out + [f"end {name}", ""])


HEADER = "import Actuator\n\nopen TrustBoundAdmission TrustBoundActuator\n\n"


def certify(cases_, lean, workdir, batches=16):
    """Compile all case certificates against the actuator-contract model."""
    for name in ("Admission", "Actuator"):
        (workdir / (name + ".lean")).write_bytes((ROOT / "formal" / (name + ".lean")).read_bytes())
    env = dict(os.environ, LEAN_PATH=str(workdir))
    for name in ("Admission", "Actuator"):
        built = subprocess.run([str(lean), "-o", name + ".olean", name + ".lean"], cwd=workdir,
                               env=env, capture_output=True, text=True, timeout=300)
        require(built.returncode == 0, built.stdout + built.stderr)
    files = []
    for index in range(batches):
        path = workdir / f"Halt{index}.lean"
        path.write_text(HEADER + "\n".join(text for _, text in cases_[index::batches]))
        files.append(path)

    def compile_file(path):
        result = subprocess.run([str(lean), path.name], cwd=workdir, env=env,
                                capture_output=True, text=True, timeout=1800)
        output = result.stdout + result.stderr
        path.with_suffix(".log").write_text(output)
        return path.name, result.returncode, output

    with ThreadPoolExecutor(max_workers=min(8, os.cpu_count() or 1)) as pool:
        compiled = list(pool.map(compile_file, files))
    for name, code, output in compiled:
        require(code == 0 and "sorryAx" not in output and "error:" not in output,
                f"{name} rejected:\n{output[:4000]}")
        for line in output.splitlines():
            if "depends on axioms" in line:
                axioms = line.split("[", 1)[1].rstrip("]").split(", ")
                require(set(axioms) <= {"propext", "Quot.sound"}, line)
    accepted = sum(output.count("'case") for _, _, output in compiled)
    # Negative controls: histories that break the contract must be rejected.
    rejected = 0
    for name, sequence in (("invalid_execute_unsent", [("register", 1), ("grant", 1), ("fence", None), ("execute", 1)]),
                           ("invalid_execute_after_flush", [("register", 1), ("grant", 1), ("send", 1), ("fence", None),
                                                            ("flush", 1), ("execute", 1)])):
        states, steps = [initial()], []
        for kind, i in sequence:
            steps.append({"model_step": kind, "identity": i})
            state = advance(states[-1], kind, i)
            if kind == "execute":  # force the effect into the history
                state = dict(state, effects=[i], terminal=[i] + states[-1]["terminal"])
            states.append(state)
        path = workdir / (name + ".lean")
        path.write_text(HEADER + certificate(name, states, steps, False))
        _, code, output = compile_file(path)
        require(code != 0 and "error:" in output, f"{name} was accepted")
        rejected += 1
    return {"lean_batches": len(files), "lean_accepted_theorem_reports": accepted,
            "lean_invalid_controls_rejected": rejected}


@dataclass
class Oracle:
    fault: str
    fenced: bool = False
    claimed: set = field(default_factory=lambda: {"cmd1"})
    queue: list = field(default_factory=lambda: ["cmd1"])
    controller: dict = field(default_factory=lambda: {c: "unknown" for c in COMMANDS} | {"cmd1": "queued"})
    observed: dict = field(default_factory=lambda: {c: "uncertain" for c in COMMANDS})
    deliveries: list = field(default_factory=lambda: ["cmd1"])
    effects: list = field(default_factory=list)
    effects_at_fence: int | None = None

    def _deliver(self, command):
        if self.controller[command] == "flushed":
            return "rejected"  # refused before anything is recorded
        self.deliveries.append(command)
        if self.controller[command] == "unknown":
            self.controller[command] = "queued"
            self.queue.append(command)
        return "ok"

    def _observe(self):
        for command, status in self.controller.items():
            if status in ("executed", "flushed") and self.observed[command] == "uncertain":
                self.observed[command] = status

    def advance(self, action):
        if action in ("dispatch2", "dispatch3", "redispatch2"):
            command = "cmd" + action[-1]
            if self.fenced or command in self.claimed:
                return "rejected"
            self.claimed.add(command)
            if self.fault == "abandoned_claim" and command == "cmd3":
                return "ok"
            self._deliver(command)
            return "lost_ack" if self.fault == "lost_ack" and command == "cmd2" else "ok"
        if action == "tick":
            if self.queue:
                command = self.queue.pop(0)
                self.controller[command] = "executed"
                self.effects.append(command)
            return "ok"
        if action == "fence":
            if not self.fenced:
                self.effects_at_fence = len(self.effects)
            self.fenced = True
            return "ok"
        if action == "observe":
            self._observe()
            return "ok"
        if action == "register4":
            require(self.fenced, "invalid test: late registration before fence")
            return "rejected"
        if action == "halt":
            self.fenced = True
            if self.fault == "lost_flush":
                outcome = "lost_flush" if any(s == "uncertain" for s in self.observed.values()) else "ok"
            else:
                outcome = "ok"
                for command in COMMANDS:
                    if self.observed[command] == "uncertain" and self.controller[command] in ("queued", "unknown"):
                        self.controller[command] = "flushed"
                        if command in self.queue:
                            self.queue.remove(command)
            self._observe()
            return outcome
        if action == "late_delivery3":
            if "cmd3" not in self.claimed:
                return "skipped"
            return self._deliver("cmd3")
        raise ValueError(action)

    @property
    def resolved(self):
        return self.fenced and all(s != "uncertain" for s in self.observed.values())

    def check(self, gate, controller):
        snapshot = gate.snapshot()
        require(snapshot["closed"] == self.fenced, "fence differs from oracle")
        require([(c["id"], c["granted"], c["claimed"], c["status"]) for c in snapshot["commands"]]
                == [(c, 1, int(c in self.claimed), self.observed[c]) for c in COMMANDS],
                "journal, claims or observations differ from oracle")
        require(snapshot["conflicts"] == 0, "truthful telemetry produced a conflict")
        require(snapshot["resolved"] == self.resolved, "premature or missing closure")
        require({c: controller.telemetry(c) for c in COMMANDS} == self.controller, "controller differs from oracle")
        require(controller.effects() == self.effects, "extra or missing actuator effect")
        require(len(set(controller.effects())) == len(controller.effects()), "repeated effect")
        require(controller.deliveries() == self.deliveries, "extra or missing delivery")
        require(set(controller.effects()) <= set(COMMANDS), "effect outside the journal")


def cases():
    for order in itertools.permutations(ACTIONS):
        for fault in FAULTS:
            for restart in (False, True):
                yield order, fault, restart


def run_case(directory, order, fault, restart, projection=None, gate_type=CommandGate):
    gate_path, controller_path = directory / "gate.db", directory / "controller.db"
    gate, controller = gate_type(gate_path, "halt-epoch"), ActuatorController(controller_path)
    oracle = Oracle(fault)
    history = []

    def record(event):
        if projection:
            projection.record(event, project(gate, controller))

    try:
        for command in COMMANDS:
            gate.register(command, "fire")
            record(f"register:{command}")
        for command in COMMANDS:
            gate.grant(command)
            record(f"grant:{command}")
        gate.dispatch("cmd1", controller)
        record("dispatch:cmd1")
        oracle.check(gate, controller)
        for action in (*order, *SUFFIX):
            expected = oracle.advance(action)
            actual = "ok"
            controller.lose_ack = fault == "lost_ack" and action == "dispatch2"
            controller.lose_flush = fault == "lost_flush"
            try:
                if action in ("dispatch2", "dispatch3", "redispatch2"):
                    command = "cmd" + action[-1]
                    if fault == "abandoned_claim" and command == "cmd3":
                        gate.claim(command)
                    else:
                        gate.dispatch(command, controller)
                elif action == "tick":
                    controller.tick()
                elif action == "fence":
                    gate.fence()
                elif action == "observe":
                    for command in gate.unresolved():
                        gate.observe(command, controller)
                        record(f"observe:{command}")
                elif action == "register4":
                    gate.register("cmd4", "fire")
                elif action == "halt":
                    gate.fence()
                    record("halt:fence")
                    lost = False
                    for command in gate.unresolved():
                        try:
                            gate.request_flush(command, controller)
                        except TimeoutError:
                            lost = True
                        record(f"halt:flush:{command}")
                    for command in gate.unresolved():
                        gate.observe(command, controller)
                        record(f"halt:observe:{command}")
                    actual = "lost_flush" if lost else "ok"
                elif action == "late_delivery3":
                    if "cmd3" in oracle.claimed:
                        controller.submit("cmd3", "fire")
                    else:
                        actual = "skipped"
            except TimeoutError:
                actual = "lost_ack"
            except (RuntimeError, sqlite3.IntegrityError):
                actual = "rejected"
            finally:
                controller.lose_ack = controller.lose_flush = False
            history.append({"action": action, "expected": expected, "actual": actual})
            require(actual == expected, f"{action}: expected {expected}, got {actual}")
            record(f"{action}:{actual}")
            oracle.check(gate, controller)
            if restart:
                gate.close()
                controller.close()
                gate, controller = gate_type(gate_path, "halt-epoch"), ActuatorController(controller_path)
                record("reopen")
                oracle.check(gate, controller)
        snapshot = gate.snapshot()
        return {"order": order, "fault": fault, "restart_after_each_action": restart,
                "effects": len(controller.effects()), "resolved": snapshot["resolved"],
                "effects_after_fence": len(controller.effects()) - oracle.effects_at_fence,
                "flushed": sum(1 for v in controller.terminal().values() if v == "flushed"),
                "late_delivery_refused": any(h["action"] == "late_delivery3" and h["actual"] == "rejected"
                                             for h in history),
                "outstanding_rights": sum(1 for c in COMMANDS if oracle.observed[c] == "uncertain"),
                "steps": len(history)}
    except Exception as exc:
        raise ValueError(json.dumps({"order": order, "fault": fault, "restart": restart,
                                     "history": history, "error": str(exc)})) from exc
    finally:
        gate.close()
        controller.close()


def run_suite(lean=None):
    results, certificates = [], []
    with tempfile.TemporaryDirectory(prefix="trustbound-robot-lean-") as workdir:
        for number, (order, fault, restart) in enumerate(cases()):
            projection = RobotProjection() if lean else None
            with tempfile.TemporaryDirectory(prefix="trustbound-robot-") as directory:
                result = run_case(Path(directory), order, fault, restart, projection)
            if projection:
                final = projection.states[-1]
                require(result["resolved"] == (final["closed"] and not final["rights"]),
                        "projected closure differs from gate")
                result["projected_transitions"] = len(projection.steps)
                result["projected_events"] = projection.events
                certificates.append((f"case{number}", certificate(
                    f"case{number}", projection.states, projection.steps, result["resolved"])))
            results.append(result)
        require(len(results) == 960, "incomplete halt schedule set")
        by_fault = {f: {"cases": sum(r["fault"] == f for r in results),
                        "resolved": sum(r["fault"] == f and r["resolved"] for r in results)} for f in FAULTS}
        report = {"checks_passed": True, "generated_cases": len(results),
                  "resolved_cases": sum(r["resolved"] for r in results),
                  "unresolved_cases": sum(not r["resolved"] for r in results),
                  "max_effects_per_command": 1, "by_fault": by_fault,
                  "cases_with_effects_after_fence": sum(r["effects_after_fence"] > 0 for r in results),
                  "flushed_commands": sum(r["flushed"] for r in results),
                  "late_deliveries_refused": sum(r["late_delivery_refused"] for r in results),
                  "lean_certified_cases": 0, "lean_projected_transitions": 0, "projected_events": 0}
        if lean:
            lean_result = certify(certificates, Path(lean).resolve(), Path(workdir))
            require(lean_result["lean_accepted_theorem_reports"] == 2 * len(results), "missing Lean certificates")
            report.update(lean_result, lean_certified_cases=len(results),
                          lean_projected_transitions=sum(r["projected_transitions"] for r in results),
                          projected_events=sum(r["projected_events"] for r in results))
    report.update({"scope": "All 5! orders of three-command halt actions, four faults, with/without restart after every action; simulated controller, not hardware. With --lean every executed history is projected into the actuator-contract model and checked in Lean; the projection is trusted.",
                   "cases": results})
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--lean", type=Path, help="Lean 4.19.0 binary; certifies every projected history")
    args = parser.parse_args()
    report = write_report(args.output, lambda: run_suite(args.lean))
    print(json.dumps({k: report[k] for k in ("checks_passed", "generated_cases", "resolved_cases",
                                             "unresolved_cases", "by_fault", "cases_with_effects_after_fence", "flushed_commands", "late_deliveries_refused", "lean_certified_cases",
                                             "lean_projected_transitions", "projected_events")}))


if __name__ == "__main__":
    main()
