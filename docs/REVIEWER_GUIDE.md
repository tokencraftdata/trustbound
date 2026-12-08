# Reviewer guide

One command reproduces every result in the paper: the Lean core (the general
admission model and the payment case study's provider-contract, reconciliation
and composition models), and, for the payment service, the six service
histories checked in Lean, 864 generated operation schedules (each also checked
in Lean), 40 scripted-client cases and 96 concurrent-worker cases (18 of them
also checked in Lean). For the model and its assumptions, see
[design, assumptions and limits](DESIGN.md).

## Setup and run

Use Linux or macOS, Python 3.11+, and Lean **4.19.0** with its bundled standard
library. Mathlib, provider SDKs, credentials, Docker and payment accounts are not
needed. Install Lean with [elan](https://github.com/leanprover/elan) (skip the
first two lines if elan is already installed):

```sh
curl https://elan.lean-lang.org/elan-init.sh -sSf | sh -s -- -y --default-toolchain none
source "$HOME/.elan/env"
elan toolchain install leanprover/lean4:v4.19.0
```

`elan default` alone does not download a toolchain; `elan toolchain install`
does. Then run:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-reviewer.txt
.venv/bin/python scripts/reproduce_reviewer_artifact.py --output results/reviewer-run
```

The command finds Lean itself: first `--lean /path/to/bin/lean` if given, then
the `TRUSTBOUND_LEAN` environment variable, then `elan which lean` (run in
`formal/`, whose `lean-toolchain` pins 4.19.0), then
`~/.elan/toolchains/leanprover--lean4---v4.19.0/bin/lean`, then `lean` on
`PATH`. If none is Lean 4.19.0, it stops before running anything and prints
what it tried and the install commands above. To see which binary it picks, run
`.venv/bin/python scripts/find_lean.py`.

Use a new output directory. The command checks the pinned Lean version and the
five pinned Python dependencies. Do not set `PYTHONOPTIMIZE` or use `-O`; the
assertion-based checkers refuse to run in that mode. After setup, the run makes
no network or provider requests. Some tests use child processes and Unix signals
to simulate crashes.

GitHub Actions runs this command on every push and pull request. Separate
Ubuntu 24.04 and macOS 15 jobs build a package from the commit, extract it
outside the checkout, install only its pinned dependencies, and run the command.
A third job runs the full test suite. Each job keeps its logs and outputs for 30
days.

## Expected outputs

Success means exit status 0 and `checks_passed: true` in `summary.json`.

| Output | Contents |
|---|---|
| `core/` | 28 exported Lean results, 18 rejected premise-removal mutations, 9 diagnostic tests, 2,048 synthetic records |
| `service-tests.xml` | At least 170 selected gate, interface, crash, observation, audit and packaging tests, all passing with no skips |
| `traces/` | 6 executed histories, 64 projected transitions, 5 closed and 1 undrained final state; Lean certificates and logs, including 2 rejected invalid inputs |
| `traces/projection-audit.json` | Each scenario's description, expected outcome and event mapping |
| `exported-trace-audit.json` | A separate audit of the trace JSON just written |
| `reference-trace-audit.json` | An audit of the recorded traces in `research/service_refinement/evidence/` |
| `generated-schedules.json` | 864 one-payment cases with replayable orders, fault modes and restart choices; all 864 projected histories (17,496 transitions) accepted by Lean, 2 invalid controls rejected |
| `robotics-halt-schedules.json` | 960 robotics halt cases (three actuator commands, four faults, with and without restarts); 800 closed, 160 correctly withheld; all 960 projected histories (11,160 transitions) accepted by Lean against `Actuator.lean`, 2 invalid controls rejected |
| `agent-behaviors.json` | 40 scripted-client cases |
| `concurrent-clients.json` | 96 threaded-worker cases |
| `reconciliation-traces.json` | The 18 read-ordering concurrent cases rerun with a recording gate; 36 payment histories (360 steps, 12 stale refusals) accepted by Lean against `Reconcile.lean`, 1 invalid control rejected |
| `summary.json` | Tool versions, source hashes, test counts and command results |

The 2,048 diagnostic records reuse 64 distinct public inputs per arm, and the
two strong labels share one acceptance function, so they are a consistency
control rather than an independent algorithm comparison.

## Service histories checked in Lean

The harness ([`research/service_refinement/check_traces.py`](../research/service_refinement/check_traces.py))
runs the actual `StripeGate` against a local SQLite provider simulator, projects
each history into the provider-contract model (mapping in
[DESIGN.md](DESIGN.md#how-implementation-events-map-to-the-model)), and checks it
in Lean. Accepted proofs use only the `propext` and `Quot.sound` axioms.

1. **Cancellation without a command:** an inert registered object is cancelled;
   closure holds with no payment and no outstanding right.
2. **Capture across a fence:** authority is granted before the fence and the
   payment commits after it; observation then accounts for one paid identity.
3. **Lost reply and restart:** the payment commits, the reply is lost, the
   service reopens and rejects redispatch, and reconciliation recovers the outcome.
4. **Two payments resolving separately:** one completes while the other stays
   unresolved; closure becomes possible only after the second is cancelled.
5. **Abandoned claim:** a command is durably claimed but never sent. Its right is
   not discharged, so the epoch stays open even though admission is fenced.
6. **Late dispatch after cancellation:** the gate refuses the command before
   transport; no provider call happens.

Two deliberately invalid inputs (a payment with no grant, and a payment after
terminal cancellation) must be rejected. The recorded run is in
[`research/service_refinement/evidence/`](../research/service_refinement/evidence/summary.json).

To audit an exported trace without the generator:

```sh
.venv/bin/python scripts/check_trace_evidence.py \
  --traces results/reviewer-run/traces/traces.json \
  --output results/reviewer-run/separate-audit.json
