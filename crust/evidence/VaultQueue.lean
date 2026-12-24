/-!
The share accounting of the Percolator vault withdrawal queue: one vault and one receipt.
Ops 5 (request), 6 (cancel) and 9 (settle), read from src/Vault/Module.antt and the Crust ports
crust/vault_op56.crust and crust/vault_op9.crust. Core Lean only: no imports and no axioms of its own.

Left out: accounts, signers, keys, PDAs, the CPI that moves tokens, and how NAV is computed. NAV is an input.
Numbers are natural numbers. Where the program refuses a u64 overflow, the model refuses too.
-/

namespace VaultQueue

def U64 : Nat := 2 ^ 64
/-- DEAD_PV_SHARES: shares that can never leave the vault. -/
def deadShares : Nat := 1000

structure State where
  total : Nat         -- vault: all shares
  totalPending : Nat  -- vault: shares queued by every receipt
  shares : Nat        -- receipt
  pending : Nat       -- receipt: shares queued
  unlock : Nat        -- receipt: first slot at which the queue may settle
  exitCap : Nat       -- receipt: most the queue may be paid, fixed at request
  lastDeposit : Nat   -- receipt
  deriving Repr

/-- Op 5. `req` shares, at NAV `nav`, in slot `slot`, with the vault's withdrawal delay. -/
def request (s : State) (req nav slot delay : Nat) : Option State :=
  if 0 < req ∧ req ≤ s.shares ∧ s.shares ≤ s.total ∧ deadShares ≤ s.total - req ∧ s.pending = 0
      ∧ slot + delay < U64 ∧ s.totalPending + req < U64 then
    some { s with totalPending := s.totalPending + req, pending := req, unlock := slot + delay,
                  exitCap := req * nav / s.total }
  else none

/-- Op 6. -/
def cancel (s : State) : Option State :=
  if s.pending ≤ s.totalPending then
    some { s with totalPending := s.totalPending - s.pending, pending := 0, unlock := 0, exitCap := 0 }
  else none

/-- What Op 9 pays: the live pro-rata value, but never more than the cap fixed at request. -/
def payout (s : State) (nav : Nat) : Nat := min (s.pending * nav / s.total) s.exitCap

/-- Op 9. Gives the new state and the amount paid. -/
def settle (s : State) (nav slot lockup : Nat) : Option (State × Nat) :=
  if 0 < s.pending ∧ s.pending ≤ s.shares ∧ s.shares ≤ s.total ∧ deadShares ≤ s.total - s.pending
      ∧ s.pending ≤ s.totalPending ∧ s.unlock ≤ slot ∧ s.lastDeposit + lockup ≤ slot then
    some ({ s with total := s.total - s.pending, totalPending := s.totalPending - s.pending,
                   shares := s.shares - s.pending, pending := 0, unlock := 0, exitCap := 0 }, payout s nav)
  else none

/-- One transaction. A refused one changes nothing. -/
inductive Op where
  | request (req nav slot delay : Nat)
  | cancel
  | settle (nav slot lockup : Nat)

def step (s : State) : Op → State
  | .request r n t d => (request s r n t d).getD s
  | .cancel => (cancel s).getD s
  | .settle n t l => ((settle s n t l).map Prod.fst).getD s

/-- The queue is covered by shares the receipt and the vault really have. -/
def Backed (s : State) : Prop :=
  s.pending ≤ s.shares ∧ s.shares ≤ s.total ∧ s.pending ≤ s.totalPending

/-! ## The rules in SPEC.md -/

