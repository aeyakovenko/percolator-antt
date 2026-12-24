# R3-02 — Comparison with upstream `percolator-lean` issues

**Status: independent offline reference model for activated Round 3 slot `R3-02`.**

All upstream issues below are read-only context pinned at `aeyakovenko/percolator-lean` `main` `a09b1fb0ed76532309c7555b886f79dbfe9cc3af` (read 2026-12-24). Summaries are in our own words; the upstream issues and repository are authoritative. No upstream PR, issue, or comment is made here, and no upstream endorsement is implied.

- [`percolator-lean#443`](https://github.com/aeyakovenko/percolator-lean/issues/443) — "Insurance: everybody can leave a pool one after the other, and the last one is still paid" (open; author noted a close proof is being fitted upstream and asked others not to start a prover on it — **not attempted here**).
- [`percolator-lean#437`](https://github.com/aeyakovenko/percolator-lean/issues/437) — "Reward: once an epoch is over, everybody who bid is paid" (open).
- Related: [`percolator-lean#442`](https://github.com/aeyakovenko/percolator-lean/issues/442) — "Core: when every market of a DEX is over, everybody leaves with their money, also who has positions in several markets" (open).

## Side-by-side comparison

| Dimension | Upstream `#443` (insurance pool exit) | Upstream `#437` (epoch reward payout) | Related `#442` (multi-market DEX exit) | This independent offline `R3-02` model |
| --- | --- | --- | --- | --- |
| Primary goal | Machine-checked Lean theorem that every LP can leave sequentially and the last is still paid | Machine-checked Lean theorem that once an epoch ends, every bidder is paid | Machine-checked Lean theorem for users exiting across multiple ended markets | Synthetic Crust reference model comparing two accounting rules offline |
| Formal status | Being worked on upstream; **not attempted here** | Open upstream; **not attempted here** | Open upstream; **not attempted here** | Zero upstream theorems attempted; Z3 proofs only on standalone single-account ledger programs (`reward_pot_ledger.crust`, `share_pool_ledger.crust`) |
| Multi-participant guarantee | Intended general Lean theorem over arbitrary pool sizes/states | Intended general Lean theorem over arbitrary epochs/bidders | Intended general Lean theorem across multiple markets | Finite trace replay + exhaustive permutations (`n=3, 4, 5`; 150 orders × 2 modes) + `SplitMix64` samples (`n=8, 12, 16`; 96 orders × 2 modes); **not an inductive theorem** |
| Entitlement & rounding | Real Percolator insurance share accounting | Real Percolator reward epoch / bid accounting | Multi-market equity/position accounting | Mode 1: `floor(funded * w_i / W)` (fixed numerator/denominator, dust stays in pot). Mode 2: `floor(cash_remaining * s_i / shares_remaining)` (shrinking pool, final exiter sweeps dust). Both use widened exact multiplication |
| Order dependence | Sequential exit order must remain solvent through last LP | Epoch claim payout independent of claim order (modeled target) | Order across markets and participants | Verified exact order-independence in Mode 1; observed dust-bounded order dependence with `payout >= leave_first_floor` in Mode 2 across all 246 checked orders |
| Arithmetic safety | Lean `Nat`/bounded integer reasoning | Lean `Nat`/bounded integer reasoning | Lean `Nat`/bounded integer reasoning | Explicitly contrasts widened exact muldiv (`kind=1`) against narrow `u64` multiply (`kind=5`, `F4` failing with `err=9`) on `funded * weight > 2^64 - 1` |
| Diagnostic negative cases | Not part of reference brief | Not part of reference brief | Not part of reference brief | Includes `F1` (ceiling rounding insolvency), `F2` (shrinking pot / fixed denominator stranded cash), `F3` (missing claim mark double-drain), `F4` (narrow `u64` overflow), and guard rejections |
| Excluded complexity | Full Percolator program state, lent insurance, sub-unit shares, cooldowns | Auction bidding, bid refunds, slashing, oracle/epoch resolution | Cross-market positions, multi-program CPI | Explicitly excluded (listed in `README.md` and receipt `excluded_behaviors`) |
| Participant cap | Unbounded | Unbounded | Unbounded | `1 <= n <= 32` (`u64` bitmask) |
| Runtime / chain scope | Percolator Lean model | Percolator Lean model | Percolator Lean model | Strictly offline; no live accounts, tokens, CPI, signers, or Solana runtime |

## Evidence boundaries

What this `R3-02` package **does** establish:
- Both Mode 1 (`fixed_epoch_pot`) and Mode 2 (`sequential_share_burn`) match across three independent executions: Crust AST interpreter, Crust-generated Python backend, and a plain-Python oracle transcribed from the written specification.
- Every positive trace, guard rejection, large-`u64` widened muldiv trace, and faulty diagnostic variant (`F1`–`F4`) behaves exactly as documented.
- Across all 150 exhaustive permutations (`n=3, 4, 5`) and 96 `SplitMix64` sampled orders (`n=8, 12, 16`), Mode 1 is strictly order-independent and preserves dust in `cash_remaining`, while Mode 2 drains cleanly to `0` and pays every participant at least `pool_leave_first_floor`.
- When run without `--skip-programs`, `crust program` compiles each standalone single-account ledger program to sBPF and proves its written `always` rules with Z3.

What this `R3-02` package **does not** establish:
- Any theorem about `aeyakovenko/percolator-lean` (`#443`, `#437`, `#442`) or any deployed program.
- Any machine-checked inductive theorem over arbitrary `n`, arbitrary weights, or unbounded state traces.
- Any statement about lent/illiquid insurance, sub-unit share values, cooldown queues, multi-market netting, oracle pricing, auction resolution, CPI, signers, compute limits, or payout liveness on Solana.
- Any audit, security certification, production readiness, or upstream endorsement.

## Gaps left unclosed

1. **Upstream Lean proofs (`#443`, `#437`, `#442`):** intentionally untouched; `#443` is actively being fitted upstream.
2. **Inductive proof of multi-participant Mode 1 and Mode 2 properties:** proving for all `n >= 1` and all positive integer weights/balances that Mode 2 preserves `cash_remaining / shares_remaining >= initial_cash / initial_shares` (hence `payout >= leave_first_floor` and last-exiter drain to `0`) is outside Crust's single-account `always` layer and not claimed here.
3. **Sub-unit shares, illiquid/lent assets, and cooldown queues:** excluded from this static cash-only model.
4. **Multi-market and cross-program interactions:** excluded (`#442` and `R3-01` cover separate concerns).
5. **Independent external review:** required before promoting any claim beyond this offline reference package.
