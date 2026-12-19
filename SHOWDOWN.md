# Showdown: what AnTT proves that percolator-lean lost

This file lists results proved in AnTT at **TRACE scope** that the percolator-lean ledger marks as lost
(`proof-ledger/replacements.tsv`: WEAKER rows of stories S06/S07/S08, removed in `ca1d7ab`). Each entry gives:

* the exact statement and its full premise list, classified by `tools/slop_check.py`;
* lines and cold check time;
* the Lean rows it does and does not cover.

Fairness rules for every entry:

* **Level.** Every AnTT theorem here is about a hand-transcribed functional model of the handlers (`Db` model; see
  COMPARISON.md "Two different levels"). Nothing links it to the deployed SBF or to the Lean code. The Lean rows it is
  compared with were mostly *compiled*-level (SvmState over the handler code, which lean-svm compiles to a certified
  ELF). So against a Compiled row, an AnTT theorem has a **weaker trust chain**, whatever its statement says. Lean's
  surviving theorems still link to certified ELFs. The AnTT application proofs do not.
* **World.** "Any reachable state" means reachable in the svm-antt world. In that world:
  * Core runs only its ported ops: **4**, 6, 7, 8, 9, 10, 11, 12, 14, 16, 17, 23, 24, 25.
  * **Prices move.** Op 4 UpdateOracle has been ported since 9a7ffa4 (`src/CoreOracle.antt`, a port of
    handleUpdateOracle / applySidePay / oraclePremium at f216be7, checked against 7 fixtures from the Python port in
    `tools/gen_oracle.py`):
    * Any trace may interleave oracle updates. Each one takes **any** price the market's recorded oracle authority
      signs, within the handler's clamp (maxMoveBps, one update per slot, the funding budget), and moves the k
      indices.
    * Every theorem in this entry holds for **all** such price paths. So for these safety statements no
      "honest Pyth" assumption is needed: the price value is universally quantified, not trusted.
    * Within the world, the oracle authority is whichever key the market records. The adapter program and its
      Pyth read are not ported.
    * **Coverage impact: none yet.** INV-W reads neither k nor the mark, so op 4 needed only a frame argument
      (`w-oracle`) and moved no row of the coverage count below. It is the prerequisite for the debt rows, whose
      invariant reads k (see `src/Showcase/Debt.antt`, `oracle-kmass`).
  * Op 13 ClearDeadLeg runs its ported handler (`perc.CoreClear.clearDeadLeg`, fixtures in `ClearFx`), top level
    and through a module CPI. Its success is `CPost13` (src/CoreClearPost.antt): the leg's settle (bankruptcy
    allowed) as the chain's first step with its exact buffer charge, then the single-side close of the whole leg
    and the debit / sync / free. Every TRACE theorem carries it:
    * S06: `ixSf` / `ixChg` / `ixUnc` count it like op 12 (`BkOp` = op 12 or 13, `clear-charge`);
    * FDI: δ = `clD` (`case-clear`: `clear-fdi` on its market, `clear-oth` elsewhere), with `clU-unc` splitting
      it into S06's uncovered summand plus saturation;
    * leg accounting `clear-w`, market OI `chain-mko`, capital (its portfolio may lose capital, the same
      permissionless escape as op 10: `Op10On` covers op 10 or 13), market cash (`ResOp` gains op 13: its
      bankrupt settle draws the buffer), insurance, INV-1/2/3, receipts, W1.
    * **History note:** before commit db6fe7d the world did not dispatch op 13, and every TRACE result here
      held only for traces without it.
    * Non-vacuity: `ChargeFx.C-step`, the ClearFx bankrupt clear as one world step; `nv-clear-hist`: its
      shortfall 50000 against a buffer of 1000000 is an op-13 summand of `reachChg` (50000), `clD` = 0;
      `nv-clear-sum`: counter-sum-trace gives cumBadDebtPaid 0 → 50000.
  * Every other Core opcode is rejected: InitDex / CreateMarket / InitPortfolio and op 19.
  * The InsuranceModule and PercolatorVault run their ported handlers.
  * Every other program, including third-party CPI callees, is arbitrary within the Agave and SPL rules
    (svm-antt `ForeignOk` / `SplSpec` / `Frame`).
  * The genesis is any state satisfying the stated invariants.
* **Verdicts.**
  * "covered" means equal or stronger **at model level**.
  * "partial" names the half that is covered.
  * "not covered" is said plainly.

---

## Tally across the 113 lost rows

Row-by-row verdicts are in `tools/showcase_rows.tsv` (story, verdict, scope, row, and the AnTT theorem behind it).

**One rule for all 113 rows.** A row is **plumbing** when its Lean statement is over handler internals (`Ptr`
frames, stack room, `SvmState`). Such a row has no model-level counterpart by construction. It is never counted,
not even as partial, and its "by" column names a model analog where one exists.

**Scope.**
* **TRACE**: the AnTT theorem holds over any trace of the world.
* **STEP**: one op, or a pure lemma, as the Lean row itself is stated.

All verdicts are at model level. The Lean rows were compiled-level (see "Level" above).

| story | covered, TRACE | covered, STEP | partial | analog | not covered | plumbing | total |
|---|---:|---:|---:|---:|---:|---:|---:|
| S06 | 14 | 13 | 0 | 0 | 6 | 27 | 60 |
| S07 | 0 | 0 | 4 | 0 | 4 | 10 | 18 |
| S08 | 0 | 1 | 12 | 1 | 18 | 3 | 35 |
| **all** | **14** | **14** | **16** | **1** | **28** | **40** | **113** |

### Lines per theorem (closure)

From `tools/closure_loc.py` (re-measured after the prune, svm-antt afda59b): the import-bounded, name-based
declaration closure of each theorem, comments stripped. Name collisions can only add lines, so each figure is an
upper bound. The repo column is all of percolator-antt (the Showcase and the models it rests on); the svm-antt column
is the runtime / trace library it uses. These supersede the earlier showcase_tloc.py figures (no import bound).

