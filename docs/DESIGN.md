# Design, assumptions and limits

This document explains the model, the assumptions it depends on, how the
implementation maps to it, and what the evidence does and does not establish.
For running the checks, see the [reviewer guide](REVIEWER_GUIDE.md).

## Setting

Agents are request-generating clients. They send requests to a single
**trusted service**, which holds the executor's credentials, maintains the
journal and forwards approved commands to an **executor**: an actuator
controller, a cloud service or a payment provider. Agents
propose requests under delegated authority; their assertions do not authorize
effects or establish outcomes, and their planning is not evaluated. The general
model has only identities, rights, effects and outcomes. Two case studies
instantiate it: a robot or spacecraft planner halted while actuator commands it
issued are still queued in a (simulated) controller, and a flight agent and a
hotel agent that request payments from a trusted payment service.

![Architecture](diagrams/architecture.png)

## Terms

- **Epoch:** a scope of operations fixed before admission. The set of
  admitted identities becomes fixed when the service fences admission.
- **Effect:** an operation's execution, such as a captured payment or a
  thruster firing, distinct from sending a request or receiving a reply. Each
  identity produces at most one effect.
- **Outstanding right:** permission that can still produce an effect, including
  work already sent to the executor. An empty client queue does not discharge it.
- **Admission fence:** the ordered operation that blocks new journal entries and
  grants. Work granted before the fence can remain executable.
- **Discharge:** establishing that a right can no longer produce an effect. A
  timeout, a stopped client or an unqualified cancellation reply is insufficient.
- **Exact closure:** identifying exactly which identities in the fixed journal
  produced effects, and excluding later effects from earlier authority.

"Payment 1 completed and no old right can charge again" is an identity-level
statement. It does not prove correct prices, currency conversion, refunds or a
usable reservation.

## What is proved

[`Admission.lean`](../formal/Admission.lean) proves that recording before
granting, serialized with a fence, fixes a journal that covers every modeled
right and effect. Discharging those rights prevents later effects, and truthful
per-identity outcomes then give exact accounting. Counterexecutions show that a
fence without drainage, or an unmediated route, breaks the result.

[`Actuator.lean`](../formal/Actuator.lean) belongs to the robotics case study.
It extends the admission state with the controller's queue and a set of
terminal commands: a grant requires a non-terminal command, *send* queues a
command that holds a right, *execute* runs a queued command (an effect, now
terminal), and *flush* makes a non-terminal command terminal without effect and
tombstones it. It proves that every queued command holds a right, that every
controller run maps to admission-model steps, that a flushed command never
executes, that a fence alone does not stop a queued command, and that a fenced
queue whose journaled commands are all executed or flushed gives exact closure
for every continuation. The model lets *any* queued command execute next; the
simulated controller's FIFO order is one of those orders, so the results cover
it, but FIFO ordering itself is not a property being proved. The 960 robotics
halt schedules are projected into this model and checked in Lean.

The remaining models belong to the payment case study.
[`StripeGate.lean`](../formal/StripeGate.lean) refines the admission model with
a constrained payment provider contract: unregistered objects stay inert, activation
requires registration, and terminal objects cannot receive fresh authority. The
name refers to the motivating payment path; the model is not Stripe's
implementation, and its one-effect-per-identity contract does not cover partial
captures or descendant objects.

[`Reconcile.lean`](../formal/Reconcile.lean) models how the service applies
provider reads for one payment: read tickets, stale refusal and durable
conflicts. It proves that truthful reads served after their tickets never raise
a conflict under any interleaving, and that a recorded terminal outcome is the
provider's; that any row contradicting a recorded terminal outcome, and not
refused as stale, raises a conflict that no later step clears; and, as a
counterexecution, that applying the same truthful reads without tickets raises
a false conflict. Amounts are abstracted to pending, paid and canceled, and the
Python `observe` and `reconcile` code is tested, not proved, to follow the
model. [`Composition.lean`](../formal/Composition.lean) connects it to exact
closure: after a fenced provider-contract run, if every journaled payment's
reconciliation run ends terminal without conflict, and each run tracks its
payment's provider-contract state (the projection premise, assumed), then
reporting a payment as paid exactly when its recorded outcome is paid gives
exact closure for every continuation. The 18 read-ordering concurrent cases are
also projected into this model and checked in Lean.

