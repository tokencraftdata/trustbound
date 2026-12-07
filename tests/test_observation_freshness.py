"""Read tickets order already-fetched and cached rows without the journal lock."""
import pytest

from trustbound.credential_service import intent
from trustbound.stripe_gate import ReadTicket, StaleObservation, StripeGate


def paid(received=200, status="succeeded"):
    return {**intent(status), "amount_received": received, "amount_capturable": 0}


def pending():
    return {**intent("requires_capture"), "amount_capturable": 200}


def gate_with_claimed_capture(tmp_path, name="gate.db"):
    gate = StripeGate(tmp_path / name, "epoch")
    gate.register(intent())
    gate.claim(gate.grant("pi_Boundary1", "capture"))
    gate.fence()
    return gate


@pytest.mark.parametrize("terminal", ["succeeded", "canceled"])
def test_stale_pending_row_is_refused_without_conflict(tmp_path, terminal):
    gate = gate_with_claimed_capture(tmp_path)
    old = gate.read_ticket("pi_Boundary1")
    stale_row = pending()
    gate.observe(paid() if terminal == "succeeded" else intent("canceled"),
                 gate.read_ticket("pi_Boundary1"))
    with pytest.raises(StaleObservation, match="stale_observation"):
        gate.observe(stale_row, old)
    state = gate.snapshot()
    assert state["known_manifest_resolved"] and not state["has_contract_conflicts"]
    assert state["records"][0]["status"] == terminal
    gate.close()


def test_current_ticket_still_detects_provider_regression(tmp_path):
    gate = gate_with_claimed_capture(tmp_path)
    gate.observe(paid(), gate.read_ticket("pi_Boundary1"))
    # Issued after the terminal row was applied, so this read was served later.
    with pytest.raises(RuntimeError, match="terminal_observation_changed"):
        gate.observe(pending(), gate.read_ticket("pi_Boundary1"))
    state = gate.snapshot()
    assert state["has_contract_conflicts"] and not state["known_manifest_resolved"]
    gate.close()


def test_stale_ticket_does_not_hide_contradictory_terminal(tmp_path):
    gate = gate_with_claimed_capture(tmp_path)
    old = gate.read_ticket("pi_Boundary1")
    gate.observe(paid(), gate.read_ticket("pi_Boundary1"))
    with pytest.raises(RuntimeError, match="terminal_observation_changed"):
        gate.observe(intent("canceled"), old)
    assert gate.snapshot()["contract_conflicts"] == [
        {"payment_id": "pi_Boundary1", "reason": "terminal_observation_changed"}]
    gate.close()


def test_stale_partial_receipt_is_refused_but_current_one_conflicts(tmp_path):
    gate = gate_with_claimed_capture(tmp_path)
    old = gate.read_ticket("pi_Boundary1")
    gate.observe(paid(100, "processing"), gate.read_ticket("pi_Boundary1"))
    with pytest.raises(StaleObservation):
        gate.observe(pending(), old)
    assert not gate.snapshot()["has_contract_conflicts"]
    with pytest.raises(RuntimeError, match="received_amount_regressed"):
        gate.observe(pending(), gate.read_ticket("pi_Boundary1"))
    gate.close()


def test_stale_ticket_still_applies_progress_and_duplicates(tmp_path):
    gate = gate_with_claimed_capture(tmp_path)
    old = gate.read_ticket("pi_Boundary1")
    gate.observe(pending(), gate.read_ticket("pi_Boundary1"))
    gate.observe(pending(), old)  # identical row: no-op, not stale
    # Not an earlier state: the provider may have served this read later.
    gate.observe(paid(), old)
    state = gate.snapshot()
    assert state["known_manifest_resolved"] and not state["has_contract_conflicts"]
    gate.close()


def test_cached_response_keeps_ticket_of_original_read(tmp_path):
    gate = gate_with_claimed_capture(tmp_path)
    cache = {"pi_Boundary1": (pending(), gate.read_ticket("pi_Boundary1"))}
    gate.reconcile("pi_Boundary1", lambda _: intent("canceled"))
    with pytest.raises(StaleObservation):
        gate.observe(*cache["pi_Boundary1"])
    assert gate.snapshot()["known_manifest_resolved"]
    gate.close()


def test_ticket_version_survives_restart(tmp_path):
    gate = gate_with_claimed_capture(tmp_path)
    old = gate.read_ticket("pi_Boundary1")
    gate.observe(paid(), gate.read_ticket("pi_Boundary1"))
    gate.close()
    reopened = StripeGate(tmp_path / "gate.db", "epoch")
    assert reopened.read_ticket("pi_Boundary1").version == old.version + 1
    with pytest.raises(StaleObservation):
        reopened.observe(pending(), old)
    assert reopened.snapshot()["known_manifest_resolved"]
    reopened.close()


@pytest.mark.parametrize("change", [{"version": 1}, {"version": -1}, {"epoch": "other"}])
def test_invalid_ticket_is_rejected_without_state_change(tmp_path, change):
    gate = gate_with_claimed_capture(tmp_path)
    ticket = gate.read_ticket("pi_Boundary1")
    forged = ReadTicket(**{**ticket.__dict__, **change})
    with pytest.raises(ValueError, match="invalid_read_ticket"):
        gate.observe(paid(), forged)
    state = gate.snapshot()
    assert state["records"][0]["status"] == "uncertain" and not state["has_contract_conflicts"]
    gate.close()


def test_ticket_binds_row_identity(tmp_path):
    gate = StripeGate(tmp_path / "gate.db", "epoch")
    gate.register(intent())
    gate.register({**intent(), "id": "pi_Other"})
    with pytest.raises(ValueError, match="observation_identity_mismatch"):
        gate.observe(paid(), gate.read_ticket("pi_Other"))
    assert gate.snapshot()["contract_conflicts"] == [
        {"payment_id": "pi_Other", "reason": "observation_identity_mismatch"}]
    gate.close()


def test_unknown_payment_has_no_ticket(tmp_path):
    gate = StripeGate(tmp_path / "gate.db", "epoch")
    with pytest.raises(ValueError, match="unknown_payment"):
        gate.read_ticket("pi_Missing")
    gate.close()


def test_scope_mismatch_conflicts_even_when_stale(tmp_path):
    gate = gate_with_claimed_capture(tmp_path)
    old = gate.read_ticket("pi_Boundary1")
    gate.observe(paid(), gate.read_ticket("pi_Boundary1"))
    with pytest.raises(ValueError, match="observation_scope_mismatch"):
        gate.observe({**pending(), "amount": 201}, old)
    assert gate.snapshot()["has_contract_conflicts"]
    gate.close()
