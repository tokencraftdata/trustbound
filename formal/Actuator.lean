import Admission

/- Contract model of ONE actuator controller's command queue, not of any robot
middleware or hardware. A command may run only if the gate granted it (rights);
`send` places a granted command in the controller's queue, `execute` runs a
queued command (the physical effect), and `flush` makes a command terminal
without effect, removing it from the queue and tombstoning it so that it can
never be granted, queued or run again. Executed and flushed are final. These
are explicit premises (A4); nothing here verifies a controller implementation.
-/
namespace TrustBoundActuator
open TrustBoundAdmission

structure Ctrl where
  core : State
  queued : List Nat
  terminal : List Nat
  deriving DecidableEq, Repr

def start : Ctrl := ⟨initial, [], []⟩

inductive CtrlStep : Ctrl → Ctrl → Prop where
  | register (s : Ctrl) (id : Nat) (isOpen : s.core.closed = false)
      (fresh : id ∉ s.core.journal) :
      CtrlStep s { s with core := { s.core with journal := id :: s.core.journal } }
  | grant (s : Ctrl) (id : Nat) (isOpen : s.core.closed = false)
      (recorded : id ∈ s.core.journal) (unused : id ∉ s.core.issued)
      (notTerminal : id ∉ s.terminal) :
      CtrlStep s { s with core := { s.core with
        issued := id :: s.core.issued, rights := id :: s.core.rights } }
  | send (s : Ctrl) (id : Nat) (authorized : id ∈ s.core.rights) :
      CtrlStep s { s with queued := id :: s.queued }
  | execute (s : Ctrl) (id : Nat) (queuedNow : id ∈ s.queued) :
      CtrlStep s { s with terminal := id :: s.terminal, queued := s.queued.filter (· != id), core := { s.core with
        rights := s.core.rights.filter (· != id), effects := id :: s.core.effects } }
  | flush (s : Ctrl) (id : Nat) (notTerminal : id ∉ s.terminal) :
      CtrlStep s { s with terminal := id :: s.terminal, queued := s.queued.filter (· != id), core := { s.core with
        rights := s.core.rights.filter (· != id) } }
  | fence (s : Ctrl) : CtrlStep s { s with core := { s.core with closed := true } }
  -- Telemetry reads, lost acknowledgements, duplicate or refused deliveries
  -- and rejected requests stutter.
  | stutter (s : Ctrl) : CtrlStep s s

/-- Every queued command still holds a right, and no terminal command does. -/
def Inv (s : Ctrl) : Prop :=
  (∀ id, id ∈ s.queued → id ∈ s.core.rights) ∧
  (∀ id, id ∈ s.terminal → id ∉ s.core.rights)

theorem start_inv : Inv start := by
  constructor <;> intro id h <;> simp [start] at h

theorem step_inv {s t : Ctrl} (h : CtrlStep s t) (inv : Inv s) : Inv t := by
  obtain ⟨queuedRights, discharged⟩ := inv
  cases h with
  | register id op fresh => exact ⟨queuedRights, discharged⟩
  | grant id op recorded unused nt =>
    refine ⟨fun x q => List.mem_cons_of_mem id (queuedRights x q), ?_⟩
    intro x term right
    simp only [List.mem_cons] at right
    rcases right with rfl | old
    · exact nt term
    · exact discharged x term old
  | send id authorized =>
    refine ⟨?_, discharged⟩
    intro x q
    simp only [List.mem_cons] at q
    rcases q with rfl | old
    · exact authorized
    · exact queuedRights x old
  | execute id queuedNow =>
    refine ⟨?_, ?_⟩
    · intro x q
      have member := List.mem_filter.mp q
      exact List.mem_filter.mpr ⟨queuedRights x member.1, member.2⟩
    · intro x term right
      have member := List.mem_filter.mp right
      simp only [List.mem_cons] at term
      rcases term with rfl | old
      · simp at member
      · exact discharged x old member.1
  | flush id nt =>
    refine ⟨?_, ?_⟩
    · intro x q
      have member := List.mem_filter.mp q
      exact List.mem_filter.mpr ⟨queuedRights x member.1, member.2⟩
    · intro x term right
      have member := List.mem_filter.mp right
      simp only [List.mem_cons] at term
      rcases term with rfl | old
      · simp at member
      · exact discharged x old member.1
  | fence => exact ⟨queuedRights, discharged⟩
  | stutter => exact ⟨queuedRights, discharged⟩

theorem runs_inv {s t : Ctrl} (h : ExternalRuns CtrlStep s t) (inv : Inv s) : Inv t := by
  induction h with
  | refl => exact inv
  | next step rest ih => exact ih (step_inv step inv)