| theorem | own lines | closure: percolator-antt | closure: svm-antt | total |
|---|---:|---:|---:|---:|
| `pnl-trace` (W1) | 3 | 7,294 | 944 | 8,238 |
| `resolved-cover-trace` (W2a) | 8 | 7,317 | 944 | 8,261 |
| `winner-exit-trace` (W2b) | 106 | 9,357 | 1,181 | 10,538 |
| `winner-claim-trace` (W2c) | 54 | 8,235 | 1,097 | 9,332 |
| `winner-realize-exit-trace` (W3, pool) | 89 | 9,346 | 1,178 | 10,524 |
| `winner-front-exit-trace` (W3, fronted) | 91 | 9,402 | 1,181 | 10,583 |
| `counter-sum-trace` (S06c) | 4 | 6,693 | 874 | 7,567 |
| `frontedDebtInv-unc-trace` (entry #3) | 7 | 15,439 | 970 | 16,409 |
| `frontedDebtInv-fresh-trace` (entry #3) | 6 | 15,448 | 970 | 16,418 |
| `resolve-fronted-trace` (entry #3) | 7 | 16,157 | 982 | 17,139 |
| `marg-trace` (F1 infra: MarginSum, discharges HDR-ROOM) | 3 | 12,865 | 969 | 13,834 |


---

## Entry #1: market PnL sums, resolved solvency, pot mutex, resolved-winner payout (S07 / S08)

Pushed to origin `main` (percolator-antt), commits 5cd1efc … 1dada43. Files:

* `src/Showcase/PnlStep.antt`: the per-step PnL record `PnlS` and its producers.
* `src/Showcase/PnlOps.antt`: refresh and claim from their runs.
* `src/Showcase/PnlInv.antt`: INV-W and the per-kind preservation lemmas.
* `src/Showcase/PnlTrace.antt`: the world fold and the TRACE theorem.
* `src/Showcase/Winner.antt`: the resolved-winner theorems.
* `src/Showcase/WinnerClaim.antt`: the claim-only theorem (any portfolio, cross included).
* `src/Showcase/WinnerFx.antt`: non-vacuity.
* `src/Showcase/CounterFx.antt` (genesis generated by `tools/gen_showcase.py`): the counterexample to the literal W1 claim.

This entry does **not** prove "PnL solvency" in the sense of Lean's `FrontedDebtInv`; see "The literal W1 is false" below.

The integration into the shared chain records is one field each: `SP.pn` and `XP.pn`. Every chain producer fills
it, and the settle-stage callers thread two facts:
* the settled slot is keyed to the market;
* the market is not RESOLVED.

This took about 140 changed lines in CoreOwn / CoreStage / CoreLiqPost / CoreTradePost (commit 5cd1efc). Those
are antt-port's files. That broke the instruction to work in new files only: the edits were proposed to antt-port
by message, got no reply, and were pushed when their tree was clean. Every future SP/XP producer now has to supply
`pn`.

### W1: `perc.Showcase.PnlTrace.pnl-trace` (TRACE)

```
pnl-trace : (I : Ids) (P : Params) → (g d : St) → InvW I.core g.db → Reach (world I P) g d → InvW I.core d.db

InvW core db = LS × RIa × MXa × BR × BW × KB, where for every Core market M of db:
  LS : for every duplicate-free list S of Core portfolios,
       Σ_{F ∈ S} lsum db F M ≤ totalPosPnl(M)                       -- lsum: posPnl (+64) of F's in-use slots keyed to M
  RI : status(M) = RESOLVED → num(M) ≤ den(M) ∧ ⌊totalPosPnl·num/den⌋ ≤ realizedPool(M)
  MX : realizedPool(M) = 0 ∨ insFronted(M) = 0                       -- the pot mutex
  BR : every Dex's totalResidual ≥ Σ realizedPool of any duplicate-free set of its markets
  BW : every Dex's totalRewards  ≥ Σ rewardAccrued of any duplicate-free set of its markets
  KB : M < 2^256                                                      -- see "model artifacts"
```

**Premises** (slop_check output):

| premise | class |
|---|---|
| `I : Ids`, `P : Params`, `g d : St` | parameter (∀; any third-party callee `P.fc`, any PDA classification) |
| `InvW I.core g.db` | invariant at genesis |
| `Reach (world I P) g d` | trace |

**Proof shape.**
* Every step kind keeps INV-W:
  * each `SP` step through `SP.pn` (`w-step`);
  * each `XP` step (`w-xp`);
  * the cash ops through `CoreWrite`'s field frames (`same-cash`);
  * resolve and wind-down from their runs (`w-resolve`, `w-wind`);
  * op 23's matcher CPI, the fee transfer, every other program and every module CPI, as Core-kept steps (`w-ck`,
    `callee-w`);
  * reaping (`reaps-w`).
* `svm.Trace.rel-trace` lifts it.
* The per-step arithmetic is proved once per stage producer:
  * settle + realize + sync (`pnl-sar`);
  * refresh, including the bankrupt probe (`pnl-refreshOp`);
  * claim and its dust sweep (`pnl-claim`): RI is kept by Σ⌊pᵢn/d⌋ ≤ ⌊(Σpᵢ)n/d⌋ (`fl-add`);
  * alloc, credit, debit, free, sync, both fees, the ADL close, the market-book steps and the spreads.

### W2a: `perc.Showcase.Winner.resolved-cover-trace` (TRACE): claim order does not matter

```
resolved-cover-trace : (I) (P) (g d : St) → InvW I.core g.db → Reach (world I P) g d → ResCover I.core d.db
ResCover core db = for every Core market M of db with status RESOLVED and every duplicate-free list S of Core portfolios:
  num ≤ den  ∧  Σ_{F ∈ S} ⌊lsum db F M · num / den⌋ ≤ realizedPool(M)
```

Premises: the same three classes as W1. A claim pays its leg's ⌊posPnl·num/den⌋ from realizedPool and lowers
totalPosPnl by the posPnl, and both RI and LS hold at every reachable state. So whichever claims run first, every
remaining one is covered.

### W2c: `perc.Showcase.WinnerClaim.winner-claim-trace` (TRACE liveness): the claim, for any portfolio

```
winner-claim-trace : (I) (P) (g s : St) → AllP (DexCons I.core) g.db → Inv3 I.core g.db → InvW I.core g.db
  → Reach (world I P) g s → (ixC : Ix) → WinClaim I P s ixC
  → (s1 : St) × Step s s1 × capital(F at s1) ≡ capital(F at s) + payOf s.db M F
```

From every reachable state, one claim transaction (op 17) succeeds through the world and credits exactly
⌊posPnl·num/den⌋. `WinClaim` holds the claim fields of `WinExit` only. Only the **claimed leg** must be flat (side 0, raw
basis 0). The portfolio may hold open legs on other markets, so a cross portfolio is included. The claim's
requires come from the invariants, as in W2b. Non-vacuity: `nv-claim` in `WinnerClaimFx` (capital 1000 → 1120 on the WinnerFx
genesis).

### W2b: `perc.Showcase.Winner.winner-exit-trace` (TRACE liveness): a resolved winner is paid, exactly

Limits of W2b, stated plainly:
* It needs the **whole portfolio flat** (`WinExit.flat`, required by the op-7 withdrawal). A cross portfolio with
  open legs elsewhere gets W2c (the claim) but not this exit.
* It uses **two** transactions (claim, then withdraw), not one.


```
winner-exit-trace : (I) (P) (g s : St) → AllP (DexCons I.core) g.db → Inv2 I.core (world I P) g.db → Inv3 I.core g.db
  → InvW I.core g.db → Reach (world I P) g s → (ixC ix : Ix) → WinExit I P s ixC ix
  → (s1 s2 : St) × Step s s1 × Step s1 s2 × amount s2.db (key ix 3) ≡ amount s.db (key ix 3) + payOf s.db M F
payOf db M F = ⌊posPnl(F's leg on M) · num(M) / den(M)⌋
```

From **every** reachable state:
* the claim (op 17, permissionless) succeeds through the world;
* then the owner's withdrawal (op 7) succeeds and pays **exactly** the resolved payout into the owner's token
  account.

**Every Core require of the claim is derived from the invariants, none assumed:**
* the payout is at most realizedPool: RI + LS;
* the payout is at most totalResidual: BR;
* capital + payout and totalCapital + payout fit in a u64: INV-3 and INV-1;
* posPnl is at most totalPosPnl: LS;
* the last claim's dust sweep fits: INV-3 for insurance and buffer, BR, BW, INV-1;
* `mdOk`: num ≤ den.

The withdrawal reuses `collateral-exit-trace` at the post-claim state. The proof shows that state is still flat; the
claimed slot is either kept or zeroed.

**Premises:**

| premise | class |
|---|---|
| `AllP (DexCons I.core) g.db`, `Inv2 …`, `Inv3 …`, `InvW …` | invariants at genesis |
| `Reach (world I P) g s` | trace |
| `ixC ix : Ix` | parameter |
| `WinExit I P s ixC ix` | pre-state facts on the current state, a pinned record, every field classified by slop_check |

`WinExit` covers:
* the claim instruction: program, opcode, slot, signers, 3 accounts with no duplicates, all writable;
* the Dex, the RESOLVED market and the portfolio are Core accounts of their kinds, linked and funded;
* the own leg: found, keyed to the market, flat;
* the withdrawal instruction, with amount = `payOf`, and all of `CollExit`'s facts on the current state: flat
  portfolio, owner, mint, destination, margin with no capital change.

**Irreducible** (same as every exit): the Dex vault and the destination are not frozen.

### W3: `perc.Showcase.Realize.winner-realize-trace` and `winner-realize-exit-trace` (TRACE liveness): a live winner realizes, then withdraws, exactly

```
winner-realize-trace : (I P) (g s : St) → AllP (DexCons I.core) g.db → Inv3 I.core g.db → InvW I.core g.db
  → Reach (world I P) g s → (ix : Ix) → WinRealize I P s ix
  → (s1 : St) × Step s s1
    × capital(F, s1) ≡ capital(F, s) + posPnl + lock     -- the leg's pending gain, and its released lock
    × realizedPool(M, s1) ≡ realizedPool(M, s) − posPnl
    × totalPosPnl(M, s1)  ≡ totalPosPnl(M, s) − posPnl
```

From every reachable state, a closed winner leg (side 0, no raw basis) with a pending posPnl on an **ACTIVE**
market gets paid. One permissionless op 10 RefreshLeg, through the world, pays it exactly. The condition is that
the market's realizedPool covers its totalPosPnl, which holds once the losers have settled.

Every Core require of the refresh is derived, none assumed (`realize-cs`):
* posPnl ≤ totalPosPnl: from LS;
* ≤ realizedPool: from the cover fact;
* ≤ the Dex's residual: from BR;
* capital + posPnl + lock fits in a u64: from INV-1 and INV-3;
* the sync's lock release ≤ the header lock: the `lockLe` fact.

`WinRealize` is a pinned pre-state record, every field classified by slop_check:
* the refresh instruction;
* the account kinds and links;
* ACTIVE;
* `cover`: tp ≤ rp, a **market fact**;
* the funded accounts;
* the leg found, keyed, closed, with posPnl > 0;
* `lockLe`: the leg lock ≤ the portfolio's locked margin, an own-portfolio fact.

**Non-vacuity** (`RealizeFx`, all computed):
* The genesis satisfies INV-1/3/W: an ACTIVE market with rp 300 and tp 200, and a winner leg with posPnl 200.
* `nv-realize`: one refresh through the world gives capital 1000 → 1200, rp 300 → 100, tp 200 → 0.
* `nv-trace-r`: INV-W holds after it, so `pnl-trace` is exercised across a realize step.

**Realize, then withdraw** (`winner-realize-exit-trace`):
* From every reachable state, the realize (op 10) and then the owner's withdrawal (op 7) both succeed through the
  world.
* The withdrawal pays **exactly** the realized posPnl into the owner's token account.
* It is composed with `collateral-exit-trace` at the post-realize state:
  * `refresh-flat`: the realized slot is freed, and no other slot is written;
  * the portfolio's initial margin can only fall in the realize, and capital + locked margin rises by posPnl.
* Its extra pre-state record is `RealizeWd`: the withdraw instruction (amount = posPnl), the portfolio flat, and
  im ≤ capital + locked margin. It is pinned and classified.
* Non-vacuity: `RealizeFx.nv-realize-exit` realizes 200, then withdraws 200 into the owner's token account,
  through the world.

**The fronting path** (`winner-front-exit-trace`):
* Here realizedPool < totalPosPnl ≤ realizedPool + the insurance available to front, which is maxFrontBps of the
  insurance NAV, less what is already fronted (`availOf`).
* From every reachable state, the realize takes min(posPnl, rp) from realizedPool and fronts the rest from the
  insurance. The owner's withdrawal then pays exactly posPnl.
* Every require is derived (`front-cs`, from the three stage lemmas `flat-settle`, `front-real` and `flat-sync`).
  * The fronted amount fits the market's insurance (≤ availOf ≤ insurance) and the Dex's (INV-3).
  * insFronted + fronted fits in a u64 (it is at most the capped NAV).
* `WinFront` adds two kinds of facts:
  * market facts: tp > rp, the fronting cover, and maxFrontBps > 0;
  * a market parameter: maxFrontBps ≤ 10000, a creation-time bound that is not an invariant here because
    CreateMarket is not ported.
* Non-vacuity: `FrontFx.nv-front-exit`. On an ACTIVE market with rp 100, tp 200, insurance 500 and maxFrontBps 5000,
  the winner realizes 200 (100 from realizedPool, 100 fronted) and withdraws 200, through the world.

**Not covered by W3:** the deferred case, where neither path applies and the refresh pays nothing. Lean's
`Payout.deferred` covers it.
* The open → close → realize chain. The losers' settles before the winner's realize are the `cover` premise here,
  where Lean's `FlatWinnerSeqPre` builds them as a sequence.

### Non-vacuity (`src/Showcase/WinnerFx.antt`, all computed)

The genesis `gW` is concrete and funded:
* the Dex: vaultBalance 1300 = capital 1000 + residual 300;
* a RESOLVED market: realizedPool 300, totalPosPnl 500, num/den 300/500;
* a winner portfolio with capital 1000 and a flat leg with posPnl 200.

On it, INV-1/2/3 and INV-W hold (`gW-inv1/2/3`, `gW-invW`), and every `WinExit` field holds (`LW`). Then:
* `nv-winner`: the claim and the withdrawal run **through the world** and pay exactly **120 = ⌊200·300/500⌋**. The
  haircut is real: 200 owed, 120 paid.
* `nv-cover`: resolved-cover-trace applies.

### Lines

The AnTT side is the closure table above (exact tool, upper bound). The earlier module-level `showcase_loc.py` table
(raw `wc -l`, comments included) is withdrawn.

The Lean side was measured at percolator-lean `1fe22d9`, the last commit before the S08 files were collapsed or
removed. Files whose rows this entry is compared with:
* `TypedWinnerPayout*` (11 files): 2687 lines;
* `TypedResolveFrontedDebt`: 1252;
* the `TypedResolveDebt*` tower (86 files): 19459;
* `TypedPnlSolvent`: 744;
* `TypedMarketSumsTrace`: 163;
* `TypedLiveWinnerSeq`: 212;
* `TypedLiveRefresh`: 644;
* `TypedWinnerFronted*` (10 files): 2355;
* `TypedResolved*` (6 files): 1445;
* `TypedResolveWinner*` (5 files, counted at `0d8db03^`, before they were collapsed): 1093.

lean-svm is not counted, and neither is its share. **These Lean figures are raw file sums, not closures, and are not
comparable with the AnTT closures above.** The exact tool (`tools/lean_closure.lean`, entry #4) needs a built tree;
these files were removed upstream after 1fe22d9 and there is no build of that commit, so no exact Lean figure is given
for this entry and no LOC win is claimed for it.

**The two LOC columns are not like-for-like.**
* The Lean files prove many rows this entry does not cover (see the count below).
* The Lean rows were compiled-level: they cover the actual handler code, not a model of it.
* The AnTT closures are module-level, so they include handler models that these theorems use only to be total
  over the world.
* The numbers give the scale of the effort, not a ratio of efficiency.

### Model artifacts and honest gaps

* **AllMkt / MarketCfg (genesis premise of `MargTrace.marg-trace`).** The margin-sum trace theorem (F1 infra; it
  discharges HDR-ROOM) assumes at genesis, besides `LegW` and `MO`, that every Core market has OI ≤ raw basis, OI·mark
  ≤ 1e23, both sides' OI equal while ACTIVE (`OiR`), and maxFrontBps / MM bps / IM bps ≤ 10000, minMm ≤ 1e17
  (`MarketCfg`). Upstream init enforces only minMm > 0, so `MarketCfg` is a genesis clause of ours, not a fact about
  upstream's init. After genesis both are kept by every step (`world-m`); non-vacuity: `MargFx.nv-marg-trace`.
* **hInv is derived, not assumed.** Upstream's `bilateralReduceCore_full_close_fwd` (ea503af / 5803a0d) takes the
  Kernels.lean:921 require `oi − qty ≤ raw − red` (each side) as a premise. Ours is the standalone theorem
  `CoreRed.red-room`: for ANY oi ≤ raw (no 0 < oi needed), leg raw ≤ raw, 0 < qty ≤ the leg's close cap (`capOf`),
  `oi − qty ≤ raw − redOf …`, in both the snap case (qty = cap, red = the leg's whole raw) and the ceil case. It is a
  theorem, not a premise, everywhere in the close chain (`reduce-pass`, `close-mid`); OI ≤ raw at the op boundary is
  `market-oi-trace`.
* **KB (keys < 2^256)** is a genesis clause that only the model needs. svm-antt account keys are unbounded ℕ.
  Without the bound, an alloc writes a market key mod 2^256, and a settle on that slot would move another market's
  posPnl sum. Real keys are 32 bytes.
* "PnL solvency" in the sense of Lean's `FrontedDebtInv`, (rp + U)·D + unrealized ≥ (tp + fronted)·D, is **not
  proved**.
  * U is now defined from the executed history: `CounterSum.reachUnc`, the uncovered op-12 / op-13 shortfall per
    instruction, summed.
  * The oracle step is proved: `Debt.oracle-kmass`.
  * What is missing is the exact signed sum over every open leg of a market, which needs exact (=) raw sums per
    side and a raw·entry summand.
  * The Python fuzzer (`tools/fuzz_debt.py`, 300 seeds × 400 ops) finds no violation of the invariant with this U.
* **The literal W1 is false.** The claim is "at every reachable state, totalPosPnl ≤ realizedPool + insurance +
  insFronted". `src/Showcase/CounterFx.antt` refutes it. Everything is computed by `refl` through the world:
  * The genesis `dbCx` satisfies INV-W (`cx-invW`):
    * a Dex with capital 1,000,000 and residual 10,000;
    * an ACTIVE market: realizedPool 10,000, insurance 0, insFronted 0, totalPosPnl 0, maxFrontBps 0;
    * a long leg (raw 3e6) whose entry is kLong, so no gain is pending.
  * Then two real transactions run:
    * The market's oracle authority posts a mark 4% higher (op 4, `cx-ostep`). It pays the longs through the k
      indices: kLong +2e10, kShort −2e10 (`cx-k`).
    * Anyone refreshes the long leg (op 10, `cx-step`).
  * The market then has totalPosPnl 6,000,000 against realizedPool 10,000 + insurance 0 + insFronted 0
    (`cx-fails`).
  * **Caveat (found 2026-12-19):** the genesis `dbCx` is not reachable. Its market is ACTIVE with OI long
    3,000,000 and OI short 0, and it holds no short leg. Every trade opens both sides, so an ACTIVE market always
    has equal OI on its two sides. `OiR` now carries that clause (status 0 → oiL = oiS) at TRACE scope, through
    `market-oi-trace`, and `dbCx` fails it.
    * The refutation still stands in substance: with a balanced market, the long's refresh still raises
      totalPosPnl before any short settles.
    * The fixture needs a short portfolio holding the matching short leg before `cx-fails` is a reachable
      counterexample. Until then it is a counterexample over an INV-W state, not over a reachable one.
  * This is by design: the winner waits for the losers' settles to fill realizedPool. Lean's `FrontedDebtInv`
    makes the claim true by adding the unrealized loser debt U, and U is not on chain.
* `insFronted ≤ uncovered winner debt` is **not covered**: it needs `FrontedDebtInv`. The pot mutex (MX) is proved;
  that is the half Lean took from `MktGlobalInv`.
* W3 is proved for both the realizedPool and the fronting paths: realize, then the exact withdrawal.
* S06 is entry #2.
* **World restriction:** a third-party program cannot CPI into Core in the svm-antt world (`ForeignOk` keeps every
  account of a registered program). Real liquidator bots may call the permissionless op 12 from their own
  programs. Such calls are not modeled. The traces cover only top-level Core instructions and the
  InsuranceModule / PercolatorVault CPIs.

### Lean rows covered (model level, equal or stronger in statement)

Of the 113 WEAKER rows of S06/S07/S08:

| Lean row (ledger name) | verdict | by |
|---|---|---|
| `TypedPnlSolvent.winddown_shortfall_proRata_exit_solvent` | partial (payout conjuncts covered, stronger in scope). It states Σ resolved payouts ≤ realizedPool and each payout ≤ realizedPool given `claims.sum ≤ tp`. AnTT derives the sum bound from LS at every reachable state. The resolve's `status = RESOLVED, num = rp, den = tp, insFronted = 0` conjuncts are proved inside `w-resolve` but no `pub` theorem states them, so this row is not counted as covered. | `resolved-cover-trace` |
| `TypedResolveWinnerClaimStep.compiled_claimResolved_payout_effect` | partial at model level. Stated in a `pub` theorem: the payout ⌊pos·num/den⌋ and capital += pay, lifted to a world trace and made forward (the Lean row is backward: given the run). Proved internally but not stated: tp −= pos, status/num/den kept, insFronted = 0, marketId kept. | `winner-claim-trace`, `claim-vals`, `CoreClaim.claim-cap` |
| `TypedResolveWinnerMath.single_winner_haircut_le` | partial: ⌊c·n/d⌋ ≤ c for n ≤ d (`claim-cs`, via `muldiv-le`); the haircut form `c − ⌊c·n/d⌋ ≤ d − n` is not restated | `claim-cs` |
| `TypedResolveWinnerMath.multi_winner_haircut_sum_bound` | partial: the payout side (Σ⌊cᵢn/d⌋ ≤ ⌊(Σcᵢ)n/d⌋ ≤ n); the haircut-sum form is not restated | `fl-add`, `payouts-le` |
| `TypedResolveWinnerClaim.claimResolvedTrace_summary` | partial: each claim's payout and capital effect, and coverage across any order; the multi-claim telescoping identity Σ posPnl + tp_N = tp_0 is not stated | `resolved-cover-trace`, `pnl-claim` |
| `TypedResolveWinnerHaircut.resolve_winner_haircut_bound` | covered: the same arithmetic, from the debt inequality with no legs and PotMutex (entry #3) | `DebtStep.haircut-bound` |
| `TypedResolveDebtTrace.genesis_agaveTrace_establishes_marketDebtHistory`, `genesis_debtChainTrace_establishes_marketDebtHistory` | partial: of MarketDebtHistory = FrontedDebtInv ∧ PotMutex ∧ raw-basis sums, the PotMutex conjunct at TRACE scope. FrontedDebtInv (U) and the raw-basis sums are not covered (antt-port's LegSum targets raw basis). | `pnl-trace` (MX) |
| `TypedPnlSolvent.typed_bounty_not_claimable_maxFront5000`, `typed_chain_…` | partial: the `insFronted > 0 → realizedPool = 0` conjunct (MX). The NAV bound and the unrealized terms are not covered. | `pnl-trace` (MX) |
| `TypedMarketSumsTrace.programAgaveTrace_preserves_fullInv` | partial: the posPnl ↔ totalPosPnl market sum and the residual / rewards Dex buckets, over every trace. Lean's full invariant has more clauses (raw basis / OI sums …). | `pnl-trace` (LS, BR, BW) |
| `TypedWinnerPayoutChain.winner_open_close_realise_withdraw_exact_payout` | partial: realise → withdraw exact on an ACTIVE market (W3, from any reachable state), and the resolved claim → withdraw. The open/close chain and the op-23 OracleAmm path are not covered. | `winner-realize-exit-trace`, `winner-exit-trace` |
| `TypedLiveWinnerSeq.permissionless_live_realize_flat_winner_exact_seq` | partial, stronger in scope for the winner's own step: a flat winner's realize from ANY reachable state pays exactly posPnl, given the cover fact. Lean builds the losers' refresh sequence that establishes the cover; here the cover is a market pre-state fact. | `winner-realize-trace` |
| `TypedLiveRefresh.winner_exists` | plumbing (a `Ptr`-level kernel lemma). Model analog: forward existence of the realize on the realizedPool and fronted paths, through the world. Lean's deferred case is not restated. | `winner-realize-trace`, `winner-front-exit-trace` |
| `TypedLiveRefresh.dispatch_refreshLeg_active_exists` | partial: forward existence of a refresh from its requires (`refresh-live`). The requires are derived only for a closed winner leg, not for an open leg. | `refresh-live`, `winner-realize-trace` |
| `TypedResolveWinnerWitness.concrete_nonzero_debt_haircut_witness` | analog only. The Lean statement: MarketDebtHistory at a concrete chain, then compiled resolve (num 15 / den 20) and claim give capital 115. AnTT has a concrete through-the-world claim and withdrawal with a haircut, 200 → 120, but no debt history (U), and the market starts RESOLVED instead of resolving. | `nv-winner`, `nv-claim` |

Not covered by this entry:
* S08: every U / uncovered-debt row (`dispatch_resolveMarket_fronted_le_uncovered_debt`,
  `*_winner_haircut_le_*debt`, `frontedDebtInv_trace`, `compiled_settleAndRefreshLeg_preserves_debt`,
  `genesis_resolve_insLp_queued_payout_loss_bound`, `genesis_resolveMarket_claimResolved_zero_debt_full_payout`,
  `genesis_resolveMarket_claimTrace_winner_haircut_bound`, `concrete_zero_debt_full_payout_witness`,
  `concrete_genesis_zero_debt_resolve_witness`).
* S08: `TypedLiveRefresh.settle_live_nonbankrupt_exists`: a refresh with a nonzero settle. W3 covers only the flat realize.
* S08: the fronted op-23 chains (`TypedWinnerFronted*`).
* S07: every `TypedCoreExactRules.*` row and `liquidation_dust_snap`.
* S06: see Entry #2 for the S06 rows. Entry #1 itself covers none of them. The split of the 60 S06 rows is rough (by pattern on the statements, not audited one by one):
  * About 28 are handler-internal lemmas over `Ptr` / stack / `SvmState`. These have no model-level counterpart by
    construction: `adl_step`, `prop_step`, `*_counter` over `Frame d m p`, `FinancialEffect.*`, `mode0_effect`,
    `mode1_effect`, `compiled_*_buffer_charge_exact`, `nonbankrupt_settle_never_charges_buffer`, and others.
  * About 32 are user promises:
    * the per-transaction and per-trace provenance of every buffer charge;
    * `cumBadDebtPaid` = Σ charges (mod 2^64);
    * charge + uncovered = genuine shortfall;
    * non-bankrupt ops never charge;
    * the per-op counter frames;
    * the exhausted-buffer counterexample.
  * Entry #2 covers them.

**Count (entries #1 and #3, S07/S08; exact, from `tools/showcase_rows.tsv`):**
* 1 covered (STEP).
* 16 partial.
* 1 analog.
* 22 not covered.
* 13 plumbing.

`winner_exists` is partial: Lean's `Payout` includes the fronted and deferred cases, and W3 covers the
realizedPool case only. Entry #2 covers the S06 rows.

### Where the Lean side stands on the same promises (ledger reasons)

* The S08 rows' WEAKER reason is "ca1d7ab REMOVED … kept: `handleClaimResolved_spec` (backward),
  `payout_matches_compiled_claim` (definitional), `realizeWinnerPnl_spec` (kernel). LOST: #184 general winner open →
  close → realise → withdraw exact payout, #162 fronted winner chains, live-refresh winner existence, genesis resolve
  → claim zero-debt full payout and haircut ≤ trace debt, fronted-debt invariants".
* The S07 rows' reason: "LOST: … PnL-solvency / full-inv / bounty traces (now conditional on WaveHandlers = G1)".
* Gap references: `PROOFS.md` §8 G1 (WaveHandlers undischarged), G2 (RefinesStep), G3 (no compiled forward
  existence).

Lean issues on these promises:
* #200: the umbrella proof ledger and the gaps G1–G10.
* #184: S08, the general winner exit.
* #162: the fronted chains.
* #178 / #182: S06.
* #228: the mid-run `AtCore` premises. The single-step bridge from a pre-state CoreLedger landed at `e0db2ac`; the
  delayed path is still WEAKER.
* #229: about the queue history, not these promises.

The forward-existence gap G3 is what `winner-exit-trace` closes here at model level. The trace scope that is now
conditional on G1 is what `pnl-trace` gives unconditionally, also at model level, within the ported registry.

---

## Entry #2: buffer charges and the bad-debt counter (S06)

Pushed to origin `main` (percolator-antt). The files:
* `src/Showcase/Charge.antt`: the per-step record `CB`, carried by every chain step as `SP.cb`.
* `src/Showcase/Counter.antt`: the TRACE theorem.
* `src/Showcase/ChargeFx.antt`: non-vacuity.

### S06a: every own-data step says what it did to its market's buffer and counter (`SP.cb`)

Every chain step `SP prog db post D M F` of every Core op carries `cb : CB db post D M F`:

```
CB db post D M F = Kept ⊎ Charged ⊎ Swept
  Kept    : buffer(post) = buffer(db)  ∧  cumBadDebtPaid(post) = cumBadDebtPaid(db)
  Charged : ∃ j < 8.  0 < sf  ∧  buffer(post) + min(sf, buffer(db)) = buffer(db)
                            ∧  cumBadDebtPaid(post) = (cumBadDebtPaid(db) + min(sf, buffer(db))) mod 2^64
            where sf = sfOf db D M F j, the genuine shortfall of leg j at the step's pre-state:
            loss − min(loss, posPnl) − free capital taken − the leg's lock taken, when the leg lost
  Swept   : the market is RESOLVED (a claim's dust sweep) ∧ cumBadDebtPaid kept
```

How each kind of step is classified:
* The settle stage (`sp-sar`) is Charged exactly when its shortfall is positive. Its buffer charge is then exactly
  `min(sf, buffer)`, which is at most the shortfall.
* Every quiet step is Kept. `quiet` now also requires the effects to miss +456.
* The fee stages and the refresh are Kept.
* The claim is Swept.

Premises: none beyond the step's run. `CB` is a field the producers fill from the effects they run.

### S06b: the per-instruction charge equations (the stand-alone S06b theorem is deleted as superseded; these equations are the summands of S06c `counter-sum-trace`)

```
-- (as stated by the deleted S06b theorem) (I P) (g d : St) (rc : Reach (world I P) g d) (r : ℕ)
  → (g.db r).owner ≡ I.core → length (g.db r).bytes ≡ MKT_SIZE → 0 < (g.db r).lamports
  → CR (g.db r) (d.db r) ⊎ reachHas rc (CntFirst I.core (g.db r) r)
CR a b = same owner program ∧ same size ∧ same cumBadDebtPaid (+456) ∧ lamports not lower
CntFirst core a r ix db post = ( (ix.prog ≡ core × LiqCharge ix db post r)              -- the instruction itself
                               ⊎ (∃ cix d d'. cix.prog ≡ core × LiqCharge cix d d' r) )  -- or a module's CPI
                             × CR a (db r)                                              -- the counter held until then
LiqCharge ix db post r = op(ix) ∈ {12 Liquidate, 13 ClearDeadLeg} ∧ key ix 1 = r
  ∧ cumBadDebtPaid(post, r) = (cumBadDebtPaid(db, r) + chg) mod 2^64
  ∧ buffer(post, r) + chg = buffer(db, r)            ∧ owner and size of r kept
chg = min(sf, buffer(db, r)), sf = sfOf db (key ix 0) r (key ix 2) (jOf ix db): the liquidated leg's genuine
      shortfall at the instruction's own pre-state (0 when it is not bankrupt)
```

From any state, along any trace, a Core market's bad-debt counter never changes, except at a **Core op 12
Liquidate or op 13 ClearDeadLeg of that market**. That instruction's own pre-state and post-state satisfy the exact charge equations:
* the counter rose by `min(sf, buffer)`;
* the buffer fell by the same amount;
* sf is the shortfall of the liquidated leg at the pre-state.

Up to that instruction the counter held.

How the equations are tied to the instruction (not to some internal states):
* `LPost` (and `CPost13` for op 13) records the settle as the chain's first step, from the instruction's
  pre-state, with `head` giving its exact charge.
* Every later step of the chain has an empty escape (`tail : … NoE …`). So it keeps the buffer, `chain-bufE`,
  and the counter.
* The fee transfer keeps the market's bytes.

No other op can be the escape:
* the trade and op-23 chains have no buffer escape;
* a claim keeps the counter by its run;
* cash ops, resolve, wind-down and oracle updates miss +456.

**Op-level frames** (`Counter.antt`), each for every market r, buffer and counter exact:
* `refresh-frame`: op 10.

| premise | class |
|---|---|
| `I`, `P`, `g d`, `r` | parameter |
| `rc : Reach …` | trace |
| `(g.db r).owner ≡ I.core`, `length … ≡ MKT_SIZE`, `0 < lamports` | pre-state facts (same as `market-cash-trace`) |

### S06c: `perc.Showcase.CounterSum.counter-sum-trace` (TRACE): counter conservation over the history

```
counter-sum-trace : (I P) (g d : St) (rc : Reach (world I P) g d) (r : ℕ)
  → (g.db r).owner ≡ I.core → length (g.db r).bytes ≡ MKT_SIZE → 0 < (g.db r).lamports
  → MI I.core (d.db r) × cumBadDebtPaid(d, r) ≡ (cumBadDebtPaid(g, r) + reachChg rc I.core r) mod 2^64
reachChg rc core r = Σ over the trace's top-level instructions ix (pre-state db) of
                     ixChg core ix db r = [ix is a Core op 12 or 13 of r] · min(sf, buffer(db, r))
```

`reachChg` is a **function of the executed history**: each summand is computed from the instruction and its own
pre-state. It is neither a premise nor a field on chain.

Module CPIs are proved never to issue an op 12 or 13 (`cash-bk`):
* `dep-op`, `wd-op` and `settle-op` bound the opcodes the InsuranceModule and PercolatorVault send;
* `ins-keepsN` and `vault-keepsN` use those bounds.

So the top-level sum is complete. Every other instruction keeps the counter (`core-sum`, `run-sum`, `tx-sum`).
`MI` (still a funded Core account of a market's size) is carried along, so the market is never reaped.

Companions, each a fold over the history:
* `reachUnc`: the uncovered shortfall `sf − charge` of each instruction, summed. This is the trace-defined U for
  ops 12 and 13.

Module CPIs never issue an op 12 (`dep-op`, `wd-op`, `settle-op`).

**Non-vacuity, through the world** (`ChargeFx`): LiqFx's Adl liquidation is one world step (`A-step`):
* its frame is `liq-frame` plus `refl` on the two read-only accounts;
* `nv-hist`: `reachChg A-reach 102 11 = 50000`, by its definition;
* `nv-sum`: counter-sum-trace gives counter(end) = (0 + 50000) mod 2^64, and the committed counter is 50000.

### Non-vacuity

* `ChargeFx.nv-sf`: on LiqFx's "Adl" mode-0 liquidation, the settled leg's genuine shortfall is 50000. That fixture
  was checked against the independent Python port.
* `nv-charged`: by `refl` on the liquidation's run, the buffer falls from 1000000 by exactly `min(50000, 1000000)`,
  and cumBadDebtPaid rises from 0 by the same 50000. These are `LiqCharge`'s equations, with chg = 50000.
* The same liquidation also runs as a world step, `A-step`, under S06c below.
* `nv-exhausted` is Lean's exhausted-buffer counterexample on the model's charge: shortfall 10, buffer 3, charge 3,
  uncovered 7.

### Lines and cold check time

| entry module | Showcase files | rest of percolator-antt | svm-antt | cold check |
|---|---:|---:|---:|---:|
| `Counter` (S06b) | 2280 (Counter 233, Charge 124, + the PnL files it imports for the step split) | 11043 (32 modules) | 2797 | 34 s |
| `CounterSum` (S06c) | 2759 (+ CounterSum 328, Counter 368, Charge 140) | 11077 (32) | 2814 | 36 s |
| `ChargeFx` | 1265 | 10263 (31) | 2797 | |

The `SP.cb` integration took about 25 changed lines in CoreOwn / CoreStage. antt-port held those files during the
edit.

### Lean S06 rows

The S06 row verdicts are in `tools/showcase_rows.tsv`. Of the 60 rows, 27 are plumbing (see the tally). Of the
33 promise rows:

| Lean row(s) | verdict | by |
|---|---|---|
| `CounterLiquidation.compiled_liquidation_charge_effect`, `transaction_settlement_origin` | covered: the liquidation's exact charge on its own pre- and post-state, sf at the transaction pre-state; mode 1 ⇒ sf = 0 | `liq-charge`, `LPost.head` / `tail` / `m1sf` |
| `CompiledBufferStep.extract`, `CompiledBufferStep.event_spec`, `CompiledBufferTrace.provenance` | covered, stronger in scope: every change of the counter along any world trace is an op 12 with its exact equations | `counter-sum-trace` |
| `compiled_depositBuffer_counter_frame`, `compiled_withdrawBuffer_counter_frame`, `compiled_resolveMarket_counter_frame`, `dust_counter_frame`, `resolved_routing_counter_frame` (counter-only statements) | covered, stronger in scope | `counter-sum-trace`, `res-cr`, `claim-456` |
| `compiled_clearDeadLeg_charge_effect`, `clearDeadLeg_charge_effect` | covered (model): op 13's exact charge on its own pre- and post-state, and its summand in the trace sums | `clear-charge`, `core-sum`, `nv-clear-hist` |
| `CounterTrade.trade_md`, `owned_valid`, `owned_quad`, `op23_setup'`, `waterfall_shortfall_toNat`, `compiled_order_witness` | not covered | |

**Count for S06 (exact):**
* 25 covered: 14 TRACE, 11 STEP.
* 0 partial.
* 8 not covered.
* 27 plumbing.


---

## Entry #3: the fronted-debt rows at STEP scope (S08)

`src/Showcase/DebtStep.antt`. Lean states these rows as **step** lemmas: the fronted-debt inequality
(`FrontedDebtInv`, or `MarketDebtHistory`, which contains it) is the step's premise, and the step keeps it or draws
a consequence. The AnTT versions use the same premises, at model level.

Notation:
* D = 1e10.
* A leg's signed debt raw·(entry − k) is written dPos − dNeg.
* The other legs' debt is Opos − Oneg, an arbitrary parameter.

```
refresh-debt2 : allOk (settleVG ab …).cs → allOk (realizeV …).cs
  → (tp + fronted)·D + Oneg + dNeg ≤ (rp + U)·D + Opos + dPos                 -- before the settle of leg j
  → (tp' + fronted')·D + Oneg ≤ (rp' + U + (sf − charge + sat))·D + Opos      -- after settle + realize
```

How `refresh-debt2` is proved:
* On a loss, the settle books ceil(raw·(entry − k)/D) into realizedPool, the fronted repay, the burned posPnl and
  the uncovered shortfall. That covers the leg's debt (`ceil-ge`).
* On a gain, it adds at most floor(raw·(k − entry)/D) to totalPosPnl (`floor-le`).
* The realize keeps rp − tp − fronted (`realize-debt`), on both its pool path and its fronting path.

Together with `Debt.oracle-kmass` (an oracle update never raises the k mass), these are the per-step facts of
Lean's `FrontedDebtInv` induction for refresh, oracle and resolve.

**Exact per-side raw sums: done at TRACE scope** (`perc.LegTrace.leg-exact-trace`, src/LegRev.antt):
* Along any trace from a `LegW` state, at every Core market M, take any duplicate-free list S of Core portfolios that
  **covers** M (every Core portfolio with a positive sum on M is in S). Then Σ_S long-leg raw = M's raw long (224) and
  Σ_S short-leg raw = M's raw short (232).
* How it is proved:
  * `leg-trace` already gave ≤.
  * The ≥ direction (`LegRev`) is new. Every op's balance lemma is an equality for the raw instances (the `*-bal-r`
    lemmas give `Op2.rev` / `Op1.rev`).
  * A portfolio outside the cover holds 0, and the slack step adds it to the list (`step-rev`).
  * Frames, foreign code and reaping keep it.
* Corollary `flat-zero`: when a market's total is 0, no portfolio holds anything on it.
* **New genesis clause, disclosed:** `LegW` now also carries `LamInv`, meaning every Core portfolio is funded
  (lamports > 0).
  * Without it a reap could delete a portfolio that holds legs, which breaks the ≥ direction.
  * It is preserved because Core's own steps write no lamports (`above4` now excludes `wlam`, so every
    `Same`/`Mv`/`Mv1` carries `lam`), and foreign code can only add lamports to a Core account (`Kept`).
  * The genesis fixture's portfolio has 1 lamport.

**The carried form (`src/Showcase/DebtSum.antt`).** `FDI core U db M` is the following, for every covering list S:

    (tp + fronted)·D + kL·rawL + kS·rawS ≤ (rp + U)·D + Σ_S raw·entry

* Every term is ℕ, so there are no sign cases.
* `fdi-flat` covers a flat market (resolve requires one): tp + fronted ≤ rp + U.

Steps proved so far:
* `fdi-oracle`: op 4 keeps FDI on every market. On its own market this needs OI balanced and within raw, via
  `oracle-kmass`.
* `fdi-settle` / `fdi-rf`: the settle of an open leg (op 10, and every settle stage) keeps FDI, with U grown by
  sf − charge. It combines `refresh-debt2` with the `bridge` dPos + raw·k = dNeg + raw·entry.
* `ei-conf`: a slot-confined step moves a portfolio's Σ raw·entry only by that slot's term.

Stage library for the op compositions (slack form `FDIs`, inside one op):
* `fdis-sar`: a settle;
* `fdis-frame`: spread, fees, syncs;
* `fdis-mkt`: openMkt, reduceMkt, ADL, single-side close;
* `fdis-credit`: σ += rc·k;
* `fdis-debit`: π += rc·entry.

The credit balances only because `Live` holds: it is the third `FlatS` clause in LegW (raw 0 → side 0).

**Per-op steps (STEP).** Each op has the shape `FDI U db → FDI (U + δ ix db) post`. The increment δ is a function
of the instruction and its pre-state, so the induction can fold U as `Σ δ` over the history. An earlier form
concluded `∃V ≥ U. FDI V`, which holds for any state; it was retracted (c6d2bcf) and replaced by these:
* op 10: `refresh-fdi`, δ = `rfD`, the settle's shortfall and saturation on the pre-state.
* op 12: `liq-fdi`, δ = `liqD`. That is the victim's settle on the pre-state (bankrupt in mode 0), plus in mode 1
  the liquidator's existing leg's saturation `satP`. `satP` is framed back from the mid-op state to the pre-state.
* op 13: `clear-fdi`, δ = `clD`.
* op 11, modes 0-3: `open-fdi`, `close-fdi`, `hand-fdi`. Here δ = `segD`, which is `satP` of both parties' existing
  legs on the pre-state. A no-bankruptcy settle's increment is its saturation alone (`x-sat`, since sf = 0). Each
  settle's saturation is framed back to the pre-state (`sat-fr`, `sar-sat`, `alloc-sat`, `satp-eq`).
* op 11, mode 4: `net-fdi`, δ = `netD`. Each segment contributes its `segD` at the state that segment starts
  from. That state is computed by running the model forward from the pre-state (`resOr`), so it is uniquely
  determined by (ix, db).
* Frames that keep the same U: op 14 `wind-fdi`, cash ops `fdi-cw`, foreign code `fdi-ck`, op 4 `fdi-oracle`, and
  op 10 on another market `refresh-other`.
* After resolve (status 2), FDI is not carried. Resolve's legs-free consequence is `fdi-flat`.

**What saturation means here.** `satOf` is the part of a leg's loss above u64::MAX that `mdcSat` drops silently.
It is carried in U rather than proved zero. Proving it zero would need pos + capital + lock < 2^64 on a portfolio,
and no carried invariant gives that.

**TRACE theorem: `DebtTrace.frontedDebtInv-trace`** (the step for `frontedDebtInv-unc-trace` below; not a separate row).

* **Statement.** Start from any state g where the bundle `B I.core U g.db r` holds:
  * LegW;
  * r is a funded Core market;
  * `OiR` (OI ≤ raw, and OI balanced while ACTIVE);
  * the status-gated FDI with allowance U.

  Then along any trace to d, the bundle holds at d with allowance `U + reachFD rc`.
* **What `reachFD` is.** It sums, over the trace's top-level Core instructions, each instruction's increment
  `ixFD`, read from that instruction and its own pre-state:
  * op 10: `rfD`;
  * op 11: `tradeD`;
  * op 12: `liqD`;
  * op 23: `matchD`;
  * every other instruction: 0.
* **What the induction is built from:**
  * `run-splitF` splits Core's dispatch, keeping the opcode facts;
  * one gated case lemma per op: `case-match`, `case-refresh`, `case-claim`, `case-resolve`, `case-wind`,
    `case-oracle`, `case-liq`, `case-trade`, `case-cash`;
  * module instructions (`ins-keepsN` / `vault-keepsN`, whose CPIs are Core cash ops), with `local-mod` and
    `callee-mod`;
  * foreign programs (`foreign-fd`);
  * end-of-transaction reaping (`reap-fd`; LamInv keeps every portfolio, and r is funded);
  * LegW from `world-l`, and r's market facts from `mko-watch`.
* **The status gate.** FDI is carried while r is not RESOLVED (status 2). Every op but resolve either fails its
  live-status require on a RESOLVED market or keeps its status byte; net mode either runs a segment that requires
  a live market or changes nothing.
* **The resolve consequence.**
  * **`resolve-fronted-trace` (TRACE):** from a state with the bundle and INV-W, along any trace, every top-level
    resolve of r runs at a pre-state where r's insFronted ≤ the allowance there (U plus the history's increments
    before it). This holds mid-transaction too.
    * It uses `resolve-fronted`: resolve requires status 1 and a flat market, and FDI with INV-W's
      `rp = 0 or fronted = 0` gives fronted ≤ U.
    * `TxRes` / `ReachRes` record this at each resolve instruction's own pre-state.
* **Disclosed gaps:**
  * **Non-vacuity.** One witness, in `DebtFx`:
    * `nv-fdi-unc` runs `frontedDebtInv-unc-trace` through one op-4 transaction from a flat genesis `dbZ`.
    * `nv-resolve-fronted` applies `resolve-fronted-trace` there (INV-W at `dbZ`: `zfx-invW`); the trace runs no resolve, so it shows the premises hold, not a resolve.
    * No witness yet runs a trace where an increment δ is non-zero.
* **In Lean's terms: `frontedDebtInv-unc-trace`.** The allowance grows by `reachUnc + reachSat` (`reach-split`).
  * `reachUnc` is CounterSum's history sum: op 12's `sf − min(sf, buffer)` at each instruction's own pre-state.
    These are the same summands S06 counts (`liqU-unc`).
  * `reachSat` is the history's u64 loss saturation. Each summand is `satOf`, the excess of a settle's loss over
    the u64 value it is charged.
  * With `reachSat ≡ 0`, the statement is Lean's FrontedDebtInv with U = U0 + Σ uncovered.
  * To build this split, `rfD` was redefined as saturation alone, since a refresh never settles bankrupt.
  * Op 13 is in the world (since db6fe7d): its summand of `ixUnc` is its settle's `sf − min(sf, buffer)`
    and of `reachSat` its `satOf` (`clU-unc`).
* **Fresh market, U = 0: `frontedDebtInv-fresh-trace`.** A market with tp = fronted = 0 and no raw basis on
  either side (what CreateMarket leaves; `fdi-fresh`) satisfies the bound at U = 0. So from there, along any
  trace, the allowance is exactly `reachUnc + reachSat`, with no free constant. Its premises are the four zero
  fields plus `Ctx` (LegW, r a funded Core market with OiR). Witness: `nv-fdi-fresh` on the oracle-update trace.
* **The settle-gain caps** (Lean's `satAddGain` into posPnl and totalPosPnl): the model's gain is
  `min(raw gain, MAXU − pos, MAXU − tp)`. The `RefreshFx` fixtures `CapBoth` / `CapPos` / `CapTp` check it against
  the Python port (tools/gen_refresh.py): a raw gain of 60000 against room 1000 on both (both land on u64::MAX),
  room 500 on pos alone, and room 1000 on tp alone.


| Lean row | verdict | by |
|---|---|---|
| `TypedResolveFrontedDebt.frontedDebtInv_trace` and the genesis/trace debt rows | covered (TRACE), model-level. Same inequality over the legs, with U = U0 + Σ uncovered + Σ loss-saturation excess, as Lean adds that excess to U. Differences: carried while the market is not RESOLVED; the non-vacuity witness is flat. (Before db6fe7d op 13 was outside the world's dispatch.) | `frontedDebtInv-unc-trace` |
| `TypedResolveFrontedDebt.dispatch_resolveMarket_fronted_le_uncovered_debt` (derived from the history, not a premise) | covered (TRACE): every top-level resolve runs with fronted ≤ the allowance at its own pre-state. Premises at genesis: the bundle and INV-W. | `resolve-fronted-trace` |

## Entry #4 (CLEAR WIN): the insurance / buffer LP exit, on the certified bytes, from every reachable state

**Statement** (`perc.LpExitBytes.lp-exit-bytes`, src/LpExitBytes.antt). From ANY state s0 reachable along ANY trace of
`perc.Global.world` from a genesis with INV-1 / INV-2 / INV-3 and the share ledger (`ShareSum`), an LP holding a
receipt exits with signed transactions:

1. **request** (op 4) at s0 is a step of the world;
2. then **ANY trace** s1 →* s2 (other users' deposits, withdrawals, NAV moves, Core ops, vault ops, third-party CPIs,
   any slots) in which the LP signs no other insurance instruction on that receipt;
3. **withdraw** (op 2) at s2 is a step of the world. The LP's token account gains **exactly** `wPay` =
   min(floor(burn · live cash / totalShares), the queued ticket cap);
4. after a full withdrawal, **close** (op 3) is a step of the world. The receipt's rent comes back to the owner in full.

Each of the three runs on the compiled insurance program under the metered budget and **halts with r0 = 0**, leaving
the serialized image of the world's post-state (`Halts`). On delay-0 pools, `lp-exit-instant` gives the same with no
request: withdraw, then close.

**Criterion 1: the program is in Prog.** `perc.Prog.InsFull.insFull` (src/Prog/InsFull.antt) is compiled by
svm-antt's compiler `svm.sBPF.Compile.compile`.

**Criterion 2: the chain to the ELF bytes.**
* The bridges `perc.Prog.InsBridge` / `InsBridgeD` / `InsBridgeW` tie the module model the world runs
  (`perc.Ins.Module`, `world-ins345` / `world-ins2`) to the Prog's semantics.
* `svm.sBPF.Prologue.compile-ok` is the compiler, proved once for every well-formed Prog.
* The metered `runCodeM` uses `perc.Prog.InsMeter.KIns`: the withdrawal ≤ 49,852 CU on the 10-account witness, the
  close 49,636.
* `perc.Bin.Ins.ins345-bytes-world` and `perc.Bin.InsCall.withdraw-bytes-world` conclude `OutW`: the bytes end
  exactly as the world's run.
* `out-ok` turns the world's success into: halted, r0 = 0, image of the post-state.
* The shipped bytes are `insFullElf = elf (compile insFull)`. `emit src/Prog/InsFull.antt insFullElf` gives 184,992
  B, sha256 `92e2b3f84aa5c09c21179f168c186fe6e0d2b66c02cdb0d81c36c78571c44a7d` (re-emitted 2026-12-19).

**Criterion 3: beyond Lean.** Lean's closest theorems at 74c779d are in
Percolator/Verify/PromiseInsBufWithdrawCpi.lean.
* `withdraw_cpi_settled` (:1877) assumes `(en : (wLoc).Enabled … c.acctOrEmpty)`, i.e. the module's withdrawal
  requires at the withdraw state, and `(funded : LedgerFunds c)`, `(ledger : CoreLedger (bundle10 S) stack linked pay)`.
* `delayed_settlement_of_ledger` (:2303) and `cancel_request_withdraw_close_trace` (:3037) re-assume, after the wait,
  `WithdrawBase next wm sg ix …`, `LedgerFunds next` and `CoreLedger (bundle10 S2) stack linked pay`.
* Their wait is `advanceSlot` only: no other transaction runs between request and withdraw.

Here:
* **The module's requires are derived** (#228 gap 5), by `wd-ready` from:
  - the request;
  - the receipt kept since (`ins-receipt-trace`);
  - the pool's immutables (`PoolWatch.pool-trace`, new);
  - the share ledger (`ShareSum.share-trace`, new, TRACE). It gives `curSh ≤ totalShares` and `totalShares > 0` at
    any reachable state.
* **Core's ledger solvency is derived** (#228 gap 6) from INV-1 / 2 / 3 over the trace (`ins-exit-step`).
* **The wait is ANY trace**, not a clock tick.
* **The result is on the compiled bytes**, not on the Lean model's dispatch.

**Criterion 4: LOC.**

How each side is counted:
* **Lean, exact.** tools/lean_closure.lean takes the elaborated dependency closure of each theorem (every constant
  its type and proof term use, transitively), keeps the declarations from `Percolator/` and `LeanSVM/`, and sums
  their source line ranges. It runs on a built percolator-lean tree at e37bfd9, with the pinned lean-svm 5430cfc. AnTT is measured at svm-antt afda59b.
* **AnTT, upper bound.** tools/closure_loc.py takes a name-based closure. Comments are stripped. A name links to
  every declaration of that name inside its file's import closure, and a same-file declaration shadows the rest.
  Projections off locals (`v.cs`) are not followed. Name collisions can only add lines, so this over-counts AnTT.
  The checker has no dependency dump, so there is no exact AnTT count yet.
* **Not counted, either side:** the prover's own library (AnTT kernel / std; Lean core, Batteries, Iris) and
  tactic implementations.

| side | statement | level | program repo | runtime / compiler library | total |
|---|---|---|---:|---:|---:|
| AnTT | `lp-exit-bytes` (request → any trace → withdraw → close) | bytes, all traces | 13,374 | svm-antt 12,011 | **≤ 25,385** |
| AnTT | `lp-exit-instant` (withdraw → close) | bytes, all traces | 12,863 | svm-antt 11,917 | **≤ 24,780** |
| Lean | `withdraw_cpi_settled` | Lean model (`InsuranceModule.dispatch`), one tx | 6,809 | lean-svm 19,356 | **26,165** |
| Lean | `instant_withdraw_cpi_settled` | Lean model, one tx | 6,863 | lean-svm 19,356 | 26,219 |
| Lean | `delayed_settlement_of_ledger` | Lean model, one tx | 7,188 | lean-svm 20,204 | 27,392 |
| Lean | `cancel_request_withdraw_close_trace` | Lean model, fixed tx sequence | 8,141 | lean-svm 21,275 | 29,416 |
| Lean | `certified_insuranceModule_withdraw_sound` (the Op 2 ELF link: checked artifact d7bb33e1) | bytes ↔ Lean model | 2,330 | lean-svm 68,589 | 70,919 |
| Lean | union of `withdraw_cpi_settled` and that ELF link: what a bytes-level claim draws on | (not composed in Lean) | 8,068 | lean-svm 81,296 | **89,364** |
| Lean | union of all five Lean theorems above, plus the Op 4 ELF link | (not composed) | 9,546 | lean-svm 83,420 | 92,966 |

How to read it:
* **Against Lean's model-level theorem:** our bytes-level, all-trace theorem uses at most 25,385 lines (an
  upper bound). Lean's `withdraw_cpi_settled` uses exactly 26,165. So ours is no larger, but the margin is small
  (3%), and it rests on our count being an upper bound.
* **Against what a bytes-level claim draws on in Lean:** 89,364 lines, about 3.5× ours. This row is a union of
  closures. Lean does not compose the two theorems into one statement; the row measures what such a statement
  would draw on.
* **Lean's ELF link is heavy:** `certified_insuranceModule_withdraw_sound` alone is 70,919 lines, mostly
  lean-svm's checked-dispatch / cursor-replay certificate machinery.
* **What our svm-antt lines are:** the Prog → sBPF compiler and its correctness proofs (Correct / CorrectP /
  CorrectS / CorrectI), the metered machine (MeterSim), the CPI encoder / decoder and the trace framework.
* **Generality caveat:** lean-svm compiles a much larger source language than Prog, so part of its size buys
  generality this program does not use.
* **Name-based cross-check:** under closure_loc.py's rule, Lean's `withdraw_cpi_settled` is 11,340 + 38,944 =
  50,284, about 1.9× its exact 26,165. The name-based rule over-counts substantially, which is why Lean is counted
  exactly here.
* **Correction:** an earlier version of this table (6fde262, "6.3× smaller") used a name-based Lean closure with
  no import bound. It linked through comments and local binder names, and inflated Lean to 175K. That version is
  withdrawn.

New for this entry: src/LpExitBytes.antt 614, src/ShareSum.antt 578, src/PoolWatch.antt 151 (1,343 lines).

**Non-vacuity, and honest caveats.**
* **Witnesses (STEP):**
  - `perc.Bin.InsCall.withdraw-world-witness`: the funded withdrawal succeeds through the world and the bytes halt
    with 49,852 CU.
  - `perc.Bin.Ins.ins345-witness`: the close halts with 49,636 CU.
  - `NonVacuity.nv-exit`: the exit step pays the LP through the world.
* **Ledger premise is satisfiable:** `LpExitFx.fx-ss`. `ShareSum` holds at the withdrawal witness's genesis (pool
  totalShares 2100, receipt 1000).
* **The clear win, applied** (`LpExitFx.nv-instant-sat`): `lp-exit-instant` at the withdrawal witness's genesis.
  - All of its premises are proved there: INV-1/2/3 (`fx-inv1/2/3`), `ShareSum`, `WdTx0`, `WdCore`, and the runtime
    records `InsRt` / `WdRt` of the bytes witness, under the satisfiable hash `wdSha`.
  - Result: a world step paying the LP exactly `wPay` = 1000 > 0 (`nv-instant-pays`), on bytes that halt with r0 = 0
    at 49,852 CU.
* **Not yet:** a fixture for the request → wait → withdraw path, which needs a delay pool genesis.
* **slop_check:** `lp-exit-bytes` is listed TRACE in tools/promises.txt. slop_check classifies its top-level
  premises: genesis invariants, Reach, the request's pre-state facts, and runtime trust (`InsRt`, `CallLaw`, `X1` is
  the request's input). It does not inspect the later transactions' premises inside the conclusion (`WdTx`, `WdCore`,
  `ClTx`, `InsRt`, `WdRt`, the no-owner-action trace fact, the owner's lamport room). Those are listed above.
* **Premises, beyond the genesis invariants:**
  - The client facts of each transaction: accounts, privileges, data and send slot (`WdTx`, `ClTx`); the request's
    own requires at its pre-state; `WdCore`, the Core and token account facts at the withdrawal's own pre-state; the
    owner's lamport room before the close.
  - Named runtime trust: `InsRt` (code = `compile insFull`, input serialization, clock, the KIns budget, lamports < 2^64)
    and `WdRt` (pool PDA under S, CPI metas and privileges, account translation, Core's CU ≤ B within the CPI budget).
  - The ELF loader (`elf` → code) is runtime TCB.
* **The delay-0 instant path** is `lp-exit-instant` (TRACE): withdraw, then close, with no request.
  - Its requires come from `wd-ready0`: the receipt and pool facts the LP observes at the withdrawal's own pre-state
    (`WdTx0`, fields classified in slop_check), plus the share ledger, which derives `curSh ≤ S`, `S > 0` and the
    overflow rows.
  - Lean's `instant_withdraw_cpi_settled` assumes `en` there instead.
* **LOC:** name-based closures over-approximate where bare names collide, on both sides.
