"""Run the formal core, service tests and trace audits with one local command."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import xml.etree.ElementTree as ET

if __package__:
    from .build_reviewer_artifact import FILES, verify_manifest
    from .find_lean import find_lean
else:
    from build_reviewer_artifact import FILES, verify_manifest
    from find_lean import find_lean

ROOT = Path(__file__).resolve().parents[1]
SERVICE_TESTS = (
    "tests/test_gate_observation_integrity.py", "tests/test_stripe_gate.py",
    "tests/test_dispatch_crashes.py", "tests/test_credential_service.py",
    "tests/test_trace_evidence.py", "tests/test_reviewer_artifact.py",
    "tests/test_generated_schedules.py", "tests/test_robotics_halt.py",
    "tests/test_agent_behaviors.py", "tests/test_concurrent_clients.py",
    "tests/test_reconciliation_ordering.py", "tests/test_observation_freshness.py",
    "tests/test_reconcile_traces.py",
)


def validate_dependencies(root: Path) -> dict[str, str]:
    dependencies = {}
    for line in (root / "requirements-reviewer.txt").read_text().splitlines():
        if not line or line.startswith("#"):
            continue
        name, expected = line.split("==")
        actual = importlib.metadata.version(name)
        if actual != expected:
            raise SystemExit(f"Install requirements-reviewer.txt: {name} must be {expected}, found {actual}")
        dependencies[name] = actual
    return dependencies


def job_commands(lean: Path, output: Path) -> dict[str, list[str]]:
    return {
        "core": ["scripts/reproduce_core_claim.py", "--lean", str(lean), "--output", str(output / "core")],
        "service_tests": ["-m", "pytest", "-q", "-p", "no:cacheprovider", *SERVICE_TESTS,
                          "--junitxml", str(output / "service-tests.xml")],
        "traces": ["research/service_refinement/check_traces.py", "--lean", str(lean),
                   "--output", str(output / "traces")],
        "exported_trace_audit": ["scripts/check_trace_evidence.py", "--traces",
                                 str(output / "traces/traces.json"), "--output", str(output / "exported-trace-audit.json")],
        "reference_trace_audit": ["scripts/check_trace_evidence.py", "--traces",
                                  "research/service_refinement/evidence/traces.json", "--output",
                                  str(output / "reference-trace-audit.json")],
        "generated_schedules": ["research/service_refinement/check_schedules.py", "--lean", str(lean),
                                "--output", str(output / "generated-schedules.json")],
        "robotics_halt_schedules": ["research/robotics/check_halt_schedules.py", "--lean", str(lean),
                                    "--output", str(output / "robotics-halt-schedules.json")],
        "agent_behaviors": ["research/agent_behaviors/evaluate.py", "--output",
                            str(output / "agent-behaviors.json")],
        "concurrent_clients": ["research/concurrent_clients/evaluate.py", "--output",
                               str(output / "concurrent-clients.json")],
        "reconciliation_traces": ["research/concurrent_clients/check_reconcile_traces.py", "--lean", str(lean),
                                  "--output", str(output / "reconciliation-traces.json")],
    }


def _log_text(value: str | bytes | None) -> str:
    return value.decode("utf-8", errors="replace") if isinstance(value, bytes) else value or ""


def run_job(name: str, arguments: list[str], output: Path, env: dict[str, str],
            records: dict, *, timeout: float = 600) -> None:
    """Keep partial output and command metadata even when a child times out."""
    command = [sys.executable, *arguments]
    record = {"command": command, "exit_code": None}
    records[name] = record
    log = output / f"{name}.log"
    try:
        result = subprocess.run(command, cwd=ROOT, env=env, capture_output=True,
                                text=True, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        log.write_text(_log_text(exc.stdout) + _log_text(exc.stderr))
        record.update(timed_out=True, timeout_seconds=timeout)
        raise RuntimeError(f"{name} timed out; inspect {name}.log") from exc
    log.write_text(result.stdout + result.stderr)
    record["exit_code"] = result.returncode
    print(f"{name}: exit {result.returncode}", flush=True)
    if result.returncode:
        raise RuntimeError(f"{name} failed; inspect {name}.log")


def collect_results(output: Path, root: Path, source_hashes: dict[str, str]) -> dict:
    core = json.loads((output / "core/summary.json").read_text())
    traces = json.loads((output / "traces/summary.json").read_text())
    schedules = json.loads((output / "generated-schedules.json").read_text())
    agents = json.loads((output / "agent-behaviors.json").read_text())
    robotics = json.loads((output / "robotics-halt-schedules.json").read_text())
    if (robotics["checks_passed"] is not True or robotics["generated_cases"] != 960
            or robotics["lean_certified_cases"] != 960 or robotics["lean_invalid_controls_rejected"] != 2):
        raise RuntimeError("incomplete robotics halt schedule run")
    concurrent = json.loads((output / "concurrent-clients.json").read_text())
    reconciliation = json.loads((output / "reconciliation-traces.json").read_text())
    if (reconciliation["checks_passed"] is not True or reconciliation["lean_certified_histories"] != 36
            or reconciliation["stale_refusals"] != 12 or reconciliation["lean_invalid_controls_rejected"] != 1):
        raise RuntimeError("incomplete reconciliation trace run")
    if concurrent["checks_passed"] is not True or concurrent["generated_cases"] != 96:
        raise RuntimeError("incomplete concurrent-worker run")
    if (schedules["checks_passed"] is not True or schedules["generated_cases"] != 864
            or schedules["lean_certified_cases"] != 864 or schedules["lean_invalid_controls_rejected"] != 2):
        raise RuntimeError("incomplete generated schedule run")
    if core["checks_passed"] is not True or traces["checks_passed"] is not True:
        raise RuntimeError("a component did not report successful checks")
    if agents["checks_passed"] is not True or agents["generated_cases"] != 40:
        raise RuntimeError("incomplete agent behavior run")
    suites = list(ET.parse(output / "service-tests.xml").getroot().iter("testsuite"))
    counts = {key: sum(int(suite.get(key, "0")) for suite in suites)
              for key in ("tests", "failures", "errors", "skipped")}
    if counts["tests"] < 170 or any(counts[key] for key in ("failures", "errors", "skipped")):
        raise RuntimeError(f"incomplete service test run: {counts}")
    if any(hashlib.sha256((root / name).read_bytes()).hexdigest() != digest
           for name, digest in source_hashes.items()):
        raise RuntimeError("selected sources changed during the run")
    return {
        "checks_passed": True, "service_test_counts": counts,
        "generated_schedule_results": {key: schedules[key] for key in (
            "generated_cases", "resolved_cases", "unresolved_cases", "lean_certified_cases",
            "lean_projected_transitions", "lean_invalid_controls_rejected")},
        "robotics_halt_results": {key: robotics[key] for key in (
            "generated_cases", "resolved_cases", "unresolved_cases", "cases_with_effects_after_fence",
            "flushed_commands", "late_deliveries_refused", "lean_certified_cases",
            "lean_projected_transitions", "lean_invalid_controls_rejected")},
        "agent_behavior_results": {key: agents[key] for key in (
            "generated_cases", "resolved_after_agent", "resolved_after_operator",
            "pending_after_operator", "max_capture_invocations_per_case", "max_paid_effects_per_case")},
        "concurrent_client_results": {key: concurrent[key] for key in (
            "generated_cases", "resolved_cases", "pending_cases", "stale_read_conflict_cases",
            "stale_observations_rejected",
            "conflict_free_concurrent_reconciliation", "max_capture_invocations_per_identity",
            "max_paid_effects_per_identity")},
        "reconciliation_trace_results": {key: reconciliation[key] for key in (
            "executed_cases", "projected_payment_histories", "projected_steps", "stale_refusals",
            "lean_certified_histories", "lean_invalid_controls_rejected")},
        "core_results": {key: core[key] for key in (
            "exported_results_checked", "premise_removal_mutations_rejected", "baseline_records", "baseline_test_counts")},
        "trace_results": {key: traces[key] for key in (
            "executed_service_traces", "projected_steps", "closed_trace_instances",
            "unresolved_trace_instances", "invalid_trace_inputs_rejected", "projection_audit_passed")},
    }


def write_summary(output: Path, report: dict) -> None:
    report["finished_at_utc"] = datetime.now(timezone.utc).isoformat()
    report["logs_sha256"] = {str(path.relative_to(output)): hashlib.sha256(path.read_bytes()).hexdigest()
                             for path in output.rglob("*.log")}
    (output / "summary.json").write_text(json.dumps(report, indent=2) + "\n")


def main():
    if not __debug__:
        raise SystemExit("Assertions must be enabled; do not use python -O or PYTHONOPTIMIZE.")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lean", type=Path,
                        help="Lean 4.19.0 binary; default: TRUSTBOUND_LEAN, then elan, then PATH")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if sys.version_info < (3, 11) or sys.platform not in {"linux", "darwin"}:
        raise SystemExit("The reviewer workflow requires Python 3.11+ on Linux or macOS.")
    dependencies = validate_dependencies(ROOT)
    lean, version = find_lean(args.lean)
    print(f"lean: {lean} ({version})", flush=True)
    manifest = verify_manifest(ROOT) if (ROOT / "ARTIFACT_MANIFEST.json").exists() else None
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    source_hashes = {name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest() for name in FILES}
    report = {
        "checks_passed": False, "started_at_utc": datetime.now(timezone.utc).isoformat(),
        "python": platform.python_version(), "platform": platform.platform(), "lean": version,
        "dependencies": dependencies, "source_sha256": source_hashes,
        "artifact_content_id": manifest["content_id"] if manifest else None,
        "jobs": {}, "provider_requests": 0,
        "universal_implementation_refinement": False, "deployment_assumptions_established": False,
        "scope": "Conditional model proofs, selected service tests, bounded schedules, scripted clients, bounded concurrent-worker checks (including serialized provider reconciliation) and finite supplied-evidence consistency checks.",
    }
    env = dict(os.environ, PYTHONPATH=str(ROOT / "src"), PYTHONNOUSERSITE="1",
               PYTEST_DISABLE_PLUGIN_AUTOLOAD="1", PYTHONDONTWRITEBYTECODE="1")
    try:
        for name, arguments in job_commands(lean, output).items():
            run_job(name, arguments, output, env, report["jobs"], timeout=1500)
        report.update(collect_results(output, ROOT, source_hashes))
    except Exception as exc:
        report["error"] = f"{type(exc).__name__}: {exc}"
    write_summary(output, report)
    print(json.dumps({key: report.get(key) for key in ("checks_passed", "core_results", "service_test_counts", "trace_results", "generated_schedule_results", "agent_behavior_results", "concurrent_client_results", "reconciliation_trace_results", "error")}))
    raise SystemExit(0 if report["checks_passed"] else 1)


if __name__ == "__main__":
    main()
