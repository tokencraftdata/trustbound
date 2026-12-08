"""Check the reconciliation model and its composition with exact closure."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import subprocess
import os
import tempfile


def main():
    if not __debug__:
        raise SystemExit("Assertions must be enabled; do not use python -O or PYTHONOPTIMIZE.")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lean", default="lean")
    parser.add_argument("--output", type=Path, default=Path("results/formal_reconcile"))
    args = parser.parse_args()
    source = Path(__file__).with_name("Reconcile.lean")
    composition = source.with_name("Composition.lean")
    dependencies = [source.with_name(n + ".lean") for n in ("Admission", "StripeGate")]
    code = source.read_text()
    glue = composition.read_text()
    for text in (code, glue):
        stripped = re.sub(r"/-.*?-/|--[^\n]*", "", text, flags=re.S)
        assert not re.search(r"\b(sorry|axiom|unsafe|native_decide)\b", stripped)
    version = subprocess.run([args.lean, "--version"], capture_output=True, text=True, check=True).stdout.strip()
    assert "version 4.19.0," in version
    args.output.mkdir(parents=True, exist_ok=True)
    exports = ["truthful_reads_no_conflict", "recorded_terminal_truthful",
               "contradiction_raises_conflict", "stale_refused", "conflict_sticky",
               "conflict_blocks_closure", "ticketless_false_conflict"]
    mutations = {
        # Without the stale rule, an overtaken truthful read raises a false conflict.
        "no_stale_refusal": (
            "  t < s.version ∧ r = .pending ∧ s.recorded ≠ .pending",
            "  False"),
        # Refusing older-looking rows without checking the ticket hides regressions.
        "stale_without_ticket": (
            "  t < s.version ∧ r = .pending ∧ s.recorded ≠ .pending",
            "  r = .pending ∧ s.recorded ≠ .pending"),
        # A read served with a value older than the provider state is not truthful.
        "untruthful_serve": (
            "Step s { s with reads := pre ++ ⟨t, some s.prov⟩ :: post }",
            "Step s { s with reads := pre ++ ⟨t, some .pending⟩ :: post }"),
        # A ticket taken after a newer version than the record exists is invalid.
        "ticket_ahead_of_version": (
            "Step s { s with reads := ⟨s.version, none⟩ :: s.reads }",
            "Step s { s with reads := ⟨s.version + 1, none⟩ :: s.reads }"),
    }
    glue_exports = ["reconciled_reports_truthful", "reconciled_payments_close"]
    glue_mutations = {
        # Without coupling payments to effects, reconciled reports need not be truthful.
        "uncoupled_effects": ("    ((rec id).prov = .paid ↔ id ∈ s.core.effects) ∧\n", "    True ∧\n"),
        # Without coupling terminality, a reconciled payment may still hold a right.
        "uncoupled_terminal": ("    ((rec id).prov ≠ .pending → id ∈ s.terminal)\n", "    True\n"),
    }
    outcomes = {}
    with tempfile.TemporaryDirectory(prefix="reconcile-") as temp:
        checked = subprocess.run([args.lean, str(source)], capture_output=True, text=True)
        log = checked.stdout + checked.stderr
        (args.output / "reconcile-check.log").write_text(log)
        assert checked.returncode == 0 and not any(x in log for x in ("sorryAx", "warning:", "error:"))
        assert re.findall(r"'TrustBoundReconcile\.([^']+)'", log) == exports
        for deps in re.findall(r"depends on axioms: \[([^]]*)\]", log):
            assert set(deps.split(", ")) <= {"propext", "Quot.sound"}
        for name, (before, after) in mutations.items():
            assert code.count(before) == 1, name
            path = Path(temp) / (name + ".lean")
            path.write_text(code.replace(before, after, 1))
            trial = subprocess.run([args.lean, str(path)], capture_output=True, text=True)
            output = (trial.stdout + trial.stderr).replace(str(path), path.name)
            (args.output / (name + ".log")).write_text(output)
            rejected = trial.returncode != 0 and "error:" in output
            assert rejected, name
            outcomes[name] = {"proof_rejected": rejected, "exit_code": trial.returncode}
        # Composition with the admission and provider-contract models.
        env = dict(os.environ, LEAN_PATH=temp)
        for dependency in (*dependencies, source):
            (Path(temp) / dependency.name).write_text(dependency.read_text())
            built = subprocess.run([args.lean, "-o", dependency.stem + ".olean", dependency.name],
                                   capture_output=True, text=True, env=env, cwd=temp)
            assert built.returncode == 0, built.stdout + built.stderr
        checked_glue = subprocess.run([args.lean, str(composition)], capture_output=True, text=True, env=env)
        glue_log = checked_glue.stdout + checked_glue.stderr
        (args.output / "composition-check.log").write_text(glue_log)
        assert checked_glue.returncode == 0 and not any(x in glue_log for x in ("sorryAx", "warning:", "error:"))
        assert re.findall(r"'TrustBoundComposition\.([^']+)'", glue_log) == glue_exports
        for deps in re.findall(r"depends on axioms: \[([^]]*)\]", glue_log):
            assert set(deps.split(", ")) <= {"propext", "Quot.sound"}
        for name, (before, after) in glue_mutations.items():
            assert glue.count(before) == 1, name
            path = Path(temp) / (name + ".lean")
            path.write_text(glue.replace(before, after, 1))
            trial = subprocess.run([args.lean, str(path)], capture_output=True, text=True, env=env)
            output = (trial.stdout + trial.stderr).replace(str(path), path.name)
            (args.output / (name + ".log")).write_text(output)
            rejected = trial.returncode != 0 and "error:" in output
            assert rejected, name
            outcomes[name] = {"proof_rejected": rejected, "exit_code": trial.returncode}
    summary = {"checked_at_utc": datetime.now(timezone.utc).isoformat(), "lean": version,
               "sources_sha256": {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                                  for p in (source, composition, Path(__file__))},
               "check_exit_code": checked.returncode, "exported_theorems": exports + glue_exports,
               "mutations": outcomes, "service_implementation_verified": False,
               "scope": "one payment per reconciliation model; amounts abstracted to pending, paid and canceled; truthful reads served after their tickets; composition with exact closure assumes each model tracks its payment's provider-contract state; the Python observe/reconcile code is not proved to refine these models"}
    (args.output / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
