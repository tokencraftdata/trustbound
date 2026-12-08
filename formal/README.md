# Formal models

Lean 4.19.0 with its bundled library; Mathlib is not required.

| Source | Paper | What it proves | Scope |
|---|---|---|---|
| [Admission.lean](Admission.lean) | Sect. 3, Theorem 1 | Fixed journal coverage after the fence, future-effect stability after discharge, and exact identity-level closure from truthful reports; counterexecutions for a fence without drainage and for an unmediated route | Empty initial epoch, guarded atomic transitions |
| [StripeGate.lean](StripeGate.lean) | Sect. 5.1 | Payment provider contract (inert creation, registration before activation, irreversible terminality) mapped step by step to the admission model | Model-to-model mapping; not a verification of Stripe's implementation |
| [Reconcile.lean](Reconcile.lean) | Sect. 5.2, Theorem 3 | Read tickets, stale refusal and sticky conflicts for one payment; a ticketless counterexecution | Amounts abstracted to pending, paid and canceled |
| [Composition.lean](Composition.lean) | Sect. 5.2 | Reconciled outcomes discharge the reporting premise of Theorem 1 | Assumes each reconciliation run tracks its payment's provider state |
| [Actuator.lean](Actuator.lean) | Sect. 4.1, Theorem 2 | Actuator-queue contract mapped to the admission model: queued commands hold rights, flushed commands never execute, a fence alone does not stop a queued command, and a halted resolved queue gives exact closure | Model of the controller contract; not a verification of any controller or robot middleware |

The four checkers compile each model, confirm the 28 exported results and
their axioms, reject `sorry`, `axiom`, `unsafe` and `native_decide`, and apply
18 premise-removal mutations that must each fail to compile:

| Checker | Models | Exported results | Mutations |
|---|---|---|---|
| [check_admission.py](check_admission.py) | Admission | 8 | 4 |
| [check_stripe_gate.py](check_stripe_gate.py) | StripeGate | 6 | 4 |
| [check_reconcile.py](check_reconcile.py) | Reconcile, Composition | 9 | 6 |
| [check_actuator.py](check_actuator.py) | Actuator | 5 | 4 |

A rejected mutation shows that the supplied proof depends on that premise; it
does not show that the assumptions are minimal for a real provider. The
checkers are run by [`../scripts/reproduce_core_claim.py`](../scripts/reproduce_core_claim.py),
which is part of the reviewer command in the [main README](../README.md#reproduce-the-results).
A recorded run is in [`../evidence/core/`](../evidence/core/summary.json).