theorem settle_never_pays_more_than_the_request_cap {s s' : State} {nav slot lockup pay : Nat}
    (h : settle s nav slot lockup = some (s', pay)) : pay ≤ s.exitCap := by
  unfold settle at h
  split at h <;> simp at h
  rw [← h.2]; exact Nat.min_le_right _ _

theorem settle_never_pays_more_than_pro_rata {s s' : State} {nav slot lockup pay : Nat}
    (h : settle s nav slot lockup = some (s', pay)) : pay * s.total ≤ s.pending * nav := by
  unfold settle at h
  split at h <;> simp at h
  rw [← h.2]
  exact Nat.le_trans (Nat.mul_le_mul_right _ (Nat.min_le_left _ _)) (Nat.div_mul_le_self _ _)

theorem settle_burns_exactly_the_queue {s s' : State} {nav slot lockup pay : Nat}
    (h : settle s nav slot lockup = some (s', pay)) :
    s'.total + s.pending = s.total ∧ s'.totalPending + s.pending = s.totalPending
      ∧ s'.shares + s.pending = s.shares := by
  unfold settle at h
  split at h <;> simp at h
  rw [← h.1]; simp; omega

theorem a_settled_queue_cannot_settle_again {s s' : State} {nav slot lockup pay : Nat}
    (h : settle s nav slot lockup = some (s', pay)) (nav' slot' lockup' : Nat) :
    settle s' nav' slot' lockup' = none := by
  unfold settle at h
  split at h <;> simp at h
  rw [← h.1]; simp [settle]

theorem settle_never_lowers_the_value_of_remaining_shares {s s' : State} {nav slot lockup pay : Nat}
    (h : settle s nav slot lockup = some (s', pay)) : nav * s'.total ≤ (nav - pay) * s.total := by
  have hp := settle_never_pays_more_than_pro_rata h
  have hb := (settle_burns_exactly_the_queue h).1
  have e : nav * s'.total + s.pending * nav = nav * s.total := by
    rw [← hb, Nat.mul_add, Nat.mul_comm s.pending nav]
  rw [Nat.sub_mul]; omega

theorem settle_leaves_the_dead_shares {s s' : State} {nav slot lockup pay : Nat}
    (h : settle s nav slot lockup = some (s', pay)) : deadShares ≤ s'.total := by
  unfold settle at h
  split at h <;> simp at h
  rename_i c
  rw [← h.1]; exact c.2.2.2.1

theorem a_request_waits_out_its_delay {s s₁ s₂ : State} {req nav slot delay nav' slot' lockup pay : Nat}
    (h₁ : request s req nav slot delay = some s₁) (h₂ : settle s₁ nav' slot' lockup = some (s₂, pay)) :
    slot + delay ≤ slot' := by
  unfold request at h₁
  split at h₁ <;> simp at h₁
  unfold settle at h₂
  split at h₂ <;> simp at h₂
  rename_i c
  rw [← h₁] at c; exact c.2.2.2.2.2.1

theorem cancel_gives_back_what_request_queued {s s₁ : State} {req nav slot delay : Nat}
    (h : request s req nav slot delay = some s₁) :
    ∃ s₂, cancel s₁ = some s₂ ∧ s₂.total = s.total ∧ s₂.totalPending = s.totalPending
      ∧ s₂.shares = s.shares ∧ s₂.pending = 0 := by
  unfold request at h
  split at h <;> simp at h
  subst h
  simp [cancel]

theorem step_keeps_backed (s : State) (op : Op) (h : Backed s) : Backed (step s op) := by
  obtain ⟨h1, h2, h3⟩ := h
  cases op with
  | request r n t d =>
    simp only [step, request]; split
    · simp [Backed]; omega
    · exact ⟨h1, h2, h3⟩
  | cancel =>
    simp only [step, cancel, ite_eq_left h3]
    simp [Backed]; omega
  | settle n t l =>
    simp only [step, settle]; split
    · simp [Backed]; omega
    · exact ⟨h1, h2, h3⟩

theorem the_queue_stays_backed_through_any_history (ops : List Op) (s : State) (h : Backed s) :
    Backed (ops.foldl step s) := by
  induction ops generalizing s with
  | nil => exact h
  | cons op rest ih => exact ih _ (step_keeps_backed s op h)

/-! The next four are by mrbuho-O, from Solizardking/Crust#268. -/

theorem settle_pays_the_smaller_of_cap_and_pro_rata {s s' : State} {nav slot lockup pay : Nat}
    (h : settle s nav slot lockup = some (s', pay)) : pay = min (s.pending * nav / s.total) s.exitCap := by
  unfold settle at h
  split at h <;> simp at h
  exact h.2.symm

theorem settle_waits_out_the_deposit_lockup {s s' : State} {nav slot lockup pay : Nat}
    (h : settle s nav slot lockup = some (s', pay)) : s.lastDeposit + lockup ≤ slot := by
  unfold settle at h
  split at h <;> simp at h
  rename_i c
  exact c.2.2.2.2.2.2

theorem a_request_fixes_the_cap_and_queue {s s' : State} {req nav slot delay : Nat}
    (h : request s req nav slot delay = some s') :
    s'.exitCap = req * nav / s.total ∧ s'.pending = req ∧ s'.totalPending = s.totalPending + req
      ∧ s'.unlock = slot + delay := by
  unfold request at h
  split at h <;> simp at h
  subst h
  simp

theorem a_settle_waits_for_the_stored_unlock {s s' : State} {nav slot lockup pay : Nat}
    (h : settle s nav slot lockup = some (s', pay)) : s.unlock ≤ slot := by
  unfold settle at h
  split at h <;> simp at h
  rename_i c
  exact c.2.2.2.2.2.1

end VaultQueue