Closure needs all of the following (an AND, not a sequence):

![Closure dependencies](diagrams/completeness.png)

1. The journal covers the population and the fence stops new admissions.
2. Every earlier effective right is discharged at the source.
3. Truthful outcomes and a faithful export identify the past effects.

The first two give future stability; the third is also needed for exact
accounting. Eighteen premise-removal mutations show that particular changes break
the supplied proofs; they do not prove the assumptions are minimal for a real
controller or provider.

## Assumptions and how the gates address them

| Assumption | Mechanism in the payment service | Still required in a deployment |
|---|---|---|
| **A1. Request-only agents** cannot access the service host, credentials, journal or administration. | The [request service](../src/trustbound/credential_service.py) accepts only command IDs, snapshot and reconciliation requests. Tests reject caller-supplied URLs, amounts and observations. | Enforced credential, storage, code and administrative separation. A Python interface is not host isolation. |
| **A2. Complete mediation** of every effect-capable route in the epoch. | The [gate](../src/trustbound/stripe_gate.py) registers identities before granting commands and serializes admission with its fence. | An inventory of credentials, operators, endpoints, automation and recovery routes, each mediated or disabled. Evidence that omits a route cannot reveal it. |
| **A3. Durable ordering:** record before authority, serialize with the fence, never roll back. | SQLite transactions order journal entries, grants, claims and fencing. A claim commits before a send and redispatch is rejected. Tests cover 15 process-kill points and competing claims. | Storage, replication and power-loss durability, and the transport's retry behavior. An abandoned claim can stay unresolved indefinitely. |
| **A4. Truthful, irreversible outcomes**, including in-flight requests and provider recovery. | The simulator stipulates one effect per identity and irreversible cancellation. The gate records scope, provenance and terminal conflicts durably. | A provider contract covering delayed delivery and recovery. Authentication proves origin, not truth or terminality. |
| **A5. Faithful export** of the journal and outcomes. | `snapshot()` reads payment rows, commands and conflicts in one transaction. The trace audit compares exports with the simulator's committed effects. | Scope, cut consistency and export completeness. Sequential provider reads are not an atomic snapshot. |

## How implementation events map to the model

### Payment gate

The [trace audit](../src/trustbound/trace_evidence.py) holds the executable
mapping and the six scenario expectations.

| Executed action | Model step |
|---|---|
| Provider creates an inert object | `allocate` |
| Service registers its identity | `register` |
| First durable command grant for a payment | `dispatch` (conservatively counts authority before a send) |
| Further confirm/capture grants for the same payment | stutter, valid only under one effect per identity |
| Durable admission fence | `fence` |
| Simulator commits a payment | `paid`, before any service observation |
| Simulator irreversibly cancels an object | `canceled` |
| Claims, replies, reads, reopenings, rejected operations | stutter (`waitOrReject`); outstanding rights are kept |

The audit rejects unknown events, missing or duplicated scenarios, incorrect
transitions, omitted authority or effects, unlogged command changes, rewritten
provider histories and unjustified resolved flags. A claim abandoned before
sending keeps its right even though no effect occurred; a payment committed
before a lost reply is in the effect history before the service reads it.

### Robotics gate

The [command gate](../src/trustbound/command_gate.py) applies the same
mechanisms to the [simulated controller](../research/robotics/controller.py):
SQLite-serialized record, grant and fence (A2, A3), a durable claim before each
send, no sends after the fence, and a one-transaction `snapshot()` (A5). Its
A4 counterpart is the controller's flush tombstone, which refuses a delayed
delivery of a flushed command; a real controller must provide the same
guarantee. Its events map to the actuator model as follows
([`check_halt_schedules.py`](../research/robotics/check_halt_schedules.py)).