```

## Generated operation schedules

`research/service_refinement/check_schedules.py` enumerates all 24 orderings of
grant, fence, dispatch and observe, plus all 120 orderings with cancellation.
Each runs in three modes (normal reply, reply lost after commit, claim abandoned
before send), with and without reopening both databases after every action:
`(24 + 120) × 3 × 2 = 864` cases. A fixed suffix tests duplicate dispatch,
admission after the fence and final reconciliation. A separate small state
machine predicts allowed operations, outstanding authority, effects and closure,
and failures report the order and prefix so the case can be replayed. Four
deliberately broken gate variants (missing fence, repeated claim, premature
closure, missing journal entry) must be caught.

With `--lean`, which the reviewer command passes, every case is also projected
into the provider-contract model after each action (the same projection as the
service histories above) and checked in Lean: each transition must be a model
step, the 768 resolved cases instantiate exact closure, and the 96 unresolved
cases must still hold a right. Lean accepts all 864 histories (17,496
transitions) and rejects two invalid controls. This takes about two minutes.

```sh
.venv/bin/python research/service_refinement/check_schedules.py \
  --lean "$(.venv/bin/python scripts/find_lean.py)" \
  --output results/generated-schedules.json
```

## Robotics halt schedules

`research/robotics/check_halt_schedules.py` runs the second instance: the
command gate in `src/trustbound/command_gate.py` in front of the simulated
actuator controller in `research/robotics/controller.py`. The controller keeps a
durable FIFO queue, executes each command identity at most once, treats
executed and flushed as final, and tombstones flushed identities so a delayed
delivery is refused. Three commands are journaled and granted and the first is
queued; every order of sending commands 2 and 3, one controller step, the fence
and a telemetry read runs under four faults (none, lost acknowledgement,
abandoned claim, lost flush requests), with and without reopening both
databases after every action: `5! × 4 × 2 = 960` cases. A fixed suffix halts
(fence, flush request for every unresolved command, telemetry), lets the
controller run, replays a delayed delivery and reads telemetry. An independent
oracle predicts every outcome; `tests/test_robotics_halt.py` checks that four
broken gates are caught. With `--lean`, every history is projected into the
actuator-contract model (`formal/Actuator.lean`) and checked in Lean: each
non-stuttering change must be one `CtrlStep`, resolved cases instantiate
`halted_queue_closes`, and unresolved cases must still hold a right; two invalid
controls (executing an unsent command, executing after a flush) are rejected. The
controller is simulated, not hardware or robot middleware.

```sh
.venv/bin/python research/robotics/check_halt_schedules.py \
  --lean "$(.venv/bin/python scripts/find_lean.py)" \
  --output results/robotics-halt-schedules.json
