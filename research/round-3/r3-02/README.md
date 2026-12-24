# R3-02 — Withdrawal and reward accounting (Crust × Percolator Round 3)

**Status: independent offline reference model for activated Round 3 slot `R3-02`.** No claim is made about deployed liquidity, payout liveness, production security, full Percolator correctness, or upstream endorsement.

Upstream context (read-only references, pinned `aeyakovenko/percolator-lean` `main` `a09b1fb0ed76532309c7555b886f79dbfe9cc3af`):
- [`percolator-lean#443`](https://github.com/aeyakovenko/percolator-lean/issues/443) — "Insurance: everybody can leave a pool one after the other, and the last one is still paid" (being worked on upstream; **not attempted here**).
- [`percolator-lean#437`](https://github.com/aeyakovenko/percolator-lean/issues/437) — "Reward: once an epoch is over, everybody who bid is paid".
- Related: [`percolator-lean#442`](https://github.com/aeyakovenko/percolator-lean/issues/442) — "Core: when every market of a DEX is over, everybody leaves with their money, also who has positions in several markets".

All participants, weights, shares, and balances in this directory are fictional integer values processed strictly offline.

## Acceptance checklist mapping (`docs/round-3/R3-02-withdrawal-reward-accounting.md`)

- [x] **Written conservation rule** for both the fixed-epoch reward pot and sequential share-burn pool (below and in receipt `policy`).
- [x] **Entitlement definition** for each fictional participant in both modes (below and in receipt `policy`).
- [x] **Exact rounding policy** and where the remainder stays in both modes.
- [x] **Completion predicate** defining when all modeled claims are finished.
- [x] **Bounded offline order comparisons** — exhaustive permutations for `n=3` (6), `n=4` (24), `n=5` (120) = 150 orders × 2 modes (300 runs), plus 96 `SplitMix64`-sampled sequences for `n=8, 12, 16` × 2 modes (192 runs), with raw per-order results in the receipt.
- [x] **Explicit list of excluded behavior** (below and in receipt `excluded_behaviors`).
- [x] **Deterministic JSON receipt** separating `exhaustive_finite_checks`, `sampled_tests`, and `formal_theorems`, plus modeled rule count and fixture results.
- [x] **No overclaims** about actual deployed liquidity, payout liveness, or full Percolator correctness.
- [x] **Pinned source and toolchain**, one clean rerun command block, AI disclosure, and honest limitations.

## Two accounting modes

### Mode 1 — Fixed-epoch reward pot (`pot_*`, inspired by `#437`)

A settled reward epoch holds `funded` integer units allocated across `n` fictional participants (`1 <= n <= 32`) with static positive weights `w_i` summing to `total_weight = W`.

- **Conservation rule:** `paid_total <= funded`, `cash_remaining == funded - paid_total`, and `unclaimed_weight <= total_weight` (written without addition to avoid `u64` overflow).
- **Entitlement formula:** `pot_entitlement(funded, w_i, W) = floor((funded * w_i) / W)`, computed with widened exact multiplication so large inputs where `funded * w_i > 2^64 - 1` do not overflow.
- **Rounding policy:** round down (floor division) to integer units using the fixed epoch numerator `funded` and fixed denominator `total_weight`.
- **Remainder location:** unrounded floor dust `funded - sum_i floor((funded * w_i) / W)` stays in `cash_remaining` inside the pot after all claims complete (it is never silently dropped or given arbitrarily to one participant).
- **Completion predicate:** `1 <= n <= 32`, `claimed_mask == (1 << n) - 1`, and `unclaimed_weight == 0`.
- **Order behavior:** **exact order-independence** — every participant receives the exact same integer payout in every permutation and sample.

### Mode 2 — Sequential share-burn pool (`pool_*`, inspired by `#443`)

An exit-only pool holds `initial_cash` integer units backed by `initial_shares` positive integer shares across `n` fictional participants (`1 <= n <= 32`). Each exiting participant burns all of their shares `s_i` against the remaining pool.

- **Conservation rule:** `paid_total <= initial_cash`, `cash_remaining == initial_cash - paid_total`, and `shares_remaining <= initial_shares`.
- **Entitlement formula:** `pool_burn_payout(cash_remaining, s_i, shares_remaining) = floor((cash_remaining * s_i) / shares_remaining)`, computed with widened exact multiplication.
- **Rounding policy:** round down (floor division) at each exit; because both numerator and denominator shrink by the exact paid cash and burned shares, the remaining cash-per-share ratio never decreases.
- **Remainder location:** integer floor dust remains inside `cash_remaining` across exits and is swept automatically by the final exiting participant (`s_last == shares_remaining`), draining `cash_remaining` to `0`.
- **Completion predicate:** `1 <= n <= 32`, `exited_mask == (1 << n) - 1`, `shares_remaining == 0`, and `cash_remaining == 0`.
- **Order behavior:** **order-dependent up to accumulated rounding dust** — later exiters can capture dust left by earlier floor divisions, while every participant in every checked order receives at least `pool_leave_first_floor(initial_cash, s_i, initial_shares) = floor((initial_cash * s_i) / initial_shares)`.

### Negative and faulty variants (diagnostic evidence only)

All faulty steps live in the offline model as explicit diagnostic kinds/fixtures (not claimed as upstream bugs):

| Variant | Fault modeled | Observed failure |
| --- | --- | --- |
| `F1` (`kind=2`) | Ceiling rounding on fixed-epoch pot | First two of `[1,1,1]` on `funded=100` take `34` each; third hits `err=8` (insufficient cash, `32 < 34`). Denominator cap `total_weight > 3000000000` hits `err=7`. |
| `F2` (`kind=3`) | Dividing shrinking `cash_remaining` by fixed `total_weight` | Equal weights `[1,1,1]` on `funded=100` receive unequal payouts `[33, 22, 15]`, stranding `30` units in `cash_remaining`. |
| `F3` (`kind=4`) | Missing claim mark (`claimed_mask` and `unclaimed_weight` unchanged) | Participant `0` drains `33` three times (`99` total); honest participant `1` hits `err=8` (`cash_remaining=1 < 33`). |
| `F4` (`kind=5`) | Narrow `u64` multiply (`funded * weight` without widening) | Fails with `err=9` when `funded * weight > 2^64 - 1` (e.g., `funded=10^13`, `weight=3333333`), whereas `kind=1` widened muldiv succeeds exactly. |

Guard rejections in both modes (`err=1` unknown kind, `err=2` unsettled, `err=3` invalid `pid`/`n`, `err=4` zero weight/shares, `err=5` double claim/exit, `err=6` weight/shares exceeding remaining, `err=7` arithmetic guard/cap, `err=8` insufficient cash, `err=9` narrow multiply overflow) all leave state completely unchanged.

## Order comparison summary

- **Exhaustive permutations (`exhaustive_finite_checks`):**
  - `n=3`, `weights=[1, 1, 1]`, `funded=100` — 6 orders
  - `n=4`, `weights=[1, 2, 3, 5]`, `funded=1000` — 24 orders
  - `n=5`, `weights=[1, 2, 4, 7, 11]`, `funded=10007` — 120 orders
  - Total: **150 exhaustive orders × 2 modes = 300 mode-order runs** (all raw per-order arrays stored in the receipt).
- **Sampled longer sequences (`sampled_tests`):**
  - PRNG: pure-integer `SplitMix64` (no dependency on Python's `random`), seed `20261224`, Fisher-Yates shuffle (`next_u64() % (i + 1)`), single stream across suites in listed order.
  - `n=8`, `32` samples, `funded=1000003`, `weights=[1, 2, 3, 5, 11, 23, 47, 101]`
  - `n=12`, `32` samples, `funded=1000000007`, `weights=[1, 1, 2, 3, 5, 8, 13, 21, 34, 55, 89, 144]`
  - `n=16`, `32` samples, `funded=10000000000000`, `weights=[1, 2, 3, 5, 7, 11, 17, 29, 43, 71, 113, 199, 347, 613, 1097, 2000000]` (exercises widened `u64` multiply on whale claims)
  - Total: **96 sampled orders × 2 modes = 192 mode-order runs** (all raw per-order arrays stored in the receipt).

## Excluded behaviors

- Lent or illiquid insurance funds that are not immediately withdrawable cash.
- Shares worth less than one integer unit (sub-unit / fractional token amounts).
- Withdrawal cooldowns, unbonding queues, epochs in flight, or partial/staged redemptions.
- Multi-market positions, cross-margin netting, or DEX-wide settlement (`#442`).
- Oracle price feeds, funding-rate accrual, dispute or resolution paths.
- Auction bidding, bid refunds, slashing, or fee routing mechanics beyond static weights (`#437`).
- CPI calls, signer verification, token program transfers, account ownership, or reentrancy.
- Live Solana runtime execution, compute-unit limits, rent, or deployed liquidity.

## Pinned toolchain and artifacts

| Component | Version / commit |
| --- | --- |
| `Solizardking/percolator-crust` (`crust` branch base) | `661d3f23311dca4cea9a55fc648db2b30b1997d4` (HEAD before R3-02: `f77efb26c50f09b6c74dbe256d1351c25029c7a7`) |
| `Solizardking/Crust` (clean compiler checkout) | `c8009ac2f029bca4f25b2b2aa874b8e5f329ecc9` |
| Python (recording host / minimum supported) | Python 3.14 (minimum `3.10`; receipt omits host Python version for cross-host byte determinism) |
| `z3-solver` | `5.5.0` |
| `aeyakovenko/percolator-lean` (read-only context) | `a09b1fb0ed76532309c7555b886f79dbfe9cc3af` |

### SHA-256 (canonical LF)

| File | SHA-256 |
| --- | --- |
| `accounting_model.crust` | `aee7fcf56ae1e216d79dda152447402e20b26cd6697c05f964afd8b169fa5c86` |
| `reward_pot_ledger.crust` | `0adaccb2b052eeb2a09adedbda5e60d0e6cbf538035bca9b911cbd23f6dfd322` |
| `share_pool_ledger.crust` | `2bb5a6098fddf64ecea8e3a7042d8d5b62adfbf336f29979fc99a9725c20ad4d` |
| `fixtures.json` | `ae86d582690fabce307378343b81f55fcee32134a74f84070eee261828b6721e` |
| `run_r3_02.py` | `e6901475b8caa56ccde70042d59aa43400204db4ad5f511d080c51037b02bdc6` |
| `receipts/r3-02-receipt.json` | `0887fe223d7140cacc9ee2aa74525d38428d91033aca3d6509f6145e474b05c7` |

*(Compiled outputs from `Crust@c8009ac2`: `accounting_model` generated Python SHA-256 `217f867a13124215b407fcc1f0702e3ea87bcaab4ae6f5c2068b12c790f72fc4`; `reward_pot_ledger.so` `2816` B, SHA-256 `5b48655974bb8d4e683f745c1f7f69cff3167a2000a9fa5da33a43ac60b2145d`, `13/13` rules proved; `share_pool_ledger.so` `2744` B, SHA-256 `2916843cdeb0ebc0630bc013f1702897d716501c5e0287e557ea4cb1b9706e14`, `10/10` rules proved; `compiler_sha256` `fe1402f6213718b159a84e43993a0288183d14e4a5f1fe1d6eb8734e9c5ddfe0`.)*

## Files

| File | Purpose |
| --- | --- |
| `accounting_model.crust` | Two-mode reference accounting functions (`pot_*` and `pool_*`) over `u64` |
| `reward_pot_ledger.crust` | Standalone single-account Crust `program` with Z3-proved `always` rules for the reward pot |
| `share_pool_ledger.crust` | Standalone single-account Crust `program` with Z3-proved `always` rules for the share pool |
| `fixtures.json` | Hand-written positive, guard-rejection, large-`u64`, faulty (`F1`–`F4`), permutation, and `SplitMix64` sample configs |
| `run_r3_02.py` | Deterministic offline runner; cross-checks Crust interpreter, generated Python, and independent Python oracle |
| `receipts/r3-02-receipt.json` | Canonical LF JSON receipt from the recorded clean run |
| `COMPARISON.md` | Scope comparison vs upstream `#443`, `#437`, and `#442` |

## Reproducible rerun from a clean checkout

```sh
git clone https://github.com/Solizardking/percolator-crust.git && cd percolator-crust && git checkout crust && \
git clone https://github.com/Solizardking/Crust.git /tmp/crust-c8009ac2 && git -C /tmp/crust-c8009ac2 checkout c8009ac2f029bca4f25b2b2aa874b8e5f329ecc9 && \
python3 -m pip install z3-solver==5.5.0 && \
python3 research/round-3/r3-02/run_r3_02.py --crust-home /tmp/crust-c8009ac2 > /tmp/r3-02-receipt.json && \
diff -u research/round-3/r3-02/receipts/r3-02-receipt.json /tmp/r3-02-receipt.json
```

Use `--skip-programs` to run only the function-layer replay, permutations, and samples without invoking Z3. Before merge, reviewers can replace `git checkout crust` with the PR branch checkout (`git fetch <fork> research/r3-02-withdrawal-reward-accounting && git checkout FETCH_HEAD`). The runner refuses an unpinned or dirty Crust checkout unless `--allow-unpinned-local-tree` is passed (which flips `crust_checkout_pin_verified` to `false` in the receipt). Exit code `0` means every check passed.

## Honest limitations

- Strictly offline synthetic reference model with fictional participants and abstract integer units.
- No claim about actual deployed liquidity, payout liveness, production security, or full Percolator correctness.
- No upstream `percolator-lean` theorem is attempted or claimed, and `#443` is explicitly left untouched because it is being worked on upstream.
- Multi-participant conservation, order-independence (Mode 1), and `leave_first_floor` monotonicity (Mode 2) are established here by finite trace replay, exhaustive permutations for `n <= 5`, and 96 `SplitMix64` samples for `n = 8, 12, 16` — **not** by a machine-checked inductive theorem over arbitrary `n` or unbounded state.
- Standalone Z3 bytecode proofs verify only the single-account `always` rules written inside `reward_pot_ledger.crust` and `share_pool_ledger.crust` under the Crust prover's documented assumptions (sBPF model, Z3, input layout, rollback on error).
- Participant bitmasks cap `n <= 32` inside `u64`.
- Faulty variants `F1`–`F4` are synthetic negative controls, not reproductions of any upstream bug.
- Independent maintainer review and clean-checkout rerun remain separate from draft authoring.

## AI contribution disclosure

Prepared with AI coding assistance on 2026-12-24. AI tools drafted the model files, fixtures, deterministic runner, and documentation and executed the local verification commands. Human review and an independent reviewer rerun from a clean checkout are required before promoting any claim or closing the slot.