theorem ctrl_step_refines {s t : Ctrl} (h : CtrlStep s t) (inv : Inv s) :
    Runs s.core t.core := by
  cases h with
  | register id op fresh => exact Runs.next (Step.record s.core id op fresh) (Runs.refl _)
  | grant id op recorded unused nt =>
    exact Runs.next (Step.grant s.core id op recorded unused) (Runs.refl _)
  | send => exact Runs.refl _
  | execute id queuedNow =>
    exact Runs.next (Step.deliver s.core id (inv.1 id queuedNow)) (Runs.refl _)
  | flush id nt => exact Runs.next (Step.cancel s.core id) (Runs.refl _)
  | fence => exact Runs.next (Step.fence s.core) (Runs.refl _)
  | stutter => exact Runs.refl _

/-- Every controller run is an admission-model run of its core. -/
theorem ctrl_runs_refine {s t : Ctrl} (h : ExternalRuns CtrlStep s t) (inv : Inv s) :
    Runs s.core t.core := by
  induction h with
  | refl => exact Runs.refl _
  | next step rest ih => exact runs_trans (ctrl_step_refines step inv) (ih (step_inv step inv))

/-- A queued command is outstanding authority: draining rights empties the queue. -/
theorem queued_commands_are_rights {s : Ctrl} (past : ExternalRuns CtrlStep start s) :
    ∀ id, id ∈ s.queued → id ∈ s.core.rights :=
  (runs_inv past start_inv).1

/-- Once flushed (terminal without effect), a command never takes effect. -/
theorem flushed_never_executes {s t : Ctrl} (past : ExternalRuns CtrlStep start s)
    (id : Nat) (term : id ∈ s.terminal) (noEffect : id ∉ s.core.effects)
    (future : ExternalRuns CtrlStep s t) :
    id ∈ t.terminal ∧ id ∉ t.core.effects := by
  have inv := runs_inv past start_inv
  clear past
  induction future with
  | refl => exact ⟨term, noEffect⟩
  | next step rest ih =>
    apply ih
    · cases step <;> simp_all
    · cases step with
      | execute x queuedNow =>
        intro effect
        simp only [List.mem_cons] at effect
        rcases effect with rfl | old
        · exact inv.2 _ term (inv.1 _ queuedNow)
        · exact noEffect old
      | _ => simp_all
    · exact step_inv step inv

/-- A fence alone does not stop a queued command. -/
theorem fenced_queue_executes :
    ∃ s t, ExternalRuns CtrlStep start s ∧ s.core.closed = true ∧
      CtrlStep s t ∧ t.core.effects ≠ s.core.effects := by
  let s1 : Ctrl := { start with core := { initial with journal := [1] } }
  let s2 : Ctrl := { s1 with core := { s1.core with issued := [1], rights := [1] } }
  let s3 : Ctrl := { s2 with queued := [1] }
  let s4 : Ctrl := { s3 with core := { s3.core with closed := true } }
  refine ⟨s4, { s4 with queued := [], terminal := [1], core := { s4.core with rights := [], effects := [1] } },
    ?_, rfl, ?_, by decide⟩
  · refine .next (CtrlStep.register start 1 rfl (by decide)) ?_
    refine .next (CtrlStep.grant s1 1 rfl (by decide) (by decide) (by decide)) ?_
    refine .next (CtrlStep.send s2 1 (by decide)) ?_
    exact .next (CtrlStep.fence s3) (.refl _)
  · exact CtrlStep.execute s4 1 (by decide)

/-- Halted and every journaled command executed or flushed: exact closure for
every continuation, with the executed commands as the reports. -/
theorem halted_queue_closes {s t : Ctrl} (past : ExternalRuns CtrlStep start s)
    (closed : s.core.closed = true)
    (resolved : ∀ id, id ∈ s.core.journal → id ∈ s.terminal)
    (reported : Nat → Prop)
    (truthful : ∀ id, id ∈ s.core.journal → (reported id ↔ id ∈ s.core.effects))
    (future : ExternalRuns CtrlStep s t) :
    (∀ id, id ∈ t.core.effects ↔ id ∈ s.core.journal ∧ reported id) ∧ t.core.rights = [] ∧
      t.queued = [] := by
  have inv := runs_inv past start_inv
  have exact := reconciled_fence_complete (ctrl_runs_refine past start_inv) closed reported
    (fun id j => inv.2 id (resolved id j)) truthful (ctrl_runs_refine future inv)
  refine ⟨exact.1, exact.2, ?_⟩
  have queuedRights := (runs_inv future inv).1
  cases h : t.queued with
  | nil => rfl
  | cons id rest =>
    have member : id ∈ t.core.rights := queuedRights id (by simp [h])
    rw [exact.2] at member
    simp at member

#print axioms queued_commands_are_rights
#print axioms ctrl_runs_refine
#print axioms flushed_never_executes
#print axioms fenced_queue_executes
#print axioms halted_queue_closes
end TrustBoundActuator
