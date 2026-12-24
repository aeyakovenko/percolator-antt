# Vault withdrawal queue: the rules

One vault and one receipt. Ops 5 (request), 6 (cancel) and 9 (settle). Each rule has three parts: a sentence, the same
thing in Lean, and a theorem of that name in `VaultQueue.lean`. `python3 crust/evidence_check.py` makes Lean check that
the theorem is proved and says exactly what is written here.

**No tool checks that a sentence matches the Lean under it.** That part is for a reader.

- **R-1 `settle_never_pays_more_than_the_request_cap`**: a settle pays at most the cap fixed when the withdrawal was requested.

  ```lean
  ∀ {s s' : State} {nav slot lockup pay : Nat},
    settle s nav slot lockup = some (s', pay) → pay ≤ s.exitCap
  ```

- **R-2 `settle_never_pays_more_than_pro_rata`**: a settle pays at most the queued shares' fraction of the vault's value.

  ```lean
  ∀ {s s' : State} {nav slot lockup pay : Nat},
    settle s nav slot lockup = some (s', pay) → pay * s.total ≤ s.pending * nav
  ```

- **R-3 `settle_burns_exactly_the_queue`**: the vault's shares, its pending shares and the receipt's shares each drop by exactly the queued amount.

  ```lean
  ∀ {s s' : State} {nav slot lockup pay : Nat},
    settle s nav slot lockup = some (s', pay) →
      s'.total + s.pending = s.total ∧ s'.totalPending + s.pending = s.totalPending
        ∧ s'.shares + s.pending = s.shares
  ```

- **R-4 `a_settled_queue_cannot_settle_again`**: a second settle of the same queue is refused, whatever the NAV and slot.

  ```lean
  ∀ {s s' : State} {nav slot lockup pay : Nat},
    settle s nav slot lockup = some (s', pay) →
      ∀ (nav' slot' lockup' : Nat), settle s' nav' slot' lockup' = none
  ```

- **R-5 `settle_never_lowers_the_value_of_remaining_shares`**: value per share for everyone still in the vault does not go down, at the NAV given to that settle.

  ```lean
  ∀ {s s' : State} {nav slot lockup pay : Nat},
    settle s nav slot lockup = some (s', pay) → nav * s'.total ≤ (nav - pay) * s.total
  ```

- **R-6 `settle_leaves_the_dead_shares`**: at least 1,000 shares stay in the vault.

  ```lean
  ∀ {s s' : State} {nav slot lockup pay : Nat},
    settle s nav slot lockup = some (s', pay) → 1000 ≤ s'.total
  ```

- **R-7 `a_request_waits_out_its_delay`**: a request cannot settle before its slot plus the vault's delay, when nothing else happens in between. R-13 covers the rest.

  ```lean
  ∀ {s s₁ s₂ : State} {req nav slot delay nav' slot' lockup pay : Nat},
    request s req nav slot delay = some s₁ → settle s₁ nav' slot' lockup = some (s₂, pay) →
      slot + delay ≤ slot'
  ```

- **R-8 `cancel_gives_back_what_request_queued`**: cancelling a request restores the vault's and the receipt's share counts. The old unlock slot and cap are not restored.

  ```lean
  ∀ {s s₁ : State} {req nav slot delay : Nat},
    request s req nav slot delay = some s₁ →
      ∃ s₂, cancel s₁ = some s₂ ∧ s₂.total = s.total ∧ s₂.totalPending = s.totalPending
        ∧ s₂.shares = s.shares ∧ s₂.pending = 0
  ```

- **R-9 `the_queue_stays_backed_through_any_history`**: if the queue starts covered by the receipt's shares and the vault's counters, it stays covered after any sequence of requests, cancels and settles.

  ```lean
  ∀ (ops : List Op) (s : State),
    s.pending ≤ s.shares ∧ s.shares ≤ s.total ∧ s.pending ≤ s.totalPending →
      let s' := ops.foldl (fun s op => match op with
        | .request req nav slot delay => (request s req nav slot delay).getD s
        | .cancel => (cancel s).getD s
        | .settle nav slot lockup => ((settle s nav slot lockup).map Prod.fst).getD s) s
      s'.pending ≤ s'.shares ∧ s'.shares ≤ s'.total ∧ s'.pending ≤ s'.totalPending
  ```

- **R-10 `settle_pays_the_smaller_of_cap_and_pro_rata`**: a settle pays exactly the smaller of the cap and the queued shares' fraction of the vault's value, rounded down.

  ```lean
  ∀ {s s' : State} {nav slot lockup pay : Nat},
    settle s nav slot lockup = some (s', pay) → pay = min (s.pending * nav / s.total) s.exitCap
  ```

- **R-11 `settle_waits_out_the_deposit_lockup`**: a settle waits until the last deposit's slot plus the lockup.

  ```lean
  ∀ {s s' : State} {nav slot lockup pay : Nat},
    settle s nav slot lockup = some (s', pay) → s.lastDeposit + lockup ≤ slot
  ```

- **R-12 `a_request_fixes_the_cap_and_queue`**: a request sets the cap to the requested shares' fraction of the vault's value at that moment, queues exactly those shares, and sets the unlock slot.

  ```lean
  ∀ {s s' : State} {req nav slot delay : Nat},
    request s req nav slot delay = some s' →
      s'.exitCap = req * nav / s.total ∧ s'.pending = req ∧ s'.totalPending = s.totalPending + req
        ∧ s'.unlock = slot + delay
  ```

- **R-13 `a_settle_waits_for_the_stored_unlock`**: a settle waits for the unlock slot stored on the receipt.

  ```lean
  ∀ {s s' : State} {nav slot lockup pay : Nat},
    settle s nav slot lockup = some (s', pay) → s.unlock ≤ slot
  ```

R-10 to R-13 were proposed and proved by mrbuho-O in [Crust#268](https://github.com/Solizardking/Crust/pull/268).

To add a rule, write its sentence and its Lean statement here, and a theorem of the same name. A rule without a proof
is reported as a failure.
