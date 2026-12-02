/- Reconciliation of one payment's observed outcome under concurrent reads.

The provider holds the true state of one payment: pending, then at most one
irreversible terminal outcome. The service records the last applied outcome,
a version counter that increases with every recorded change, and a durable
conflict flag. A worker takes a read ticket (the current version), the
provider later serves the read with its state at that moment, and the row is
applied afterwards, possibly after other rows have changed the record.

`applyRow` is the service's rule. A row read under an older version that is
only an earlier point of the recorded history is refused as stale. Any other
row that differs from a recorded terminal outcome is a conflict, which is
sticky and blocks closure. Amounts are abstracted to the three states.

Main results:
* `truthful_reads_no_conflict`: if every applied row is a truthful read served
  after its ticket was taken, no run ever raises a conflict, however reads
  are interleaved, delayed or overtaken.
* `recorded_terminal_truthful`: a recorded terminal outcome is the provider's.
* `contradiction_raises_conflict`, `conflict_sticky`, `conflict_blocks_closure`:
  a row that contradicts a recorded terminal outcome, and is not a stale
  earlier read, raises a conflict that no later step clears.
* `ticketless_false_conflict`: applying the same truthful reads without
  tickets raises a conflict, so the ticket is needed.
-/
namespace TrustBoundReconcile

inductive St where
  | pending
  | paid
  | canceled
  deriving DecidableEq, Repr

/-- `Le a b`: `a` is an earlier or equal point of a history that reaches `b`. -/
def Le (a b : St) : Prop := a = .pending ∨ a = b

theorem le_refl (a : St) : Le a a := Or.inr rfl

theorem le_pending {a : St} (h : Le a .pending) : a = .pending := by
  rcases h with h | h <;> exact h

structure Read where
  ticket : Nat
  value : Option St
  deriving DecidableEq, Repr

structure Sys where
  prov : St
  recorded : St
  version : Nat
  conflict : Bool
  reads : List Read
  deriving DecidableEq, Repr

def init : Sys := ⟨.pending, .pending, 0, false, []⟩

/-- A row is stale when its ticket predates the current version and it is only
an earlier point of the recorded history. -/
def Stale (s : Sys) (t : Nat) (r : St) : Prop :=
  t < s.version ∧ r = .pending ∧ s.recorded ≠ .pending

instance (s : Sys) (t : Nat) (r : St) : Decidable (Stale s t r) :=
  by unfold Stale; infer_instance

/-- The service's rule for applying a row read under ticket `t`. -/
def applyRow (s : Sys) (t : Nat) (r : St) : Sys :=
  if Stale s t r then s
  else if s.recorded ≠ .pending ∧ r ≠ s.recorded then { s with conflict := true }
  else if r ≠ s.recorded then { s with recorded := r, version := s.version + 1 }
  else s

/-- Every step of the system. Rows applied here are truthful: each was served
by the provider after its ticket was taken. Reads may be delayed, reordered,
overtaken or lost. -/
inductive Step : Sys → Sys → Prop where
  | settle (s : Sys) (r : St) (open_ : s.prov = .pending) (terminal : r ≠ .pending) :
      Step s { s with prov := r }
  | ticket (s : Sys) :
      Step s { s with reads := ⟨s.version, none⟩ :: s.reads }
  | serve (s : Sys) (pre post : List Read) (t : Nat)
      (split : s.reads = pre ++ ⟨t, none⟩ :: post) :
      Step s { s with reads := pre ++ ⟨t, some s.prov⟩ :: post }
  | apply (s : Sys) (pre post : List Read) (t : Nat) (r : St)
      (split : s.reads = pre ++ ⟨t, some r⟩ :: post) :
      Step s { applyRow s t r with reads := pre ++ post }
  | lose (s : Sys) (pre post : List Read) (rd : Read)
      (split : s.reads = pre ++ rd :: post) :
      Step s { s with reads := pre ++ post }

inductive Runs : Sys → Sys → Prop where
  | refl (s : Sys) : Runs s s
  | next {s t u : Sys} : Step s t → Runs t u → Runs s u

