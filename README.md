# TrustBound

**Mechanized exact closure for the effects of halted autonomous agents.**
Two case studies: payments requested by AI agents, and a robot's actuator
command queue.

[![arXiv](https://img.shields.io/badge/arXiv-2611.19551-b31b1b.svg)](https://arxiv.org/abs/2611.19551)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

Stopping an autonomous agent does not stop the effects it has already set in
motion. A vehicle, robot, spacecraft or software agent usually acts through a
trusted service that forwards its commands to an **executor**: an actuator
controller, a cloud service or a payment provider. After the agent halts, its
commands may still be queued or executing downstream, and some replies may
have been lost. TrustBound asks what that trusted service must guarantee so
that, for a fixed scope of operations called an **epoch**, it can show both
that **no further effect can happen** under authority granted earlier and
**exactly which effects did happen**.

The repository contains the Lean models and proofs of the general result, its
instantiation for payments, an executable payment service checked against the
models, an actuator-queue model with a gated simulated controller checked
against it, the experiments reported in the paper, and the paper itself.

[The problem](#the-problem) · [Result](#the-result) ·
[Payment case study](#the-payment-case-study) ·
[Robotics case study](#the-robotics-case-study) ·
[Where each claim lives](#where-each-claim-lives) ·
[Reproduce](#reproduce-the-results) · [Repository layout](#repository-layout) ·
[Paper and citation](#paper-and-citation)

## The problem

Before declaring a halted agent safely stopped, an operator needs two separate
answers:

1. **Can any further effect still occur under authority granted earlier?**
2. **Which effects actually occurred?**

Halting the agent, revoking a credential or rejecting new commands answers
neither, because earlier authority can still execute. Knowing that nothing more
can execute still does not reveal the outcome of a command whose reply was
lost.

For example, a spacecraft's guidance software is halted after issuing three
journaled thruster commands: one fired but its acknowledgement was lost, one is
still queued in the propulsion controller, and one was flushed. Refusing new
commands is not enough. The queued command must be run or flushed before no
further firing is possible, and an exact account needs telemetry for every
command, including the unacknowledged one.

The model has only identities, rights, effects and outcomes, so the same
questions apply to any agent that acts through a mediating service:

| Model term | Autonomous system | Payment service (case study) |
|---|---|---|
| Identity | Actuator command | Payment |
| Right | Authority to run a command | Authority to capture |
| Effect | Physical action performed | Captured payment |
| Executor | Actuator or downstream controller | Payment provider |
| Fence | Stop accepting new commands | Stop admitting payments |
| Discharge | Command run or flushed for good | Terminal capture or cancellation |
| Outcome | Confirmed execution state | Reconciled provider status |

## The result

TrustBound's admission discipline has three rules:

1. **Record before granting.** Every operation's identity enters a durable
   journal before it receives authority to produce an effect.
2. **Fence admission.** Recording and granting are serialized with a fence that
   stops new admissions, which fixes the journal's population.
3. **Discharge and report.** Once no remaining right can produce an effect,
   truthful outcomes for the fixed journal give exact identity-level accounting.

In Lean 4, we prove that after fencing, all rights and effects stay within the
fixed journal; that discharging those rights prevents further effects; and that
truthful outcomes then give exact closure for every permitted continuation.
Counterexecutions show that neither a fence nor drainage alone suffices, and
fourteen premise-removal mutations confirm that each key premise is needed.

![Closure dependencies](docs/diagrams/completeness.png)

The results hold under five stated assumptions (A1–A5): request-only agents
without host or credential access, mediation of every effect-capable route, a
durable and ordered service, truthful and irreversible executor outcomes, and a
faithful journal export. These are deployment obligations, not facts the
artifact establishes. See [design, assumptions and limits](docs/DESIGN.md).

## The payment case study

We instantiate the model for payments requested by AI agents. A travel
business's hotel agent requests a $200 payment; the payment service sends it to
the provider, no reply arrives before the timeout, and the agent is paused for
review. The payment may still complete minutes later, or may already have
completed with only the reply lost. Payments are a demanding instance: an
external provider executes the effects, they are irreversible once terminal,
and they may be reported late or not at all.

For this case study, the repository adds:

- **A provider-contract model**, mapped to the admission model in Lean, that
  keeps created payment objects inert until registered.
- **A reconciliation model** proving that versioned read tickets let truthful
  but reordered provider reads be applied without false conflicts, while any
  genuine contradiction raises a conflict that blocks closure. Reads applied
  without tickets raise false conflicts, shown as a counterexecution.
- **A composition theorem** showing that reconciled outcomes supply the
  truthful reports that exact closure needs.
- **An executable payment service** whose recorded histories are projected
  into the models and checked in Lean, together with generated schedules,
  scripted clients and concurrent workers, including reordered provider reads
  that a gate without read tickets would turn into false conflicts.

## The robotics case study

A planner on a robot or spacecraft is halted while actuator commands it issued
are still queued in a downstream controller; one may have run with its
acknowledgement lost. For this case study, the repository adds:

- **An actuator-contract model** ([`Actuator.lean`](formal/Actuator.lean)),
  mapped to the admission model in Lean, proving that queued commands are
  outstanding authority, that a flushed command never executes, that a fence
  alone does not stop a queued command, and that a halted queue whose journaled
  commands are all executed or flushed gives exact closure.
- **A command gate** ([`command_gate.py`](src/trustbound/command_gate.py)) in
  front of a durable simulated controller
  ([`controller.py`](research/robotics/controller.py)): halting fences, requests
  a flush of every unresolved command and reads telemetry; a flush request is
  not discharge.
- **960 generated halt schedules** (send orders, a lost acknowledgement, an
  abandoned claim, lost flush requests, restarts), each predicted by an
  independent oracle and checked in Lean against the actuator model.

TrustBound is a research prototype, not a production payment service, and the
Python service is not proved to refine the Lean models for all executions.

![TrustBound architecture](docs/diagrams/architecture.png)

## Where each claim lives

Every row is checked by the single reproduction command below; the last column
names the output directory or file it writes.

| Paper claim | Where it is | Output |
|---|---|---|
| Theorem 1, fenced coverage and exact closure (Sect. 3) | [`Admission.lean`](formal/Admission.lean): `fenced_population_immutable`, `post_fence_coverage`, `drained_fence_effects_stable`, `reconciled_fence_complete` | `core/` |
| Counterexecutions: a fence without drainage, and an unmediated route (Sect. 3) | [`Admission.lean`](formal/Admission.lean): `fence_without_drain`, `bypass_breaks_coverage` | `core/` |
| Provider contract maps to the admission model (Sect. 4) | [`StripeGate.lean`](formal/StripeGate.lean): `provider_step_refines`, `provider_runs_refine`, `unregistered_objects_inert`, `fenced_provider_coverage`, `terminal_manifest_drains`, `terminal_cut_stable` | `core/` |
| Theorem 2, reconciliation with read tickets (Sect. 5) | [`Reconcile.lean`](formal/Reconcile.lean): (i) `truthful_reads_no_conflict`, `recorded_terminal_truthful`; (ii) `contradiction_raises_conflict`, `stale_refused`, `conflict_sticky`, `conflict_blocks_closure`; (iii) `ticketless_false_conflict` | `core/` |
| Composition of reconciliation with Theorem 1 (Sect. 5) | [`Composition.lean`](formal/Composition.lean): `reconciled_reports_truthful`, `reconciled_payments_close` | `core/` |
| Theorem 3, actuator queue (Sect. 6) | [`Actuator.lean`](formal/Actuator.lean): `queued_commands_are_rights`, `ctrl_runs_refine`, `flushed_never_executes`, `halted_queue_closes`, `fenced_queue_executes` | `core/` |
| 18 premise-removal mutations fail to compile (RQ1) | [`formal/check_*.py`](formal/) | `core/` |
| Evidence-rule diagnostic over 2,048 synthetic records (RQ2) | [`closure_experiment.py`](src/trustbound/closure_experiment.py), saved in [`results/baseline/`](results/baseline/) | `core/` |
| Six service histories checked in Lean (RQ3) | [`check_traces.py`](research/service_refinement/check_traces.py), projection in [`trace_evidence.py`](src/trustbound/trace_evidence.py) | `traces/` |
| 864 generated schedules, each checked in Lean (RQ3) | [`check_schedules.py`](research/service_refinement/check_schedules.py) | `generated-schedules.json` |
| 40 scripted request-only clients (RQ4) | [`agent_behaviors/evaluate.py`](research/agent_behaviors/evaluate.py) | `agent-behaviors.json` |
| 96 concurrent-worker cases; 18 read-ordering cases checked in Lean (RQ4) | [`concurrent_clients/`](research/concurrent_clients/) | `concurrent-clients.json`, `reconciliation-traces.json` |
| Robotics instance: 960 halt schedules of a three-command actuator queue, each checked in Lean (RQ5) | [`command_gate.py`](src/trustbound/command_gate.py), [`robotics/`](research/robotics/) | `robotics-halt-schedules.json` |
| The executable payment service (Sect. 7) | [`stripe_gate.py`](src/trustbound/stripe_gate.py), [`credential_service.py`](src/trustbound/credential_service.py) and their tests | `service-tests.xml` |

The Lean files use only Lean 4.19.0 and its bundled library (no Mathlib), and
the checkers reject `sorry`, `axiom`, `unsafe` and `native_decide`.

## Reproduce the results

You need Linux or macOS, **Python 3.11+** and **Lean 4.19.0** (Mathlib is not
needed). No provider account, SDK, Docker or network access is needed after
installing Lean and the pinned Python dependencies. Install Lean with
[elan](https://github.com/leanprover/elan) (skip the first two lines if elan is
already installed):

```sh
curl https://elan.lean-lang.org/elan-init.sh -sSf | sh -s -- -y --default-toolchain none
source "$HOME/.elan/env"
elan toolchain install leanprover/lean4:v4.19.0
```

Then run:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-reviewer.txt
.venv/bin/python scripts/reproduce_reviewer_artifact.py --output results/my-run
```

The script finds Lean 4.19.0 through elan or `PATH` and prints what it tried if
it cannot; pass `--lean /path/to/bin/lean` to choose a binary yourself (see the
[reviewer guide](docs/REVIEWER_GUIDE.md#setup-and-run)).

Use a new output directory for each run, and do not set `PYTHONOPTIMIZE` or use
`-O`. A successful run exits with status 0, writes `checks_passed: true` to
`summary.json`, and reproduces:

| Check | Result |
|---|---|
| Lean core (`core/`) | 28 exported results, 18 rejected premise-removal mutations, 9 diagnostic tests, 2,048 synthetic records |
| Service histories checked in Lean (`traces/`) | 6 histories, 64 transitions: 5 closed, 1 undrained, 2 invalid inputs rejected |
| Generated schedules | 864 one-payment cases over operation orders, lost replies, abandoned claims and restarts; every history (17,496 transitions) also checked in Lean |
| Scripted clients | 40 cases across five request-only policies |
| Concurrent workers | 96 cases: 78 resolved, 18 pending, 0 conflicts; the 18 read-ordering cases (36 payment histories) also checked in Lean against the reconciliation model |
| Robotics halt schedules | 960 cases over send orders, a lost acknowledgement, an abandoned claim, lost flush requests and restarts: 800 closed, 160 correctly withheld; every history (11,160 transitions) also checked in Lean against the actuator model |

GitHub Actions runs the same command on Ubuntu 24.04 and macOS 15 for every
push, from a freshly extracted package. The [reviewer guide](docs/REVIEWER_GUIDE.md)
explains each output and its limits.

## Repository layout

| Path | Contents |
|---|---|
| [`formal/`](formal/README.md) | The four Lean models above and their checkers |
| [`src/trustbound/`](src/trustbound/) | The payment service: [`stripe_gate.py`](src/trustbound/stripe_gate.py) (persistent gate), [`credential_service.py`](src/trustbound/credential_service.py) (request-only interface), [`trace_evidence.py`](src/trustbound/trace_evidence.py) (trace audit) and [`closure_experiment.py`](src/trustbound/closure_experiment.py) (evidence-rule diagnostic); [`command_gate.py`](src/trustbound/command_gate.py) is the robotics instance's gate |
| [`research/`](research/) | Service histories, generated schedules, scripted clients, concurrent workers and the robotics halt schedules, each with reference results |
| [`scripts/`](scripts/) | The reproduction command, the Lean locator, the trace checker and the package builder |
| [`tests/`](tests/) | Gate, interface, crash, observation, audit and packaging tests |
| [`evidence/`](evidence/) | A recorded run of the Lean core, and the summary of a preliminary Stripe test-mode run that the paper mentions but does not evaluate |
| [`results/baseline/`](results/baseline/) | Saved synthetic benchmark that reproduction compares against |
| [`docs/`](docs/) | [Reviewer guide](docs/REVIEWER_GUIDE.md) and [design, assumptions and limits](docs/DESIGN.md) |
| [`paper/`](paper/README.md) | LaTeX source, compiled PDF and arXiv package |

To run the whole Python test suite rather than the reviewer selection:

```sh
.venv/bin/python -m pip install -e '.[dev]'
PYTHONPATH=src .venv/bin/python -m pytest -q tests
```

## Paper and citation

*TrustBound: Mechanized Exact Closure for the Effects of Halted Autonomous Agents (Payment and Robotics Case Studies)*,
by Sandip Nandi, Aishwarya Bose, Apurba Bose and Soovadeep Bakshi.
[arXiv:2611.19551](https://arxiv.org/abs/2611.19551). The [paper guide](paper/README.md)
covers the PDF, LaTeX source and build.

```bibtex
@misc{nandi2026trustbound,
  title         = {TrustBound: Mechanized Exact Closure for the Effects of Halted Autonomous Agents (Payment and Robotics Case Studies)},
  author        = {Nandi, Sandip and Bose, Aishwarya and Bose, Apurba and Bakshi, Soovadeep},
  year          = {2026},
  eprint        = {2611.19551},
  archivePrefix = {arXiv},
  primaryClass  = {cs.CR}
}
```

## License

The code, Lean models, scripts, tests, evidence and technical documentation are
released under the [MIT license](LICENSE). The manuscript is not MIT-licensed;
see [paper/LICENSE.md](paper/LICENSE.md).
