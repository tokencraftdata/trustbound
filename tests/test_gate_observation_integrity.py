import json
import sqlite3

import pytest

from trustbound.credential_service import CommandService, intent
from trustbound.stripe_gate import StripeGate


@pytest.mark.parametrize("command_state", ["absent", "unclaimed_capture", "claimed_confirm", "other_payment"])
def test_paid_report_requires_own_claimed_capture(tmp_path, command_state):
    path = tmp_path / "gate.db"
    gate = StripeGate(path, "epoch")
    gate.register(intent())
    if command_state == "unclaimed_capture":
        gate.grant("pi_Boundary1", "capture")
    elif command_state == "claimed_confirm":
        gate.claim(gate.grant("pi_Boundary1", "confirm"))
    elif command_state == "other_payment":
        gate.register({**intent(), "id": "pi_Other"})
        gate.claim(gate.grant("pi_Other", "capture"))
    gate.fence()
    with pytest.raises(RuntimeError, match="paid_without_claimed_capture"):
        observed = intent("succeeded")
        gate.observe(observed, gate.read_ticket(observed["id"]))
    gate.close()
    reopened = StripeGate(path, "epoch")
    state = reopened.snapshot()
    assert state["has_contract_conflicts"] and not state["known_manifest_resolved"]
    assert not state["deployment_completeness_proved"]
    assert state["records"][0]["status"] == "uncertain"
    reopened.close()


def test_valid_capture_report_and_duplicate_observation(tmp_path):
    gate = StripeGate(tmp_path / "gate.db", "epoch")
    gate.register(intent())
    gate.claim(gate.grant("pi_Boundary1", "capture"))
    gate.fence()
    observed = intent("succeeded")
    gate.observe(observed, gate.read_ticket(observed["id"]))
    observed = intent("succeeded")
    gate.observe(observed, gate.read_ticket(observed["id"]))
    state = gate.snapshot()
    assert state["known_manifest_resolved"] and not state["has_contract_conflicts"]
    assert state["retained_minor"] == 200
    gate.close()


@pytest.mark.parametrize("conflicting", [intent("succeeded"), intent("processing"), {**intent("canceled"), "amount": 201}])
def test_terminal_conflict_survives_restart_and_matching_report(tmp_path, conflicting):
    path = tmp_path / "gate.db"
    gate = StripeGate(path, "epoch")
    gate.register(intent())
    observed = intent("canceled")
    gate.observe(observed, gate.read_ticket(observed["id"]))
    gate.fence()
    assert gate.snapshot()["known_manifest_resolved"]
    with pytest.raises((ValueError, RuntimeError)):
        observed = conflicting
        gate.observe(observed, gate.read_ticket(observed["id"]))
    gate.close()
    gate = StripeGate(path, "epoch")
    observed = intent("canceled")
    gate.observe(observed, gate.read_ticket(observed["id"]))
    state = gate.snapshot()
    assert state["has_contract_conflicts"] and not state["known_manifest_resolved"]
    assert state["retained_minor"] == 200
    gate.close()


def test_conflicted_payment_cannot_gain_or_claim_commands(tmp_path):
    gate = StripeGate(tmp_path / "gate.db", "epoch")
    gate.register(intent())
    command = gate.grant("pi_Boundary1", "capture")
    with pytest.raises(RuntimeError, match="paid_without_claimed_capture"):
        observed = intent("succeeded")
        gate.observe(observed, gate.read_ticket(observed["id"]))
    with pytest.raises(RuntimeError, match="payment_contract_conflict"):
        gate.grant("pi_Boundary1", "confirm")
    with pytest.raises(RuntimeError, match="payment_contract_conflict"):
        gate.claim(command)
    gate.close()


def test_conflict_is_visible_through_request_only_interface(tmp_path):
    gate = StripeGate(tmp_path / "gate.db", "epoch")
    gate.register(intent())
    gate.fence()

    class ContradictoryProvider:
        def retrieve(self, _):
            return intent("succeeded")

    service = CommandService(gate, ContradictoryProvider())
    assert not service.handle(b'{"op":"reconcile"}')["ok"]
    reply = service.handle(b'{"op":"snapshot"}')["result"]
    assert reply["has_contract_conflicts"] and not reply["known_manifest_resolved"]
    assert "pi_Boundary1" not in json.dumps(reply)
    gate.close()