def ReadOk (s : Sys) (rd : Read) : Prop :=
  rd.ticket ≤ s.version ∧
    ∀ r, rd.value = some r → Le r s.prov ∧ (rd.ticket = s.version → Le s.recorded r)

def Inv (s : Sys) : Prop :=
  Le s.recorded s.prov ∧ s.conflict = false ∧ ∀ rd ∈ s.reads, ReadOk s rd

theorem inv_init : Inv init := by
  refine ⟨le_refl _, rfl, ?_⟩
  intro rd h
  simp [init] at h

theorem applyRow_reads (s : Sys) (t : Nat) (r : St) : (applyRow s t r).reads = s.reads := by
  unfold applyRow
  split
  · rfl
  · split
    · rfl
    · split <;> rfl

theorem applyRow_stale {s : Sys} {t : Nat} {r : St}
    (h : Stale s t r) : applyRow s t r = s := by
  unfold applyRow; rw [if_pos h]

theorem applyRow_update {s : Sys} {t : Nat} {r : St}
    (h1 : ¬ Stale s t r)
    (h2 : ¬ (s.recorded ≠ .pending ∧ r ≠ s.recorded)) (h3 : r ≠ s.recorded) :
    applyRow s t r = { s with recorded := r, version := s.version + 1 } := by
  unfold applyRow; rw [if_neg h1, if_neg h2, if_pos h3]

theorem applyRow_same {s : Sys} {t : Nat} {r : St}
    (h1 : ¬ Stale s t r)
    (h2 : ¬ (s.recorded ≠ .pending ∧ r ≠ s.recorded)) (h3 : ¬ r ≠ s.recorded) :
    applyRow s t r = s := by
  unfold applyRow; rw [if_neg h1, if_neg h2, if_neg h3]

theorem step_inv {s u : Sys} (step : Step s u) (inv : Inv s) : Inv u := by
  obtain ⟨recLe, noConflict, readsOk⟩ := inv
  cases step with
  | settle r open_ terminal =>
    have recPending : s.recorded = .pending := le_pending (open_ ▸ recLe)
    refine ⟨Or.inl recPending, noConflict, ?_⟩
    intro rd mem
    obtain ⟨tk, vals⟩ := readsOk rd mem
    refine ⟨tk, fun v hv => ?_⟩
    obtain ⟨vLe, vRec⟩ := vals v hv
    have : v = .pending := le_pending (open_ ▸ vLe)
    exact ⟨Or.inl this, vRec⟩
  | ticket =>
    refine ⟨recLe, noConflict, ?_⟩
    intro rd mem
    simp only [List.mem_cons] at mem
    rcases mem with rfl | old
    · exact ⟨Nat.le_refl _, fun v hv => by simp at hv⟩
    · exact readsOk rd old
  | serve pre post t split =>
    refine ⟨recLe, noConflict, ?_⟩
    have oldOk : ReadOk s ⟨t, none⟩ := readsOk _ (by simp [split])
    intro rd mem
    simp only [List.mem_append, List.mem_cons] at mem
    rcases mem with inPre | rfl | inPost
    · exact readsOk rd (by simp [split, inPre])
    · refine ⟨oldOk.1, fun v hv => ?_⟩
      simp only [Option.some.injEq] at hv
      subst hv
      exact ⟨le_refl _, fun _ => recLe⟩
    · exact readsOk rd (by simp [split, inPost])
  | apply pre post t r split =>
    have rowOk : ReadOk s ⟨t, some r⟩ := readsOk _ (by simp [split])
    obtain ⟨tLe, rowVals⟩ := rowOk
    obtain ⟨rLe, rCurrent⟩ := rowVals r rfl
    have restOk : ∀ rd ∈ pre ++ post, ReadOk s rd := by
      intro rd mem
      simp only [List.mem_append] at mem
      rcases mem with inPre | inPost
      · exact readsOk rd (by simp [split, inPre])
      · exact readsOk rd (by simp [split, inPost])
    by_cases stale : Stale s t r
    · rw [applyRow_stale stale]
      exact ⟨recLe, noConflict, restOk⟩
    · by_cases contra : s.recorded ≠ .pending ∧ r ≠ s.recorded
      · -- A truthful current read cannot contradict a recorded terminal outcome.
        exfalso
        obtain ⟨recTerminal, differs⟩ := contra
        have recProv : s.recorded = s.prov := by
          rcases recLe with h | h
          · exact absurd h recTerminal
          · exact h
        have rPending : r = .pending := by
          rcases rLe with h | h
          · exact h
          · exact absurd (h.trans recProv.symm) differs
        have current : t = s.version := by
          apply Nat.le_antisymm tLe
          apply Nat.not_lt.mp
          intro older
          exact stale ⟨older, rPending, recTerminal⟩
        rcases rCurrent current with h | h
        · exact recTerminal h
        · exact differs h.symm
      · by_cases change : r ≠ s.recorded
        · rw [applyRow_update stale contra change]
          refine ⟨rLe, noConflict, ?_⟩
          intro rd mem
          obtain ⟨tk, vals⟩ := restOk rd mem
          refine ⟨Nat.le_succ_of_le tk, fun v hv => ?_⟩
          refine ⟨(vals v hv).1, fun eq => ?_⟩
          exact absurd (eq ▸ tk) (Nat.not_succ_le_self _)
        · rw [applyRow_same stale contra change]
          exact ⟨recLe, noConflict, restOk⟩
  | lose pre post rd split =>
    refine ⟨recLe, noConflict, ?_⟩
    intro x mem
    simp only [List.mem_append] at mem
    rcases mem with inPre | inPost
    · exact readsOk x (by simp [split, inPre])
    · exact readsOk x (by simp [split, inPost])

