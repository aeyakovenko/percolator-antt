# R3-01 — Joint invariant reference model (Crust × Percolator Round 3)

**Status: proposed research — not funded/activated. Owner approval required before publishing,
funding or sharing upstream.** Nothing here is a bounty offer, and no payment is promised.

Upstream reference: [aeyakovenko/lean-svm#248 "One invariant over two programs"](https://github.com/aeyakovenko/lean-svm/issues/248),
opened by aeyakovenko on 2026-12-24 (open when read on 2026-12-24). This directory is an independent,
synthetic Crust demonstration inspired by that issue. It is not a solution to it, not a contribution to
Lean-SVM, and not endorsed by its author.

## The example

Two small fictional ledgers that keep books about the same units:

- **Pool ledger (program A)**: `pool_cash` (units the pool holds) and `pool_issued` (units issued to the pair).
- **Market ledger (program B)**: `market_held` (units the market holds) and `market_seen_issued`
  (the market's own copy of the issued total).

The joint state is `S = (pool_cash, pool_issued, market_held, market_seen_issued)`. All participants and
numbers are invented.

### Invariant, in plain language

> The units the pool holds plus the units the market holds always equal the total the pool says was
> issued, and the market's copy of that total always agrees with the pool's.

Formally, `J(S)`: `pool_cash + market_held == pool_issued` and `market_seen_issued == pool_issued`.
(`joint_model.crust` writes the sum without addition, as `market_held == pool_issued - pool_cash` after
`pool_cash <= pool_issued`, so the check itself cannot overflow `u64`.)

Each ledger alone can only check its own fields:

- pool: `pool_cash <= pool_issued`
- market: `market_held <= market_seen_issued`

### Permitted transitions

| Kind | Step | Effect |
| --- | --- | --- |
| 1 | pool deposit `a > 0` | `pool_cash += a`, `pool_issued += a`, `market_seen_issued += a` |
| 2 | pool withdraw `a > 0`, `a <= pool_cash` | `pool_cash -= a`, `pool_issued -= a`, `market_seen_issued -= a` |
| 3 | pool → market `a > 0`, `a <= pool_cash`, market guard `market_held + a <= market_seen_issued` | `pool_cash -= a`, `market_held += a` |
| 4 | market → pool `a > 0`, `a <= market_held`, pool guard `pool_cash + a <= pool_issued` | `market_held -= a`, `pool_cash += a` |
| 5 | third program | no ledger changes |

A step that fails a guard is rejected and leaves every field unchanged. Kinds 6, 7 and 8 are deliberately
faulty steps used only as negative evidence: 6 debits the pool without crediting the market, 7 debits the
market without crediting the pool, and 8 withdraws from the pool without updating the market's copy.

### Assumptions

1. All values are `u64`; Crust arithmetic is checked, and overflow or underflow stops the step.
2. A coordinated cross-program step (kinds 3 and 4) is modeled as **one atomic function over both
   ledgers**. Crust program syntax cannot call another program, so no CPI, signer rule, account
   ownership rule or reentrancy rule is modeled.
3. Only the listed steps change the ledgers. Kind 5 stands for every instruction of any other program.
4. Ledgers start at `(0, 0, 0, 0)`, which satisfies `J`.
5. Deposits and withdrawals are the only steps that change the issued total, and they update both copies.
6. Units are abstract numbers. There are no tokens, lamports, prices, shares or rounding.

## Files

| File | Purpose |
| --- | --- |
| `joint_model.crust` | Joint transition model and invariant checks, Crust functions over `u64` |
| `pool_ledger.crust` | Program A as a Crust `program` with its own `always` rule |
| `market_ledger.crust` | Program B as a Crust `program` with its own `always` rule |
| `fixtures.json` | Hand-written deterministic fixtures: ordinary steps, rejected inputs, overflow, faulty steps |
| `run_r3_01.py` | Offline replay; writes the JSON receipt to stdout |
| `receipts/r3-01-receipt.json` | Receipt from the recorded run |
| `COMPARISON.md` | Model guarantees, evidence boundaries and gaps vs lean-svm#248 |

## Rerun from a clean checkout

```sh
git clone https://github.com/Solizardking/percolator-crust.git
cd percolator-crust && git checkout research/r3-01-joint-invariants
git clone https://github.com/Solizardking/Crust.git /tmp/crust-r3 && git -C /tmp/crust-r3 checkout c8009ac2f029bca4f25b2b2aa874b8e5f329ecc9

# Joint fixtures and bounded enumeration only (Python 3.10+, standard library):
python3 research/round-3/r3-01/run_r3_01.py --crust-home /tmp/crust-r3 --skip-programs

# Full run, including the Z3 proofs of both ledger programs (needs z3-solver 5.5.0):
python3 -m pip install z3-solver==5.5.0
python3 research/round-3/r3-01/run_r3_01.py --crust-home /tmp/crust-r3 > /tmp/r3-01-receipt.json
diff <(git show HEAD:research/round-3/r3-01/receipts/r3-01-receipt.json) /tmp/r3-01-receipt.json
```

The runner refuses a Crust checkout that is not clean at `c8009ac2` unless
`--allow-unpinned-local-tree` is given; in that case the receipt says `"crust_checkout_pin_verified": false`.
Exit code 0 means every check held.

## What the recorded run established

From `receipts/r3-01-receipt.json` (Crust `c8009ac2`, clean; Python 3.13.5; Z3 5.5.0):

- **Fixtures**: 20 steps — 11 accepted permitted steps, 9 rejected invalid inputs (zero amount, unknown
  kind, insufficient cash or units, overflow, receiving-ledger guard), and 3 faulty single-sided steps
  that were accepted by their own guards but broke `J`. Every step matched the hand-written expectation
  and an independent Python transcription of the model. The interpreter and the generated Python
  backend agreed on every call.
- **Bounded enumeration**: from the initial state, every state reachable by permitted steps of kinds 1–5
  with amounts up to 3 and all fields at most 6: 28 states, 212 permitted transitions, 226 rejected
  steps. `J` and both local checks held after every permitted transition. This is exhaustive **only
  within these bounds**.
- **Negative evidence**: from every reachable bounded state, 138 faulty steps of kinds 6–8 were
  permitted by their guards; all 138 broke `J`, and all 138 kept **both** single-ledger checks true.
  So the two local checks together do not imply the joint invariant.
- **Single-program evidence**: `crust program` compiled each ledger to sBPF and proved every rule
  written in it with Z3: pool 10/10, market 9/9, status `proved`.

Two reruns produced byte-identical receipts (SHA-256
`c93a04beee5daa1e5d9fb903d4af00c1dcea82fdc9dbf626ea71180c5a5413d4`).

## Evidence boundaries and limitations

- The joint-state evidence is finite testing plus bounded enumeration. It is **not a theorem**. No
  induction over arbitrary traces or unbounded values was machine-checked.
- The single-program proofs cover only the rules written in each file, over each program's compiled
  bytes, under the prover's documented assumptions (its sBPF model, Z3, input layout, rollback on
  error). They say nothing about the other ledger.
- Nothing here shows anything about upstream Percolator or Lean-SVM programs, real CPI behavior,
  deployed programs, or the runtime.
- Capability gap: Crust `program` syntax cannot call other programs
  ([docs/write-a-program.md, "Not supported yet"](https://github.com/Solizardking/Crust/blob/c8009ac2f029bca4f25b2b2aa874b8e5f329ecc9/docs/write-a-program.md)),
  a file can declare only one `program`, and `always` rules can only speak about the program's own
  accounts. A program can read another program's account (`account X from "<address>" tagged "..."`),
  but only read it, it takes no `always` rules, and the proof says nothing about what the other program
  writes. So the joint step and the joint invariant are expressed in the Crust **function** layer and
  checked by the Python runner, not proved as program rules.
- The faulty steps are modeling devices. They are not attacks and do not reproduce any vulnerability.

## AI contribution disclosure

Prepared with an AI coding assistant (Grok Bot) at the owner's request on 2026-12-24. The assistant
wrote the model, fixtures, runner and documentation and ran the commands recorded here. A human owner
review and an independent reviewer rerun are still required before any claim is promoted.
