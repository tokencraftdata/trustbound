import StripeGate
import Reconcile

/- Connects per-payment reconciliation to the exact-closure theorem.

Theorem 1 (`reconciled_fence_complete`) assumes a reporting predicate that is
truthful for every journaled identity. Here each journaled payment has its own
reconciliation run (`Reconcile.lean`), and the service reports a payment as paid
exactly when its recorded outcome is paid. The coupling premise says that each
reconciliation model tracks the provider-contract state of its payment: its
provider state is paid exactly for identities with an effect, and terminal only
for identities the provider has made terminal. This premise is the projection
from the implementation; it is stated, not proved.
-/
namespace TrustBoundComposition
open TrustBoundAdmission TrustBoundStripeGate TrustBoundReconcile

/-- Each journaled payment's reconciliation model tracks its provider state. -/
def Coupled (s : Provider) (rec : Nat → Sys) : Prop :=
  ∀ id, id ∈ s.core.journal →
    ((rec id).prov = .paid ↔ id ∈ s.core.effects) ∧
    ((rec id).prov ≠ .pending → id ∈ s.terminal)

/-- The service's report for one payment: its recorded outcome is paid. -/
def reportedPaid (rec : Nat → Sys) (id : Nat) : Prop := (rec id).recorded = .paid

/-- Reconciled reports are truthful for every journaled identity. -/
theorem reconciled_reports_truthful {s : Provider} {rec : Nat → Sys}
    (runs : ∀ id, id ∈ s.core.journal → TrustBoundReconcile.Runs init (rec id))
    (closable : ∀ id, id ∈ s.core.journal → Closable (rec id))
    (coupled : Coupled s rec) :
    ∀ id, id ∈ s.core.journal → (reportedPaid rec id ↔ id ∈ s.core.effects) := by
  intro id mem
  have same := recorded_terminal_truthful (runs id mem) (closable id mem).1
  unfold reportedPaid
  rw [same]
  exact (coupled id mem).1

/-- After the fence, once every journaled payment is reconciled to a terminal
outcome without conflict, the reconciled reports give exact closure for every
continuation of the provider-contract model. -/
theorem reconciled_payments_close {s t : Provider}
    (past : ExternalRuns ApiStep start s) (closed : s.core.closed = true)
    (rec : Nat → Sys)
    (runs : ∀ id, id ∈ s.core.journal → TrustBoundReconcile.Runs init (rec id))
    (closable : ∀ id, id ∈ s.core.journal → Closable (rec id))
    (coupled : Coupled s rec)
    (future : ExternalRuns ApiStep s t) :
    (∀ id, id ∈ t.core.effects ↔ id ∈ s.core.journal ∧ reportedPaid rec id) ∧
      t.core.rights = [] := by
  have discharged := runs_discharged past (by simp [Discharged, start])
  have settled : ∀ id, id ∈ s.core.journal → id ∉ s.core.rights := by
    intro id mem
    have recTerminal := (closable id mem).1
    have provTerminal : (rec id).prov ≠ .pending := by
      rw [← recorded_terminal_truthful (runs id mem) recTerminal]
      exact recTerminal
    exact discharged id ((coupled id mem).2 provTerminal)
  exact reconciled_fence_complete (provider_runs_refine past) closed (reportedPaid rec)
    settled (reconciled_reports_truthful runs closable coupled) (provider_runs_refine future)

#print axioms reconciled_reports_truthful
#print axioms reconciled_payments_close
end TrustBoundComposition