| Executed action | Model step |
|---|---|
| Gate registers a command | `register` |
| First durable grant of a command | `grant` |
| Durable admission fence | `fence` |
| Controller accepts a delivery into its queue | `send` |
| Controller executes the head of its queue | `execute` |
| Controller flushes a command (tombstone) | `flush` |
| Claims, lost acknowledgements, flush requests, telemetry reads, refused or duplicate deliveries, reopenings | stutter; outstanding rights are kept |

A flush *request* is a stutter: only the controller's flush outcome discharges
the right.

## Reconciliation under concurrency

`StripeGate.reconcile` holds a journal write transaction across each provider
retrieval and its application, so an older pending read cannot overtake a newer
terminal one and raise a false conflict. Rows applied outside that lock
(`observe`, including cached responses) carry the `ReadTicket` taken before the
read. A row whose ticket predates a newer observation, and which is only an
earlier point of the recorded history, is refused as stale without a conflict.
Genuine contradictions and identity mismatches remain durable conflicts and are
never cleared automatically.

The cost is that a slow provider read blocks all journal writers, so adapters
must bound their timeouts and must not re-enter the journal. Adapters must take
a ticket before each read and keep it with any cached copy, and each provider
read must reflect every outcome completed before it was served; stale replicas
inside the provider fall under A4.

## Providers

All experiments use a local provider simulator. No provider calls are part of
the reproduction, and the repository contains no provider probes or
credentials.

| Provider | Executed work | What it supports |
|---|---|---|
| Stripe | One preliminary test-mode run of an earlier version of the payment path: 21 checks, nine real HTTP requests, 200 test cents captured ([summary](../evidence/stripe-test-mode.json)). The scripts it lists are not part of this repository. | Bounded behavior and reconciliation of known records. Complete admission coverage and credential isolation were not established. It is not part of the paper's evaluation. |
| Adyen | Review of the official documentation on partial capture, cancellation and recovery; no integration | An open question about observation and terminality, not a provider defect. |

Stripe documents that cancelling a PaymentIntent prevents further charges
through that object ([cancel](https://docs.stripe.com/api/payment_intents/cancel));
that contract does not inventory other objects or routes. Adyen documents that
some failed captures can be recaptured
([capture](https://docs.adyen.com/online-payments/capture/),
[failures](https://docs.adyen.com/online-payments/capture/failure-reasons)), so
remaining provider recovery should stay counted as outstanding authority until
qualified evidence discharges it.

## What is not established

- Production readiness, real-provider coverage, or that any provider satisfies A1–A5.
- That the Python service refines the Lean models for all executions. The six
  scenario histories, 864 schedules, 960 robotics halt schedules and 18
  read-ordering concurrent cases checked in Lean, 40 client cases and 96
  concurrent cases are bounded checks; the projection and event capture are
  trusted.
- Anything about real robots or robot middleware: the robotics instance runs a
  simulated actuator controller.
- Eventual resolution. The undrained scenario shows a case that never closes.
- Monetary totals, partial captures, refunds, multi-provider composition, legal
  finality or host isolation.
- A new general closure principle. Effect closure, complete mediation and
  commit-time validation are established ideas; the contribution is making them
  precise and checkable for effects that outlive the agent that requested them,
  instantiating them for actuator queues and payments, and connecting them to
  an implementation.

## Related work

The paper's bibliography is the full list. The closest sources are: distributed
snapshots ([Chandy and Lamport](https://lamport.azurewebsites.net/pubs/chandy.pdf))
and termination detection
([Dijkstra and Scholten](https://www.cs.utexas.edu/~EWD/transcriptions/EWD06xx/EWD687a.html))
for outstanding work; [RIFL](https://web.stanford.edu/~ouster/cgi-bin/papers/rifl.pdf)
for exactly-once retries; EffectBound (arXiv 2609.02866), commit-time
authorization (arXiv 2607.10487), Salas (arXiv 2609.31490), AcquireBound
(arXiv 2609.14744) and [AID-Guard](https://arxiv.org/abs/2608.21159) for effect
closure and mediation; and [Op](https://research.momentum.inc/papers/op.html),
[HoldSpec](https://arxiv.org/abs/2610.14419) and Jiang et al. (arXiv 2609.00060)
for payments.