theorem runs_inv {s t : Sys} (h : Runs s t) (inv : Inv s) : Inv t := by
  induction h with
  | refl => exact inv
  | next step _ ih => exact ih (step_inv step inv)

/-- No false conflicts: truthful reads never raise a conflict, under any
interleaving of tickets, provider settlement, serving, loss and application. -/
theorem truthful_reads_no_conflict {s : Sys} (h : Runs init s) : s.conflict = false :=
  (runs_inv h inv_init).2.1

/-- A recorded terminal outcome is the provider's true outcome. -/
theorem recorded_terminal_truthful {s : Sys} (h : Runs init s)
    (terminal : s.recorded ≠ .pending) : s.recorded = s.prov := by
  rcases (runs_inv h inv_init).1 with p | p
  · exact absurd p terminal
  · exact p

/-- Closure for this payment needs a terminal record and no conflict. -/
def Closable (s : Sys) : Prop := s.recorded ≠ .pending ∧ s.conflict = false

/-- Regression soundness: a row that differs from a recorded terminal outcome,
and is not a stale read of an earlier point, raises a conflict. This holds for
any row, truthful or not. -/
theorem contradiction_raises_conflict (s : Sys) (t : Nat) (r : St)
    (terminal : s.recorded ≠ .pending) (differs : r ≠ s.recorded)
    (notStale : ¬ (t < s.version ∧ r = .pending)) :
    (applyRow s t r).conflict = true := by
  have h1 : ¬ Stale s t r := fun h => notStale ⟨h.1, h.2.1⟩
  have h2 : s.recorded ≠ .pending ∧ r ≠ s.recorded := ⟨terminal, differs⟩
  unfold applyRow
  rw [if_neg h1, if_pos h2]

/-- A stale refusal leaves the record, version and conflict flag unchanged. -/
theorem stale_refused (s : Sys) (t : Nat)
    (older : t < s.version) (terminal : s.recorded ≠ .pending) :
    applyRow s t .pending = s :=
  applyRow_stale ⟨older, rfl, terminal⟩

/-- Applying any row, truthful or not, never clears a conflict. -/
theorem conflict_sticky (s : Sys) (t : Nat) (r : St) (c : s.conflict = true) :
    (applyRow s t r).conflict = true := by
  unfold applyRow
  split
  · exact c
  · split
    · rfl
    · split
      · exact c
      · exact c

