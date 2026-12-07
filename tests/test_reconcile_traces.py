"""Projection of recorded reconciliation events into the Lean model's steps."""
import pytest

from research.concurrent_clients.check_reconcile_traces import certificate, project

P = "pi_Concurrent1"


def ev(sequence, kind, **fields):
    return {"sequence": sequence, "kind": kind, "identity": P, **fields}


def overtaken_read():
    return [ev(0, "ticket", gate_version=1), ev(1, "serve", read=0, status="requires_capture"),
            ev(2, "settle", status="succeeded"), ev(3, "ticket", gate_version=1),
            ev(4, "serve", read=3, status="succeeded"),
            ev(5, "apply", read=3, status="succeeded", verdict="applied", gate_recorded="succeeded"),
            ev(6, "apply", read=0, status="requires_capture", verdict="StaleObservation",
               gate_recorded="succeeded")]


def test_overtaken_read_projects_to_a_stale_refusal():
    states, steps = project(overtaken_read(), P)
    assert [s[0] for s in steps] == ["ticket", "serve", "settle", "ticket", "serve", "apply", "apply"]
    assert steps[-1] == ("apply", 0, 0, "pending")
    assert states[-1] == ("paid", "paid", 1, False, [])
    text = certificate("h", states, steps)
    assert text.count("theorem step") == len(steps) and "truthful_reads_no_conflict" in text


def test_read_older_than_provider_state_is_unprojectable():
    events = overtaken_read()
    events[4] = ev(4, "serve", read=3, status="requires_capture")
    with pytest.raises(ValueError, match="differs from provider state"):
        project(events, P)


def test_gate_verdict_must_match_model():
    events = overtaken_read()
    events[6] = dict(events[6], verdict="applied")
    with pytest.raises(ValueError, match="model verdict"):
        project(events, P)
