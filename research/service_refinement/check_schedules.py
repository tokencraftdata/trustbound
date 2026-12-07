"""Bounded operation-order checks against an independent, one-payment oracle.

These execute SQLite-backed service/provider states. With --lean, every case's
committed service and provider rows are also projected into the provider-contract
model after each action, and the projected history is checked in Lean: each
transition must be an ApiStep, resolved cases must instantiate exact closure and
unresolved cases must still hold a right. This certifies 864 finite histories,
not all Python executions or concurrent interleavings; the projection itself is
trusted.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import itertools
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))
from research.support import PAYMENT, SinglePaymentProvider, require, write_report
from research.service_refinement.check_traces import advance, certificate, initial
from trustbound.stripe_gate import StripeGate

FAULTS = ("normal", "lost_reply", "abandoned_claim")
MODEL_ID = 1  # The one payment's identity in the provider-contract model.


def project(gate, provider):
    """Project committed gate and simulator rows into a provider-model state."""
    snapshot = gate.snapshot()
    terminal = [MODEL_ID] if provider.status in {"succeeded", "canceled"} else []
    issued = [MODEL_ID] if snapshot["commands"] else []
    return {"objects": [MODEL_ID], "journal": [MODEL_ID] if snapshot["records"] else [],
            "issued": issued, "rights": [] if terminal else list(issued),
            "effects": [MODEL_ID] if provider.db.execute("SELECT 1 FROM effects").fetchone() else [],
            "closed": snapshot["closed"], "terminal": terminal}


def model_step(before, after):
    """The unique model step between two projected states, checked by replay."""
    for kind in ("waitOrReject", "allocate", "register", "dispatch", "paid", "canceled", "fence"):
        if advance(before, kind, None if kind in {"waitOrReject", "fence"} else MODEL_ID) == after:
            return kind
    raise ValueError(json.dumps({"unprojectable_transition": [before, after]}))


class Projection:
    """Projected provider-model history of one executed case."""

    def __init__(self):
        self.states = [initial()]
        self.steps = []

    def record(self, event, state):
        kind = model_step(self.states[-1], state)
        identity = None if kind in {"waitOrReject", "fence"} else MODEL_ID
        self.steps.append({"source_event": event, "identity": identity, "model_step": kind})
        self.states.append(state)


@dataclass
class Oracle:
    """Expected contract state, advanced only from test inputs, not gate rows."""

    fenced: bool = False
    granted: bool = False
    claimed: bool = False
    provider: str = "requires_capture"
    observed: str = "uncertain"
    capturable: int = 0
    calls: int = 0

    def advance(self, action, fault):
        outcome = "ok"
        if action == "grant":
            if self.fenced or self.granted or self.observed != "uncertain":
                return "rejected"
            self.granted = True
        elif action == "fence":
            self.fenced = True
        elif action == "dispatch":
            if not self.granted or self.claimed or self.observed != "uncertain":
                return "rejected"
            self.claimed = True
            if fault != "abandoned_claim":
                self.calls += 1
                if self.provider == "requires_capture":
                    self.provider = "succeeded"
                    if fault == "lost_reply":
                        outcome = "lost_reply"
        elif action == "cancel":
            if self.provider == "requires_capture":
                self.provider = "canceled"
        elif action == "observe":
            self.observed = self.provider if self.provider in {"succeeded", "canceled"} else "uncertain"
            self.capturable = 200 if self.provider == "requires_capture" else 0
        elif action == "register_after_fence":
            require(self.fenced, "invalid test: late registration before fence")
            return "rejected"
        else:
            raise ValueError(f"unknown test action: {action}")
        return outcome

    def check(self, gate, provider):
        snapshot = gate.snapshot()
        require(snapshot["closed"] == self.fenced, "fence persistence differs from oracle")
        require(snapshot["records"] == [{
            "id": PAYMENT, "amount": 200, "status": self.observed,
            "received": 200 if self.observed == "succeeded" else 0,
            "capturable": self.capturable,
        }], "journal or observations differ from oracle")
        commands = [{"id": 1, "payment_id": PAYMENT, "action": "confirm", "claimed": 1}]
        if self.granted:
            commands.append({"id": 2, "payment_id": PAYMENT, "action": "capture", "claimed": int(self.claimed)})
        require(snapshot["commands"] == commands, "authority/claim persistence differs from oracle")
        require(not snapshot["has_contract_conflicts"], "truthful simulated history acquired a conflict")
        require(snapshot["known_manifest_resolved"] == (self.fenced and self.observed != "uncertain"), "premature or missing closure")
        require(snapshot["retained_minor"] == (0 if self.observed == "canceled" else 200), "unsafe reservation release")
        require(provider.status == self.provider, "provider state differs from oracle")
        calls = provider.db.execute("SELECT action FROM calls").fetchall()
        require(calls == [("confirm",)] + [("capture",)] * self.calls, "extra or missing provider invocation")
        effects = [row[0] for row in provider.db.execute("SELECT identity FROM effects")]
        require(effects == ([PAYMENT] if self.provider == "succeeded" else []), "extra or missing paid effect")
        require(set(effects) <= {row["id"] for row in snapshot["records"]}, "effect omitted from journal")
        # A confirm right was issued during setup and remains outstanding until
        # the provider reaches a terminal state, even if capture was never sent.
        if self.provider == "requires_capture":
            require(not snapshot["known_manifest_resolved"], "outstanding authority lost")


def cases():
    for cancel in (False, True):
        actions = ("grant", "fence", "dispatch", "observe") + (("cancel",) if cancel else ())
        for order in itertools.permutations(actions):
            for fault in FAULTS:
                for restart in (False, True):
                    yield order, fault, restart


def run_case(directory, order, fault, restart, gate_type=StripeGate, projection=None):
    """Replayable case; close/reopen both databases after each action if selected."""
    require(fault in FAULTS, "unknown fault")
    gate_path, provider_path = directory / "gate.db", directory / "provider.db"
    gate = gate_type(gate_path, "schedule-epoch")
    provider = SinglePaymentProvider(provider_path)
    oracle = Oracle()
    history = []
    record = (lambda event: projection.record(event, project(gate, provider))) if projection else (lambda event: None)
    try:
        record("provider_allocate")
        gate.register(provider.observation())
        record("service_register_commit")
        require(gate.grant(PAYMENT, "confirm") == 1, "unexpected setup command identity")
        record("service_grant_confirm_commit")
        gate.dispatch(1, provider)
        record("service_dispatch_confirm")
        oracle.check(gate, provider)
        # Repeated dispatches test retries even when the scheduled dispatch was
        # too early. Final reconciliation reveals effects hidden by a lost reply.
        for action in (*order, "fence", "grant", "register_after_fence", "dispatch", "dispatch", "observe"):
            expected = oracle.advance(action, fault)
            actual = "ok"
            try:
                if action == "grant":
                    require(gate.grant(PAYMENT, "capture") == 2, "unexpected capture identity")
                elif action == "dispatch":
                    if fault == "abandoned_claim":
                        gate.claim(2)
                    else:
                        provider.lose_reply = fault == "lost_reply"
                        gate.dispatch(2, provider)
                elif action == "fence":
                    gate.fence()
                elif action == "cancel":
                    provider.cancel()
                elif action == "observe":
                    observed = provider.observation()
                    gate.observe(observed, gate.read_ticket(observed["id"]))
                elif action == "register_after_fence":
                    row = provider.observation()
                    row.update(id="pi_Late1", status="requires_payment_method", amount_received=0, amount_capturable=0)
                    gate.register(row)
            except TimeoutError:
                actual = "lost_reply"
            except (RuntimeError, sqlite3.IntegrityError):
                actual = "rejected"
            history.append({"action": action, "expected": expected, "actual": actual})
            require(actual == expected, f"{action}: expected {expected}, got {actual}")
            record(f"{action}:{actual}")
            oracle.check(gate, provider)
            if restart:
                gate.close()
                provider.db.close()
                gate = gate_type(gate_path, "schedule-epoch")
                provider = SinglePaymentProvider(provider_path)
                record("reopen")
                oracle.check(gate, provider)
        return {"order": order, "fault": fault, "restart_after_each_action": restart,
                "paid_effects": int(oracle.provider == "succeeded"),
                "outstanding_rights": int(oracle.provider == "requires_capture"),
                "resolved": gate.snapshot()["known_manifest_resolved"], "steps": len(history)}
    except Exception as exc:
        raise ValueError(json.dumps({"order": order, "fault": fault, "restart": restart,
                                    "history": history, "error": str(exc)})) from exc
    finally:
        gate.close()
        provider.db.close()


def case_certificate(name, projection, resolved):
    """Lean namespace for one case: every step, then exact closure or a live right."""
    final = projection.states[-1]
    require(resolved == (final["closed"] and not final["rights"]), "projected closure differs from service")
    return certificate(name, projection.states, projection.steps, resolved, final["effects"])


def certify(cases_, lean, workdir, batches=16):
    """Compile all case certificates against the provider-contract model."""
    root = ROOT / "formal"
    for name in ("Admission", "StripeGate"):
        (workdir / (name + ".lean")).write_bytes((root / (name + ".lean")).read_bytes())
    env = dict(os.environ, LEAN_PATH=str(workdir))
    for name in ("Admission", "StripeGate"):
        built = subprocess.run([str(lean), "-o", name + ".olean", name + ".lean"], cwd=workdir,
                               env=env, capture_output=True, text=True, timeout=300)
        require(built.returncode == 0, built.stdout + built.stderr)
    header = "import StripeGate\n\nopen TrustBoundAdmission TrustBoundStripeGate"
    files = []
    for index in range(batches):
        bodies = []
        for name, text in cases_[index::batches]:
            bodies.append(text.replace("import StripeGate\n\nopen TrustBoundAdmission TrustBoundStripeGate\n\n", "", 1))
        path = workdir / f"Schedules{index}.lean"
        path.write_text(header + "\n\n" + "\n".join(bodies))
        files.append(path)

    def compile_batch(path):
        result = subprocess.run([str(lean), path.name], cwd=workdir, env=env,
                                capture_output=True, text=True, timeout=1800)
        output = result.stdout + result.stderr
        path.with_suffix(".log").write_text(output)
        return path.name, result.returncode, output

    with ThreadPoolExecutor(max_workers=min(8, os.cpu_count() or 1)) as pool:
        compiled = list(pool.map(compile_batch, files))
    for name, code, output in compiled:
        require(code == 0 and "sorryAx" not in output and "error:" not in output, f"{name} rejected:\n{output[:4000]}")
        for line in output.splitlines():
            if "depends on axioms" in line:
                axioms = line.split("[", 1)[1].rstrip("]").split(", ")
                require(set(axioms) <= {"propext", "Quot.sound"}, line)
    accepted = sum(output.count("'case") for _, _, output in compiled)
    # Negative controls: histories that violate the contract must be rejected.
    rejected = 0
    for name, sequence in (("invalid_paid_without_grant", ["allocate", "register", "fence", "paid"]),
                           ("invalid_paid_after_cancel", ["allocate", "register", "dispatch", "fence", "canceled", "paid"])):
        projection = Projection()
        for kind in sequence:
            projection.steps.append({"model_step": kind, "identity": None if kind == "fence" else MODEL_ID})
            projection.states.append(advance(projection.states[-1], kind, None if kind == "fence" else MODEL_ID))
        path = workdir / (name + ".lean")
        path.write_text(certificate(name, projection.states, projection.steps, True, [MODEL_ID]))
        _, code, output = compile_batch(path)
        require(code != 0 and "error:" in output, f"{name} was accepted")
        rejected += 1
    return {"lean_batches": len(files), "lean_accepted_theorem_reports": accepted,
            "lean_invalid_controls_rejected": rejected}


def run_suite(lean=None):
    results, certificates = [], []
    with tempfile.TemporaryDirectory(prefix="trustbound-schedule-lean-") as workdir:
        for number, (order, fault, restart) in enumerate(cases()):
            projection = Projection() if lean else None
            with tempfile.TemporaryDirectory(prefix="trustbound-schedule-") as directory:
                result = run_case(Path(directory), order, fault, restart, projection=projection)
            if projection:
                result["projected_transitions"] = len(projection.steps)
                certificates.append((f"case{number}", case_certificate(f"case{number}", projection, result["resolved"])))
            results.append(result)
        require(len(results) == 864, "incomplete generated schedule set")
        report = {"checks_passed": True, "generated_cases": len(results),
                  "resolved_cases": sum(case["resolved"] for case in results),
                  "unresolved_cases": sum(not case["resolved"] for case in results),
                  "lean_certified_cases": 0, "lean_projected_transitions": 0}
        if lean:
            lean_result = certify(certificates, Path(lean).resolve(), Path(workdir))
            # Each case reports two theorems: its recorded run, and closure or a live right.
            require(lean_result["lean_accepted_theorem_reports"] == 2 * len(results), "missing Lean certificates")
            report.update(lean_result, lean_certified_cases=len(results),
                          lean_projected_transitions=sum(case["projected_transitions"] for case in results))
    report.update({
        "scope": "All 4! or 5! permutations of one-payment actions, three dispatch modes, with/without restart after every action. With --lean, each executed history is projected into the provider-contract model and checked in Lean; the projection is trusted and concurrent executions are not covered.",
        "cases": results})
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--lean", type=Path, help="Lean 4.19.0 binary; certifies every projected history")
    args = parser.parse_args()
    report = write_report(args.output, lambda: run_suite(args.lean))
    print(json.dumps({key: report[key] for key in ("checks_passed", "generated_cases", "resolved_cases", "unresolved_cases", "lean_certified_cases", "lean_projected_transitions")}))


if __name__ == "__main__":
    main()
