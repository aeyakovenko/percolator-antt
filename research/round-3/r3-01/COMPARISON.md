# R3-01 — Comparison with aeyakovenko/lean-svm#248

**Status: proposed research — not funded/activated.**

Source: [lean-svm#248 "One invariant over two programs"](https://github.com/aeyakovenko/lean-svm/issues/248),
by aeyakovenko, opened 2026-12-24. Summarized in our own words; the issue text is the authority.

## What the upstream issue asks for

- An invariant that speaks of the accounts of two programs (for example a pool of one program and the
  market paired with it in another) has no rule in the Lean-SVM SDK. `EntryStep` and `HistoryPath`
  describe one deployment, and every other program is a stranger in them.
- The removed `DslCalleeComp` had one theorem, `twoProg_trace_preserves_joint`, for its own contract
  type with calls to the second program built in. No program used it, and it went with the old handler
  forms (#210).
- Percolator currently writes its own two-deployment steps by hand: `CoreRuns`/`Step` in
  `Percolator/Insurance/Audit/ShareValue.lean` (programs that call each other) and
  `Strangers`/`JoinedStep` in `Percolator/Incentives/Audit/History.lean` (programs that do not).
- Proposed SDK rule: one step for any two deployments, with the signer rule and the rule against
  entering a program twice, and one induction rule. Three cases are left to the program: an instruction
  of A together with the instructions of B that its calls ran, the same the other way round, and a third
  program. Programs that do not call each other are the simple case.
- Done when both Percolator pages use the SDK rule and their own steps are gone.

## What this Crust model provides

| Question | Upstream #248 goal | This R3-01 model |
| --- | --- | --- |
| Scope | A general rule for any two deployments | One fixed pair of synthetic ledgers |
| Level | Lean theorems about Lean-SVM steps and traces | Crust functions over `u64`, checked by finite replay and bounded enumeration; Z3 proofs only of each ledger's own rules |
| Calls between programs | Modeled: A's instruction with the B instructions its calls ran | Not modeled. The coordinated step is one atomic function (Crust cannot call other programs) |
| Signer rule | Part of the proposed SDK rule | Not modeled |
| Entering a program twice | Part of the proposed SDK rule | Not modeled |
| Third program | A case left to the program | Kind 5, an identity step (assumption 3) |
| Programs that do not call each other | The simple case | Kinds 1, 2 and 5 are independent ledger steps; kinds 3 and 4 are coordinated |
| Induction | One induction rule | None. Preservation is checked on fixtures and within bounds only |
| Single vs joint evidence | Not separated in the issue | Separated: local Z3 proofs, and joint replay showing local checks can all hold while `J` fails |

## Evidence boundaries

- Established here: for the synthetic model, the listed fixtures behave as written; within the stated
  bounds every permitted transition kept `J`; faulty single-sided steps break `J` while both local
  checks stay true; each ledger program's written rules are proved on its compiled bytes.
- Not established here: any theorem about two deployments in general, any theorem about upstream
  programs, anything about CPI, signers or reentrancy, and any inductive result.

## Gaps to close for a stronger independent reference

1. A machine-checked inductive preservation proof of `J` for the synthetic model (for example in Lean
   4.36.0), over traces of arbitrary length.
2. An explicit model of a call from one ledger to the other, including failure of the callee and
   rollback, once a supported Crust construct exists, or in a separate Lean model.
3. Signer and re-entry conditions stated as assumptions or modeled explicitly.
4. Independent reviewer rerun from a clean checkout.
