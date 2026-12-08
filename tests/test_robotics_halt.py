"""Robotics instance: command gate, simulated controller and halt-schedule oracle."""
import pytest

from research.robotics.check_halt_schedules import (
    ACTIONS, FAULTS, RobotProjection, cases, run_case)
from research.robotics.controller import ActuatorController
from research.service_refinement.check_traces import certificate
from trustbound.command_gate import CommandGate


@pytest.mark.parametrize("fault", FAULTS)
@pytest.mark.parametrize("restart", [False, True])
def test_representative_halt_schedules(tmp_path, fault, restart):
    result = run_case(tmp_path, ("dispatch2", "fence", "tick", "dispatch3", "observe"), fault, restart)
    # Halting with a lost flush leaves command 2 queued and command 3 unsent: closure withheld.
    assert result["resolved"] == (fault != "lost_flush")


def test_schedule_space_is_complete_for_declared_bound():
    schedules = list(cases())
    assert len(schedules) == len(set(schedules)) == 960
    assert {frozenset(order) for order, _, _ in schedules} == {frozenset(ACTIONS)}


@pytest.mark.parametrize("fault", FAULTS)
def test_projection_certificate_matches_outcome(tmp_path, fault):
    projection = RobotProjection()
    result = run_case(tmp_path, ("fence", "tick", "dispatch2", "dispatch3", "observe"), fault, True, projection)
    kinds = [step["model_step"] for step in projection.steps]
    assert kinds[:9] == ["allocate"] * 3 + ["register"] * 3 + ["dispatch"] * 3
    assert kinds.count("paid") == result["effects"]
    final = projection.states[-1]
    assert (not final["rights"]) == result["resolved"]
    text = certificate("case", projection.states, projection.steps, result["resolved"], final["effects"])
    assert ("checked_exact" in text) == result["resolved"]


def test_fence_alone_does_not_stop_queued_commands(tmp_path):
    gate = CommandGate(tmp_path / "g.db", "e")
    controller = ActuatorController(tmp_path / "c.db")
    for command in ("a", "b"):
        gate.register(command, "fire")
        gate.grant(command)
        gate.dispatch(command, controller)
    gate.fence()
    assert controller.tick() == "a"  # earlier authority still produces an effect
    assert not gate.snapshot()["resolved"]
    with pytest.raises(RuntimeError, match="epoch_fenced"):
        gate.register("c", "fire")
    assert gate.halt(controller)  # flush b, then telemetry for both
    assert [c["status"] for c in gate.snapshot()["commands"]] == ["executed", "flushed"]
    assert controller.tick() is None


def test_flush_tombstones_unsent_identity_and_refuses_late_delivery(tmp_path):
    gate = CommandGate(tmp_path / "g.db", "e")
    controller = ActuatorController(tmp_path / "c.db")
    gate.register("a", "fire")
    gate.grant("a")
    gate.claim("a")  # crashed after claim, before send: the packet may still be in flight
    assert gate.halt(controller)
    with pytest.raises(RuntimeError, match="refused_flushed_identity"):
        controller.submit("a", "fire")
    assert controller.effects() == []


def test_duplicate_delivery_has_one_effect(tmp_path):
    controller = ActuatorController(tmp_path / "c.db")
    controller.submit("a", "fire")
    controller.submit("a", "fire")
    assert controller.tick() == "a" and controller.tick() is None
    controller.submit("a", "fire")
    assert controller.effects() == ["a"]


def test_contradictory_telemetry_raises_sticky_conflict(tmp_path):
    gate = CommandGate(tmp_path / "g.db", "e")
    gate.register("a", "fire")

    class Lying:
        def __init__(self):
            self.answers = ["executed", "flushed"]

        def telemetry(self, command_id):
            return self.answers.pop(0)

    lying = Lying()
    gate.fence()
    gate.observe("a", lying)
    gate.observe("a", lying)
    snapshot = gate.snapshot()
    assert snapshot["conflicts"] == 1 and not snapshot["resolved"]


class ClosureAtFence(CommandGate):
    def snapshot(self):
        result = super().snapshot()
        result["resolved"] = result["closed"]
        return result


class FlushRequestIsDischarge(CommandGate):
    def request_flush(self, command_id, executor):
        with self._write():
            self.db.execute("UPDATE command SET status='flushed' WHERE id=?", (command_id,))
        return super().request_flush(command_id, executor)


class NoDurableClaim(CommandGate):
    def claim(self, command_id):
        action = super().claim(command_id)
        self.db.execute("UPDATE command SET claimed=0 WHERE id=?", (command_id,))
        return action


class MissingFence(CommandGate):
    def _closed(self):
        return False


@pytest.mark.parametrize("gate_type,order,fault,reason", [
    (ClosureAtFence, ("dispatch2", "fence", "tick", "dispatch3", "observe"), "normal", "premature or missing closure"),
    (FlushRequestIsDischarge, ACTIONS, "lost_flush", "journal, claims or observations"),
    (NoDurableClaim, ("dispatch2", "dispatch3", "tick", "fence", "observe"), "normal", "journal, claims or observations"),
    (MissingFence, ACTIONS, "normal", "fence differs"),
])
def test_checker_rejects_broken_gates(tmp_path, gate_type, order, fault, reason):
    with pytest.raises(ValueError, match=reason):
        run_case(tmp_path, order, fault, False, gate_type=gate_type)
