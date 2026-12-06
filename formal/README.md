# Formal models

Lean 4.19.0 with its bundled Std library; Mathlib is not required.

The paper core is `Admission.lean`, `StripeGate.lean`, `Reconcile.lean` and
`Composition.lean`, checked through `../scripts/reproduce_core_claim.py`. Its 23
exported results include invariants, counterexecution statements, a conditional
refinement bridge and the composition of reconciliation with exact closure.
Fourteen deliberate premise-removal mutations must fail to compile. Rejection demonstrates dependence
of the existing proof, not universal assumption minimality.

| Source | Purpose | Scope |
|---|---|---|
| Admission.lean | Fixed journal coverage, fenced drainage and exact identity closure | Empty initial epoch, guarded atomic transitions |
| StripeGate.lean | Inert allocation and guarded activation contract | Model-to-model mapping, not Stripe implementation verification |
| Reconcile.lean | Read tickets, stale refusal and sticky conflicts for one payment | Amounts abstracted; Python code tested, not proved, to follow it |
| Composition.lean | Reconciled outcomes discharge the reporting premise of exact closure | Assumes each reconciliation run tracks its payment's provider state |
| Closure.lean | Amount bounds and observation limits | Separate amount semantics, not composed with the executable gate |
| Observers.lean | Conditional observer/coalition reasoning | Truthful coverage premises are external |
| Dispatch.lean | Durable claim before invocation | Separate single-worker model, not exactly-once provider effects |
| StaggeredClosure.lean | Stable observations at different cuts | Supporting corollary, not novel closure principle |
| ExposureOptimality.lean | Attainable exposure bound in the specified model | No new general least-reservation claim |

The supporting files are included for research provenance. Their theorem counts
must not be summed into a stronger end-to-end claim. The matching `check*.py`
programs describe their own scope; only the selected core is exercised by the
default reproduction command. `check_retention_boundary.py` and
`check_drain_observation.py` are finite diagnostics, not Lean proofs.

The two examples in [`examples/AdmissionSemantics.lean`](examples/AdmissionSemantics.lean)
show that admission cancellation before a first grant is not a permanent
tombstone, and that membership coverage does not require a fence. They are not
core exports. To check them, compile `Admission.lean` to an `.olean` and run Lean
on the example with that directory on `LEAN_PATH`.

See [design and limits](../docs/DESIGN.md), [core evidence](../evidence/core/summary.json)
and the [reviewer guide](../docs/REVIEWER_GUIDE.md).
