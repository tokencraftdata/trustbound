# Service traces checked in Lean

This directory connects the executable gate to the provider-contract model. It
runs six service histories, projects each one into the model, and checks the
result in Lean. It also contains the generated operation-schedule checker.

## What is checked

The harness invokes the actual `StripeGate` implementation and a separate local
SQLite provider simulator. At each recorded step, Python checks the projection
against the committed gate snapshot and simulator rows.

| Executed action | Projection into the provider-contract model |
|---|---|
| Provider creates an inert object | `allocate` |
| Service registers its identity | `register` |
| First durable command grant for that payment | `dispatch`, conservatively representing potential effect authority |
| Additional confirm/capture grant for the same payment | Stutter; command identities are distinct from payment identities |
| Durable admission fence | `fence` |
| Simulator commits a payment effect | `paid`, before the later service observation |
| Simulator irreversibly cancels an object | `canceled` |
| Command claim, confirmation, receipt, read, reopen or rejection | Stutter, retaining any unresolved effect authority |

The six histories cover cancellation without a command, capture admitted before
a fence but committed after it, a lost reply and reopen, two payments that
resolve at different points, a claim abandoned before invocation, and a late
capture rejected after cancellation. This is a chosen finite set, not exhaustive
state exploration.

Generated Lean terms construct each `ApiStep` with checked guards, compose the
steps into `ExternalRuns`, and instantiate `reconciled_fence_complete` for the
resolved final states. Accepted axiom reports use only `propext` and
`Quot.sound`. Rejected inputs may print Lean error-recovery `sorryAx` markers
and are never counted as proofs.

## Results

The recorded run in [evidence/](evidence/summary.json) has:

- **six service histories** with **64 projected transitions**, all accepted by
  the provider-contract model;
- **five closed final states** that instantiate the exact-closure theorem, and
  **one undrained state** (a claimed command that was never sent);
- **two rejected invalid inputs**: payment with no grant, and payment after
  terminal cancellation. These are deliberately invalid checker inputs, not
  processor executions.

[Trace summary](evidence/summary.json) · [Recorded traces](evidence/traces.json) ·
[Projection audit](evidence/projection-audit.json) · [Lean files and logs](evidence/lean/)

The [audit module](../../src/trustbound/trace_evidence.py) separately declares
each scenario's expected step count, effects, rights and closure outcome. It
reconstructs the projection from the supplied records and checks command and
event deltas, unknown labels and final snapshots. Tampering tests require
inconsistent or incomplete evidence to fail.

## Gate behavior these traces rely on

The gate accepts a positive received amount only with a claimed capture command
for the same payment. A claim is necessary provenance, not proof of provider
execution. For a known identity, an observation that violates scope, contradicts
a terminal record or lacks capture provenance writes a persistent conflict
before the method returns. The conflict survives reopen, blocks resolved status
and blocks new grants and claims for that payment. The gate refuses to claim a
command once its payment is observed terminal.

Snapshots include payment rows, commands and conflict reasons in one
transaction. The request-only interface exposes the conflict flag, not the raw
records. Crash tests kill a worker immediately before and after the conflict
commit: before it, the transaction rolls back; after it, the conflict remains.

## Generated operation schedules

`check_schedules.py` runs 864 deterministic one-payment cases with a separately
maintained oracle. It enumerates grant, fence, dispatch and observe orders,
optionally with cancellation, in normal, lost-reply and abandoned-claim modes,
with and without reopening after every action. These are Python checks,
separate from the six Lean-checked histories. See the
[reviewer guide](../../docs/REVIEWER_GUIDE.md#generated-operation-schedules).

## Limits

The traces show that the supplied projected histories are admitted by the model
and that its theorem applies to the five final states. They do not prove the
Python projection, complete event capture, every implementation execution,
SQLite durability, the credential boundary, or real-provider terminality and
coverage. See the [research contract](../../docs/RESEARCH_CONTRACT.md).

## Reproduction

Use Python 3.11+, pytest 9.0.2 for the tests, and Lean 4.19.0. The trace
program needs only the Python standard library. It uses assertions, so do not
run Python with `-O`. Use a new output directory.

```sh
PYTHONPATH=src python -m pytest -q \
  tests/test_gate_observation_integrity.py tests/test_stripe_gate.py \
  tests/test_dispatch_crashes.py tests/test_credential_service.py
python research/service_refinement/check_traces.py \
  --lean /absolute/path/to/lean-4.19.0/bin/lean \
  --output results/service-traces
```

This needs no provider SDK, credentials, Docker or network access.