/-- Steps that may also apply arbitrary rows, including forged or regressing ones. -/
inductive AnyStep : Sys → Sys → Prop where
  | honest {s t : Sys} : Step s t → AnyStep s t
  | row (s : Sys) (t : Nat) (r : St) : AnyStep s (applyRow s t r)

inductive AnyRuns : Sys → Sys → Prop where
  | refl (s : Sys) : AnyRuns s s
  | next {s t u : Sys} : AnyStep s t → AnyRuns t u → AnyRuns s u

theorem anystep_sticky {s u : Sys} (step : AnyStep s u) (c : s.conflict = true) :
    u.conflict = true := by
  cases step with
  | honest h =>
    cases h with
    | settle => exact c
    | ticket => exact c
    | serve => exact c
    | apply pre post t r split => exact conflict_sticky s t r c
    | lose => exact c
  | row t r => exact conflict_sticky s t r c

/-- Once raised, a conflict blocks closure in every continuation. -/
theorem conflict_blocks_closure {s u : Sys} (h : AnyRuns s u) (c : s.conflict = true) :
    ¬ Closable u := by
  induction h with
  | refl => exact fun cl => by simp [cl.2] at c
  | next step _ ih => exact ih (anystep_sticky step c)

/-- The same rule applied without tickets: every row is treated as current. -/
inductive TicketlessStep : Sys → Sys → Prop where
  | honest {s t : Sys} : Step s t → TicketlessStep s t
  | applyCurrent (s : Sys) (pre post : List Read) (t : Nat) (r : St)
      (split : s.reads = pre ++ ⟨t, some r⟩ :: post) :
      TicketlessStep s { applyRow s s.version r with reads := pre ++ post }

inductive TicketlessRuns : Sys → Sys → Prop where
  | refl (s : Sys) : TicketlessRuns s s
  | next {s t u : Sys} : TicketlessStep s t → TicketlessRuns t u → TicketlessRuns s u

/-- Counterexecution: a pending read overtaken by a newer paid read raises a
false conflict when tickets are ignored, although every row is truthful. -/
theorem ticketless_false_conflict :
    ∃ s, TicketlessRuns init s ∧ s.conflict = true := by
  let s1 : Sys := ⟨.pending, .pending, 0, false, [⟨0, none⟩]⟩
  let s2 : Sys := ⟨.pending, .pending, 0, false, [⟨0, some .pending⟩]⟩
  let s3 : Sys := ⟨.paid, .pending, 0, false, [⟨0, some .pending⟩]⟩
  let s4 : Sys := ⟨.paid, .pending, 0, false, [⟨0, none⟩, ⟨0, some .pending⟩]⟩
  let s5 : Sys := ⟨.paid, .pending, 0, false, [⟨0, some .paid⟩, ⟨0, some .pending⟩]⟩
  let s6 : Sys := ⟨.paid, .paid, 1, false, [⟨0, some .pending⟩]⟩
  let s7 : Sys := ⟨.paid, .paid, 1, true, []⟩
  refine ⟨s7, ?_, rfl⟩
  refine .next (s := init) (t := s1) (.honest (Step.ticket init)) ?_
  refine .next (t := s2) (.honest (Step.serve s1 [] [] 0 rfl)) ?_
  refine .next (t := s3) (.honest (Step.settle s2 .paid rfl (by decide))) ?_
  refine .next (t := s4) (.honest (Step.ticket s3)) ?_
  refine .next (t := s5) (.honest (Step.serve s4 [] [⟨0, some .pending⟩] 0 rfl)) ?_
  refine .next (t := s6) (.honest (Step.apply s5 [] [⟨0, some .pending⟩] 0 .paid rfl)) ?_
  refine .next (t := s7) (.applyCurrent s6 [] [] 0 .pending rfl) ?_
  exact .refl _

#print axioms truthful_reads_no_conflict
#print axioms recorded_terminal_truthful
#print axioms contradiction_raises_conflict
#print axioms stale_refused
#print axioms conflict_sticky
#print axioms conflict_blocks_closure
#print axioms ticketless_false_conflict
end TrustBoundReconcile