```

## Scripted clients

`research/agent_behaviors/evaluate.py` asks whether different clients change
payment outcomes. Each client gets only a serialized request callback to the
real `CommandService` and can dispatch a pre-approved command, read a snapshot
or request reconciliation. Five policies (single attempt, bounded retry,
snapshot polling, reconcile after attempt, and invalid or replayed requests) run
in four provider modes (normal, lost reply, pending, cancelled beforehand), with
and without reopening: `5 × 4 × 2 = 40` cases. After the client stops, a
separately labeled operator reconciliation runs.

Recorded result: all 40 cases pass. Clients resolved **12/40** themselves (only
the two policies that request reconciliation); **30/40** were resolved after
operator reconciliation, and the **10** pending-provider cases stay unresolved.
Every case had exactly one capture invocation and at most one payment, even
though the retry and invalid-request policies sent up to three times as many
dispatch requests. Retrying or polling does not create closure evidence.

```sh
.venv/bin/python research/agent_behaviors/evaluate.py \
  --output results/agent-behaviors.json
```

## Concurrent workers

`research/concurrent_clients/evaluate.py` runs threaded service workers, each
with its own SQLite connection to a shared journal. The 96 cases are:

- **54 contention cases:** 2, 4 or 8 clients over 2 or 4 payments, with normal
  replies, lost replies, or the last payment left pending.
- **12 capture/cancellation cases:** a capture pauses after its claim while
  another worker fences, retries and reconciles; cancellation is forced before
  or after the capture commits.
- **12 admission/fence cases:** registration or a grant overlaps the fence, in
  both commit orders; later admissions must be rejected.
- **6 overlapping-read cases:** a read pauses while the payment completes or is
  cancelled; a zero-wait probe confirms the read still holds the journal lock.
- **12 ticketed-read cases:** a read (direct or cached) is applied without the
  lock after a newer outcome; it must be refused as stale, without a conflict.

Recorded result: **78 resolved, 18 pending, no observation conflicts**, and all
12 stale rows refused. Every identity has at most one capture invocation and one
payment. Regression tests catch five broken variants: repeated claims, premature
closure, a missing journal entry, unserialized retrieval, and a gate that
ignores tickets. Thread interleavings are not exhaustive; event barriers fix the
controlled races.

```sh
.venv/bin/python research/concurrent_clients/evaluate.py \
  --output results/concurrent-clients.json
```

`research/concurrent_clients/check_reconcile_traces.py` reruns the 18
read-ordering cases (serialized reconciliation races and ticketed or cached
reads) with a recording gate. Each payment's ticket, provider read, settlement
and row application events are projected into `formal/Reconcile.lean`; the
gate's verdict (applied or stale) and recorded outcome must match the model
after every application, and a read must carry the provider's state when it
was served. Lean checks every step and instantiates the no-false-conflict
theorem for each history: 36 histories, 360 steps, 12 stale refusals. A read
served with an outdated value must be rejected. Event order comes from the
harness's barriers and the projection is trusted.

```sh
.venv/bin/python research/concurrent_clients/check_reconcile_traces.py \
  --lean "$(.venv/bin/python scripts/find_lean.py)" \
  --output results/reconciliation-traces.json
```

## Optional: build a self-contained archive

```sh
.venv/bin/python scripts/build_reviewer_artifact.py \
  --output results/TrustBound_Reviewer_Artifact.zip
```

The builder uses an explicit file list (Lean sources and checkers, the selected
Python modules and tests, pinned dependencies, documentation and recorded
traces) and excludes credentials, local databases and toolchains. Builds are byte-identical for the same inputs. The ZIP has a sibling
`.sha256` file and an `ARTIFACT_MANIFEST.json`, which the reviewer command
verifies before running from an extracted archive. Verify and extract with
`shasum -a 256 -c` (macOS) or `sha256sum -c` (Linux), then `unzip`, and follow
the setup above.

## Limits

A passing run supports conditional proofs and selected implementation behavior.
It does not establish real-provider coverage, correct amounts, host isolation,
refinement for all executions, or eventual drainage. See
[what is not established](DESIGN.md#what-is-not-established).
