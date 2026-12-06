# TrustBound

**Mechanized exact closure for the effects of halted autonomous agents, with payments as the case study.**

[![arXiv](https://img.shields.io/badge/arXiv-2611.19551-b31b1b.svg)](https://arxiv.org/abs/2611.19551)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

Stopping an autonomous agent does not stop the effects it has already set in
motion. TrustBound asks what a trusted service that mediates an agent's effects
must guarantee, and studies it for payments: for a fixed scope of payments
called an **epoch**, the service must be able to show both that **no
further payment can happen** under authority granted earlier and **exactly which
payments did happen**. The repository contains the Lean models and proofs, an
executable Python service, the experiments reported in the paper, and the paper
itself.

[The problem](#the-problem) · [Result](#the-result) ·
[Reproduce](#reproduce-the-results) · [Repository layout](#repository-layout) ·
[Development](#development) · [Paper and citation](#paper-and-citation) ·
[License](#license)

## The problem

A travel business uses software agents to book a flight and a hotel. The hotel
agent requests a $200 payment, the payment service sends it to the provider, and
no reply arrives before the timeout. Pausing the agent stops new requests, but
the request already sent may still complete minutes later, or may already have
completed with only the reply lost. Before closing the books, an operator needs
two separate answers:

1. **Can any further payment still happen under authority granted earlier?**
2. **Which payments actually happened?**

Stopping the agent, revoking a key or rejecting new requests answers neither.
Knowing that nothing more can execute still does not reveal the outcome of a
payment whose reply was lost.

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
truthful outcomes then give exact closure for every permitted continuation. A
provider-contract model, mapped to the admission model, keeps created payment
objects inert until registered. A reconciliation model proves that versioned
read tickets let truthful but reordered provider reads be applied without false
conflicts, while any genuine contradiction raises a conflict that blocks
closure, and a composition theorem shows that reconciled outcomes supply the
truthful reports exact closure needs. Fourteen premise-removal mutations confirm that each key premise is
needed, and counterexecutions show that neither a fence nor drainage alone
suffices, and that reads applied without tickets raise false conflicts.

The results hold under five stated assumptions (A1–A5): request-only agents
without host or credential access, mediation of every effect-capable route, a
durable and ordered service, truthful and irreversible provider outcomes, and a
faithful journal export. These are deployment obligations, not facts the
artifact establishes. TrustBound is a research prototype, not a production
payment service, and the Python service is not proved to refine the Lean models
for all executions. See [design, assumptions and limits](docs/DESIGN.md).

![Closure dependencies](docs/diagrams/completeness.png)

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
| Lean core (`core/`) | 23 exported results, 14 rejected premise-removal mutations, 9 diagnostic tests, 2,048 synthetic records |
| Service histories checked in Lean (`traces/`) | 6 histories, 64 transitions: 5 closed, 1 undrained, 2 invalid inputs rejected |
| Generated schedules | 864 one-payment cases over operation orders, lost replies, abandoned claims and restarts; every history (17,496 transitions) also checked in Lean |
| Scripted clients | 40 cases across five request-only policies |
| Concurrent workers | 96 cases: 78 resolved, 18 pending, 0 conflicts; the 18 read-ordering cases (36 payment histories) also checked in Lean against the reconciliation model |

GitHub Actions runs the same command on Ubuntu 24.04 and macOS 15 for every
push, from a freshly extracted package. The [reviewer guide](docs/REVIEWER_GUIDE.md)
explains each output and its limits.

## Repository layout

| Path | Contents |
|---|---|
| [`formal/`](formal/README.md) | Lean models. `Admission.lean` (fencing, coverage, drainage), `StripeGate.lean` (provider contract), `Reconcile.lean` (read tickets and conflicts) and `Composition.lean` (reconciliation feeding exact closure) are the paper's core; the other files are supporting models. |
| [`src/trustbound/`](src/trustbound/) | The executable service: [`stripe_gate.py`](src/trustbound/stripe_gate.py) (persistent gate), [`credential_service.py`](src/trustbound/credential_service.py) (request-only interface), [`trace_evidence.py`](src/trustbound/trace_evidence.py) (trace audit), and the broader travel prototype. |
| [`research/`](research/) | Experiments: service traces checked in Lean, scripted clients and concurrent workers, each with recorded results. |
| [`scripts/`](scripts/) | Reproduction commands, the trace checker, and opt-in provider probes. |
| [`tests/`](tests/) | Unit, fault-injection, crash and interface tests. |
| [`evidence/`](evidence/) | Recorded output of the Lean core run, and the Stripe test-mode summary. |
| [`results/baseline/`](results/baseline/) | Saved synthetic benchmark that reproduction compares against. |
| [`docs/`](docs/) | [Reviewer guide](docs/REVIEWER_GUIDE.md) and [design, assumptions and limits](docs/DESIGN.md). |
| [`paper/`](paper/README.md) | LaTeX source, compiled PDF and arXiv package. |

![TrustBound architecture](docs/diagrams/architecture.png)

## Development

To run the full test suite, install the project with its development
dependencies (this includes the pinned UCP/AP2 SDKs used by the travel
prototype):

```sh
.venv/bin/python -m pip install -e '.[dev]'
PYTHONPATH=src .venv/bin/python -m pytest -q tests
```

Some tests use local processes and Unix sockets. The container-configuration
tests do not start Docker or establish OS isolation.

A local processor simulation, which needs no credentials and makes no network
requests, shows how a broader ledger catches a bypass that observing known
objects misses:

```sh
PYTHONPATH=src .venv/bin/python scripts/validate_completeness_boundary.py \
  --output results/local-boundary
```

### Provider probes

All experiments in the paper use a provider simulator. The Stripe and Duffel
scripts in `scripts/` are separate research probes: they need explicitly supplied
test credentials and may create, capture, book or cancel test-account objects.
Credentials and raw provider records are not included. See
[providers](docs/DESIGN.md#providers).

## Paper and citation

*TrustBound: Mechanized Exact Closure for the Effects of Halted Autonomous Agents (A Payment Case Study)*,
by Sandip Nandi, Aishwarya Bose, Apurba Bose and Soovadeep Bakshi.
[arXiv:2611.19551](https://arxiv.org/abs/2611.19551). The [paper guide](paper/README.md)
covers the PDF, LaTeX source and build.

```bibtex
@misc{nandi2026trustbound,
  title         = {TrustBound: Mechanized Exact Closure for the Effects of Halted Autonomous Agents (A Payment Case Study)},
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