def test_legacy_paid_row_without_provenance_cannot_resolve(tmp_path):
    path = tmp_path / "gate.db"
    # A stored terminal status alone does not establish capture provenance.
    with sqlite3.connect(path) as db:
        db.executescript("""
        CREATE TABLE epoch(id TEXT PRIMARY KEY, closed INTEGER NOT NULL);
        CREATE TABLE payment(id TEXT PRIMARY KEY, amount INTEGER NOT NULL,
          status TEXT NOT NULL, received INTEGER NOT NULL, capturable INTEGER NOT NULL);
        CREATE TABLE command(id INTEGER PRIMARY KEY, payment_id TEXT NOT NULL,
          action TEXT NOT NULL, claimed INTEGER NOT NULL DEFAULT 0, UNIQUE(payment_id, action));
        INSERT INTO epoch VALUES ('epoch', 1);
        INSERT INTO payment VALUES ('pi_Boundary1', 200, 'succeeded', 200, 0);
        """)
    gate = StripeGate(path, "epoch")
    state = gate.snapshot()
    assert state["has_contract_conflicts"] and not state["known_manifest_resolved"]
    gate.close()


@pytest.mark.parametrize("first_status", ["succeeded", "processing"])
@pytest.mark.parametrize("later_status,received", [("canceled", 0), ("processing", 0), ("processing", 50)])
@pytest.mark.parametrize("restart_before_conflict", [False, True])
def test_positive_receipt_cannot_be_erased_by_a_later_observation(
    tmp_path, first_status, later_status, received, restart_before_conflict,
):
    path = tmp_path / "gate.db"
    gate = StripeGate(path, "epoch")
    gate.register(intent())
    gate.claim(gate.grant("pi_Boundary1", "capture"))
    gate.fence()
    observed = {**intent(first_status), "amount_received": 100, "amount_capturable": 0}
    gate.observe(observed, gate.read_ticket(observed["id"]))
    assert gate.snapshot()["records"][0]["received"] == 100
    if restart_before_conflict:
        gate.close()
        gate = StripeGate(path, "epoch")
    with pytest.raises(RuntimeError, match="received_amount_regressed"):
        observed = {**intent(later_status), "amount_received": received, "amount_capturable": 0}
        gate.observe(observed, gate.read_ticket(observed["id"]))
    gate.close()
    reopened = StripeGate(path, "epoch")
    try:
        snapshot = reopened.snapshot()
        assert snapshot["records"][0]["received"] == 100
        assert snapshot["has_contract_conflicts"]
        assert not snapshot["known_manifest_resolved"]
        assert snapshot["retained_minor"] == 200
        assert {"payment_id": "pi_Boundary1", "reason": "received_amount_regressed"} in snapshot["contract_conflicts"]
        # A subsequent complete receipt does not clear committed contradictory evidence.
        observed = intent("succeeded")
        reopened.observe(observed, reopened.read_ticket(observed["id"]))
        assert reopened.snapshot()["has_contract_conflicts"]
        assert not reopened.snapshot()["known_manifest_resolved"]
    finally:
        reopened.close()


def test_matching_or_increasing_received_amount_remains_observable(tmp_path):
    gate = StripeGate(tmp_path / "gate.db", "epoch")
    try:
        gate.register(intent())
        gate.claim(gate.grant("pi_Boundary1", "capture"))
        gate.fence()
        partial = {**intent("processing"), "amount_received": 100, "amount_capturable": 0}
        observed = partial
        gate.observe(observed, gate.read_ticket(observed["id"]))
        observed = partial
        gate.observe(observed, gate.read_ticket(observed["id"]))
        assert not gate.snapshot()["known_manifest_resolved"]
        observed = intent("succeeded")
        gate.observe(observed, gate.read_ticket(observed["id"]))
        assert gate.snapshot()["records"][0]["received"] == 200
        assert not gate.snapshot()["has_contract_conflicts"]
    finally:
        gate.close()
