Written in **AnTT** (the proof assistant from [anthropics/rattle](https://github.com/anthropics/rattle)); no Rattle-language code; sBPF compiler track: [svm-antt](https://github.com/aeyakovenko/svm-antt) `src/Sbf`.

**Upstream tracked (2026-12-19):** percolator-lean origin/main `e0db2ac` (lean-svm `122d89f`). Ported from
`f216be7`; the handler changes since then, all ABI-compatible, are checked: `dae6a4c` (#234 Ins market-header
guard: ported), and the Query/RecordAction refactor of op 14, Ins RequestWithdraw and CancelWithdraw (same
requires in the same order, same writes: nothing to port). ABI fixtures: `tools/ts_ix.json` regenerated from
percolator-cli `019a590`, unchanged; error codes 510-517 (Ins and Vault tables) match.

**Runtime divergences (svm-antt docs/RUNTIME.md, antt-rt):** D1 (rent minimum, live Rent sysvar 2575/byte) and
D10 (p-token error codes) applied in svm-antt 055cf48; D2/D3 (rent_epoch, SIMD-0449 input tail) pending with
antt-sbf (they change `Serial.image`). D4: every `loads` guard here reads an account the reading program cannot
change, so `AccountDataTooSmall` is the mainnet code at each. D5 (end-of-transaction rent check, not modeled by
`Trace.Step`): the liveness theorems' transactions never lower a writable account's lamports except
CloseReceipt (to 0) and never resize one, so mainnet's rent-state rule (SIMD-0392) admits them (argued, not
proved); a liveness proof that creates or funds an account will use `Runtime.Tx.run`.

# Lean ↔ AnTT comparison

Lean sources: percolator-lean `origin/main` = `f216be7`, lean-svm `ce3aca1`. AnTT: this repo and
[svm-antt](https://github.com/aeyakovenko/svm-antt).

## Two different levels: read this first

* **Lean "Compiled"** theorems are about the handler code itself (`SolanaM` over the serialized
  input and a pointer memory model), which lean-svm compiles to SBF with certificates. **Lean
  "Model"** theorems are pure arithmetic over `Nat`.
* **Most AnTT theorems here are about an executable functional model** (an account database `Db`) of
  the handler at the exact byte layout, transcribed by hand from the Lean source in the Lean `require` order. Nothing links
  that model to the Lean code or to SBF; the transcription is trusted, and checked only by the ABI
  fixtures (`src/Abi.antt`). So against a Compiled row an AnTT theorem has a **weaker trust chain**
  whatever its statement says. **Exception (slice 2, see "Byte level" below):** for the CPI-free
  handlers (Ins Cancel/Request/Close, Vault Cancel) the model's committed transaction is proved equal
  to the run on the Agave serialized input bytes, so their promises hold at byte level; the gap to the
  Lean side is then only SBF code + compiler certificate, which this AnTT port does not have yet (the sBPF compiler track is in svm-antt `src/Sbf`). The verdict column judges the **statement** (what is promised, and
  under which premises); the level column says what it is about.
* Lean premises that only exist because Lean models memory (`StackRoom`, `hSpLo/hSpHi`, `inAccMem`,
  `spansDisjoint`, `InsDepositLayoutOk`, `LiquidityLayout`) are **not modeled** here. They are not
  counted as discharged and do not make a row STRONGER.

Verdicts: **STRONGER** = the AnTT statement implies the Lean one's user-facing content and either
says more or needs fewer non-memory premises; **SAME**; **WEAKER** = the AnTT statement says less
or assumes more; **NEW** = no Lean theorem states it; **NOT PORTED**.

## Scope: TRACE vs STEP (slice 4) — read this second

**Owner's rule:** every user promise is a TRACE theorem: it holds at every state reachable from genesis
by **any finite sequence of any transactions of any programs**, sent by any signers (adversaries
included), at any slots. A theorem about one handler run is a STEP lemma and **counts as not done**
for a user promise. The `Scope` column in the tables below marks each row. All rows from slices 1–3 are STEP.

**The trace model** (svm-antt `src/Trace.antt`, proved once for every app):

* `St = {db, slot}`. A `Step` is one **transaction**: a list of instructions run in order on
  uncommitted state, then committed once with the Agave reaping of zero-lamport writable accounts. The
  slot never goes back.
* An instruction of a **registry** program (here: InsuranceModule, PercolatorVault, Core) runs its
  modeled handler. Any other instruction — System, SPL Token, any adversarial program, including chains of
  CPIs among them and CPIs into registry programs, which appear as separate registry instructions in the
  same transaction — is **foreign**. A foreign instruction may do anything the runtime allows (`ForeignOk`):
  an account owned by a registry program keeps its data and owner and loses no lamports, and an account that
  becomes owned by a registry program arrives with zeroed data.
* Every instruction changes only accounts it received as writable (`Frame`, Agave's check).
* Top-level signers are anyone except a PDA of a registry program (`signersOk`).
* `Reach w g d`: `d` is reachable from `g` by finitely many steps.

**Named trust assumptions** (inside the model, never theorem premises):

1. The runtime is the svm-antt model: the Agave account rules (`ForeignOk`, `Frame`, CPI rules),
   reaping, and "PDAs are off-curve" (`signersOk`).
2. `SplSpec`, on every foreign instruction. An **initialized 165-byte token account** (state ≠ 0) may lose
   tokens or lamports, change its owner, delegate or close authority, be resized, be de-initialized, or
   leave the token program only with the authority of its owner, its delegate or its close authority. Each
   of these may be a signer, the PDA of a foreign program, or a token multisig (whose signer set is
   arbitrary). A freeze (state 1 to 2, by the mint's freeze authority) is allowed without them. No
   instruction changes an initialized account's mint field (`tokSafe` pins `T_mint`).

   Mints, multisigs and uninitialized accounts are not covered. Earlier versions were false for real SPL in
   two ways, both caught in review and fixed:
   * `MintTo` changes a mint's supply under the mint authority, at bytes the token-account layout reads as
     its owner field.
   * `InitializeAccount` writes an uninitialized account's owner field with no signature.

   The INV-2 vault is an initialized 165-byte account (`VaultFacts` pins state ≠ 0).
3. Not used yet: the oracle push is the Pyth value; keeper and user liveness.
4. **Loads past `data_len` fault** (mainnet SIMD-0460 + account-data direct mapping; percolator-lean
   #234). `rd` / `fld` are total (0 past the end), so each handler model lists every load the program makes
   before any size require on that account as an svm-antt `Account.loads` guard
   (`ACCOUNT_DATA_TOO_SMALL`). The model then fails exactly where the program faults. Which loads need a
   guard is a modelling obligation, checked by hand against the Lean source. The TCB track will check it
   against the binary. Guards today:
   * Ins Withdraw / RequestWithdraw: the market's magic and marketId, read only once the market's owner
     and size test passed (`mktLoads`).
   * Vault Op 9: the Dex's quoteMint and the vault portfolio's totalIm.
   * Every other ported handler requires the size of each account before it reads it.

   **#234 (closed market faulted Ins Withdraw / RequestWithdraw): fixed upstream in percolator-lean
   dae6a4c (`marketCash` tests the header before any load) and ported here.** The
   earlier fault theorems (against f216be7) are retired.
   * Their NAV is 0 at that point, since the close requires insurance = fronted = buffer = 0. The loss is
     the receipt rent, not principal.
   * `ins-exit-trace` is unaffected: its exit (`LpExit.mkt`) is from a live market.
   * Op 19 is not ported yet, so no ported op shrinks a market in this world today.

**Proved once, generic (svm-antt Trace):**

* `inv-trace` — an inductive invariant holds along every trace.
* `guarded-trace` — a per-account invariant guarded by a registry program, kept by that program's steps,
  holds along every trace. Foreign instructions, reaping and other programs' own-data steps keep it for free.
* `rel-trace` — the same for whole-database (relational) invariants.

Supporting lemmas:

* `step-keeps-own` / `step-others` — a handler step that writes only its own data and lowers only its own
  lamports leaves every other account as it was.
* `invoke-keeps`, `invoke-tc-shape`, `tc-shape` — the token transfer's effect at every account.
* `pda-token-safe` — a token account whose authority is a registry PDA, with no delegate, is never debited,
  re-owned or delegated by any foreign instruction.

| Promise | AnTT TRACE theorem | Statement | Premises (slop audit) | Scope |
|---|---|---|---|---|
| Core conservation (Lean `core_five_bucket_conservation`, PromiseCoreConservation; Lean: Dex-local, per handler) | `dex-conservation-trace` (src/Global.antt) | INV-1: for every Dex at every reachable state, `vaultBalance = totalCapital + totalInsurance + totalResidual + totalRewards + totalBuffer` | Inv at genesis; `Reach` | **TRACE** (from any Inv state, partial registry; non-vacuity in NonVacuity.antt) |
| Vault backing (no Lean counterpart) | `backing-trace` (src/Solvency.antt) | INV-2: for every Dex at every reachable state, `vaultBalance ≤` the SPL balance of its vault. The vault is a classic 165-byte SPL account whose authority is itself, a PDA of a deployed program, with no delegate and no close authority, and it stays funded. No two Dexes share a vault | Inv at genesis; `Reach` | **TRACE** (from any Inv state, partial registry; non-vacuity in NonVacuity.antt) |

| Dex totals bound their parts (no Lean counterpart as a trace invariant; Lean: per-handler bucket updates) | `buckets-trace` (src/Buckets.antt) | INV-3: for every Dex at every reachable state, and every duplicate-free set of its markets (portfolios), the set's insurance / buffer sum is ≤ the Dex's `totalInsurance` / `totalBuffer`, and its capital **plus locked margin** sum (`capVal`: `F_cap + F_lockedMm`, what Core's `totalCapital` tracks once margin locking is ported) is ≤ `totalCapital`. Each bucket is a value of the state's bytes (`InvB … fv`), so multi-field buckets need no new machinery. So a market's or portfolio's cash never exceeds its Dex total, and a Core debit of it is never refused for the total. This is the base of TRACE liveness. | Inv at genesis; `Reach` | **TRACE** (from any Inv state, partial registry; non-vacuity in NonVacuity.antt) |
| Insurance / buffer LP receipt is the owner's alone (owner rule F4/F5 SAFE, **receipt bytes**; Lean: per-handler signer requires only) | `ins-receipt-trace` (src/Receipts.antt; per step: ins-receipt-safe, STEP) | From **any** state `g`, along **any** trace to **any** later `d`: a live InsuranceModule receipt is byte-for-byte what it was at `g` (shares, queue, pool and owner binding) and has no fewer lamports, unless **some** instruction of the trace was an InsuranceModule instruction **on that receipt** (its account 0 or 1) signed by the owner the receipt records (`reachHas`). No other program, signer or third-party CPI can change it. Generic piece: svm-antt `watch-reach` (any preorder `R` that never lowers lamports, lifted over `Reach`). The value behind the receipt is `market-cash-trace` (below): the market's cash falls only by its auth's Core op 9 / 25. | pre-state facts at `g` (the receipt is live and funded); the `Reach` | **TRACE** (partial registry; non-vacuity `nv-rec-trace`) |
| **Queued exit is bounded by the request's snapshot** (owner rule F4/F5 SAFE; Lean: the named interleavings — others' deposits between request and settle, re-created market keys, same-slot bundling — have no theorem, #134/#200 S01) | `ins-queue-trace` (src/Queue.antt) | From **any** state `g` with a live receipt `r`, along **any** trace to **any** `d` (other users' deposits, withdrawals, NAV moves, market re-creation, third-party CPIs, any slots, **any position inside a transaction**): `r` is unchanged at `d`, or the **first** instruction that changed it was an InsuranceModule instruction on `r` signed by its owner, run while `r` was still as at `g` (`QFirst`). If that instruction is a delay-pool withdrawal of `r`, it is matured, burns at most the pending shares, and pays at most `capLimit` of the queue **snapshotted in `r` at `g`**. Generic piece: svm-antt `WatchR` now records each instruction with the state it ran on and its result, so the bound is stated per instruction, not per committed state. | pre-state facts at `g` (the receipt is live and funded); the `Reach` | **TRACE** (non-vacuity `nv-queue` on `reachG1`; `nv-queue-bound` computes the bound for the LP's withdrawal one transaction later) |

| Vault LP receipt is the owner's alone (owner rule F3 SAFE, **receipt bytes, and exactly what a settle does to them**; Lean: per-handler requires only) | `vault-receipt-trace` (src/Queue.antt; per step: vault-receipt-safe, STEP) | From **any** state `g`, along **any** trace to **any** `d`: a live PercolatorVault receipt `r` is byte-for-byte as at `g` with no fewer lamports, or the **first** instruction that changed it was a PercolatorVault instruction on `r`, run while `r` was still as at `g` (`VFirst`), that is either signed by the owner `r` records or the permissionless Op 9 settle. **That settle** (when its Core account is not the vault program itself, `key ix 10 ≢ ix.prog`) was matured against `g`'s queue, paid at most `g`'s snapshotted cap (for the NAV the scan returned) into a token account whose owner field is `r`'s owner, and cleared the queue. It also states what that settle **left in the receipt** (`settle-residual`): if shares remain, exactly `g`'s queued burn is gone and the owner and vault bindings are kept (so the theorem re-applies from the post-settle state); if none remain, the receipt is closed (tombstone magic); account 2 of that settle is the recorded owner (the rent destination; the lamports fact itself is not yet stated). | pre-state facts (the receipt is live and funded); the `Reach` | **TRACE** (partial registry; non-vacuity `nv-vrec-trace`; `nv-settle-first` computes the settle branch through the world at the `fx-pv-linked` state) |
| **Market bookkeeping: OI ≤ raw basis and notional ≤ MAX_MKT_NOTIONAL on each side, and both sides' OI equal while ACTIVE** (needed for F1 EXIT: a close's `oi − qty ≤ raw − red` require, and the sync's margin rows; Lean: the handler requires only) | `market-oi-trace` (src/MarketOi.antt) | From **any** state `g`, along **any** trace to **any** `d`: a funded Core market `r` keeps its owner program, size and magic, and if each side had OI ≤ raw basis and OI·mark ≤ 1e23 at `g`, each side still has (`MktO`). **No escapes.** The notional half: op 4's oiLimitExceeded row bounds max(OI)·newMark (`oracle-oir`), the open's bounds the new OI at the mark (`openv-oir`), every other write keeps the mark and only lowers OI (`oir-dn`); fixture `MargOvFx` shows a state outside it (`mov-out`) where a refresh overflows. Every chain step carries it (`SP.oiR`): the open and the close check it, the liquidation's wind-down close keeps it by `wd-room` (⌊rc·oi/r⌋ ≥ oi + rc − r, `floor-room`) and the ADL haircut by its own require (`adl-oir`); resolve, claims, refreshes, syncs, fees and the cash ops do not write it. With `red-room`, a close of qty ≤ cap never fails the `oi − qty ≤ raw − red` require. Leg raw ≤ market raw (the other half) is `leg-trace` (next row). | pre-state facts at `g` (Core owns `r`, it is market-sized, it is funded); the `Reach` | **TRACE** (non-vacuity `nv-market-oi`) |
| **Market-wide leg accounting: Σ legs' raw basis ≤ market raw per side; open legs ≤ activeLegs** (the market totals a close / ADL / wind-down debits are never short of what the legs hold; Lean at ef1d4c6 takes `L.rawBasis ≤ rawOf L M` as a premise of its forward lemmas, PromiseCoreKernelFwd.lean:517, :621) | `leg-exact-trace` (src/LegTrace.antt; equality, built on the ≤ trace) | From **any** state where `LegW` holds, along **any** trace (any programs, signers, slots, third-party CPIs, reaping): at every Core market M (Core-owned, sized, magic), for **any** duplicate-free set of Core portfolios, the raw basis of their long legs on M ≤ M's raw long (224), of their short legs ≤ raw short (232), and their open legs (side ≠ 0) ≤ activeLegs (288); for **covering** lists (every Core portfolio holding raw on M is in the list) the raw sums are **equal** to 224 / 232 (`leg-exact-trace`, src/LegRev.antt, the reverse direction through every op); every Core portfolio stays funded (`LamInv`, so no reap removes one); no flat slot holds raw basis, no open slot is empty (raw 0 → side 0: every credit adds positive raw — the open's close-cap require, the hand-off's `redOf` ≥ 1, the takeover's `rawClose` > 0), and every side byte is 0/1/2 (`Flat`); every market key fits 32 bytes (`KB`); every Core portfolio's header lock (offset 16) is the sum of its in-use slots' locks (`LockInv`, src/LockSum.antt: the settle, the sync and the liquidation fee move a slot's lock and the header lock together, an alloc opens a slot with lock 0, every free needs lock 0) — what the settle's `lockDeb ≤ tl` and the sync's `rel ≤ tl` requires rely on. **No escapes.** Per op: the close / open / hand-off / netted trade (`close-op2`, `open-op2`, `hand-op2`, `net-all`), op 23's legs (`match-w`), the liquidation's takeover or ADL / wind-down close (`liq-all`) net out per market (`Op2` / `Op1`: what the legs gain the total gains first, what the total loses the legs lose); refresh, claim, resolve, wind-down, oracle update and the cash ops move no counted field (`Same`); foreign code, token CPIs and the other programs' handlers keep every Core account's bytes (`ck-w`). No op creates a market or portfolio in the ported world, so every step makes none (`Back`); when a creation op is ported, `Back` becomes "a new market / portfolio enters zeroed". | `LegW` at `g` (the global invariant); the `Reach` | **TRACE** (non-vacuity `nv-leg-exact`: a long leg holding all of its market's raw long and its one open leg = activeLegs, along op 4 then op 10) |
| **Fronted debt is bounded: (tp + fronted)·D + kL·rawL + kS·rawS ≤ (rp + U)·D + Σ raw·entry while not RESOLVED** (Lean's FrontedDebtInv over the legs, S08; U = U0 + the history's uncovered op-12 / op-13 shortfalls + its u64 loss saturation) | `frontedDebtInv-unc-trace` (src/Showcase/DebtTrace.antt; non-vacuity: nv-fdi-unc in src/Showcase/DebtFx.antt) | From **any** state `g` with the bundle (LegW, r a funded Core market with OiR, the gated FDI at U), along **any** trace to **any** `d`: the bundle holds with allowance U + reachUnc + reachSat. Every Core op (23/10/11/12 raise U on their own market from their own pre-state; every other op, module CPI, foreign program and reap keeps it). Disclosed: op 13 is outside the world's dispatch; non-vacuity witness: a flat genesis through op 4 (nv-fdi-unc). Companion: every resolve runs with fronted ≤ the allowance (`resolve-fronted-trace`, src/Showcase/DebtTrace.antt; witness nv-resolve-fronted at the same genesis with INV-W, along a trace that runs no resolve). | **TRACE** |
| **Insurance / buffer LP can always exit** (owner rule F4/F5 EXIT; Lean S01/S02: forward existence LOST in #200) | `ins-exit-trace` (src/Exit.antt) | From **every reachable state**, i.e. after any transactions of any programs, signers and third-party callees, starting from a genesis satisfying INV-1/2/3. An LP whose own facts hold on the current state has a transaction it signs that **succeeds through the world** and pays **exactly** the module's payout into its destination. Core's and the token program's requires are **derived**, not assumed: payout ≤ market cash (module rule) ≤ Dex bucket total (INV-3) ≤ vaultBalance (INV-1) ≤ vault SPL balance (INV-2), and the vault's owner, size, authority and init come from INV-2. | Inv at genesis; `Reach`; `LpExit` (pinned record of the LP's pre-state facts, see below) | **TRACE** (liveness; partial registry) |
| **A flat portfolio's owner can always withdraw** (owner rules F1/F6 EXIT, after the positions are closed; Lean: `flat_cash_unconditional_exit` (PromiseCoreFlatExit) is a FULL exit at the abstract CoreWorld level; `withdraw_runs` (PromiseCoreFlatWithdrawFwd) is one compiled handler run, not a trace theorem) | `collateral-exit-trace` (src/CoreExit.antt) | From **every reachable state** (after any transactions of any programs, signers and third-party callees), a portfolio owner whose own facts hold on the current state (`CollExit`: the instruction, the portfolio flat, bound to the Dex and recording the signer as owner, free capital ≥ amount and initial margin after it, the quote mint, the destination) has a transaction they sign that **succeeds through the world** and pays **exactly** the amount into their destination. This pays a requested amount up to free capital, not the full entitlement (capital + locked margin + pending PnL): the margin fact (`CollExit.margin`) stays a premise until an invariant ties the header totals to the leg sums. Core's Dex requires (amount ≤ capital ≤ totalCapital ≤ vaultBalance) come from INV-3 and INV-1; the vault's token requires (owner, authority, size, mint, amount ≥ vaultBalance) come from INV-2. The ported leg loop (`legsFresh`) runs no checks on a flat portfolio, so the unported per-leg market check never runs. | `CollExit` (classified field by field in slop_check; IRREDUCIBLE: vault and destination not frozen); Inv at genesis; `Reach` | **TRACE** liveness (non-vacuity `nv-coll-exit`: a funded genesis with a user portfolio, withdrawing 40) |
| Insurance / buffer LP exit, forward success (owner rule F4/F5 EXIT; Lean `paying_withdraw` / `linked_withdraw` need mid-run `AtCore`/`CoreCaller`/`DebitInputs`, #228/#230) | `ins-withdraw-live` (src/Liveness.antt) | From **any** state, if the withdrawal's requires hold on it, the LP's signed transaction **succeeds through the world** (any third-party programs, any PDA classification) as a real `Step`. It pays **exactly** the module's payout into the destination token account. | pre-state requires: the module's, plus **Core's and SPL's**. Those last two amount to "the simulation succeeds", so this is **not yet** the owner's liveness. | STEP (forward success lifted to one `Step`) |

Together: **every token the Dex books (`V = C+I+R+Rew+B`) is in its vault, on every reachable state.**

`ins-withdraw-live` builds the transaction and its `Step` from:

* `withdraw-succeeds-any`: STEP success for any Core callee that acts as the ported Core on the CPI.
* `callee-W`: the world's callee is the ported Core on that CPI.
* `withdraw-eq`: a withdrawal depends on its callee only through that CPI.
* `ins-withdraw-frame`: Agave's writable frame, since every changed account is required writable.
* `withdraw-lam`: no lamports move, so the destination is not reaped.

`ins-exit-trace`'s premise `LpExit` is a record of facts on the current state, pinned by `slop_check`.

* **The LP's own:**
  * the instruction it builds (program, Core id, token program, opcode, slot, signers; the pool signs only as
    its own PDA);
  * its receipt's and pool's requires (`withdrawChecks`, `payChecks`, payout > 0);
  * its pool's binding: the market is a Core market of the Dex, and the market's auth is the pool;
  * the quote mint and Dex vault keys, the mint account, and its destination token account.
* **IRREDUCIBLE** (outside the LP's control, guarded by no deployed program):
  * `vaultState` and `dstState` (the Dex vault and the LP's destination are not frozen: the USDC freeze
    authority can freeze either). These are the only ones, and both come from the same freeze authority.

  An earlier `vaultMint` premise ("the vault holds the quote mint") was a model gap, not a real
  irreducible: `tokSafe` now pins `T_mint`, and INV-2 (`Backed`) carries "the vault's mint = the Dex's
  `quoteMint`" across every step, so the exit derives it.

`ins-withdraw-live` (below) is the STEP lemma it rests on.

**Non-vacuity** (`nv-exit`, all computed). The generated `fx-linked` state now conserves: `gen_abi.py` sets
`totalCapital` so that V = C + I. On it:

* INV-1/2/3 hold (`G-inv1/2/3`);
* every `LpExit` field holds for the LP's withdrawal (`G-lp`), including the irreducible one;
* `ins-exit-trace` applies and yields a `Step` that pays exactly `wPay` (`nv-exit` at `stG`). A fixture with another user's deposit before the exit is still to do.

**Earlier plan for TRACE liveness (done as above):** `Reach` + Inv + receipt-level facts ⊢ ∃ ix. The premises split three
ways:

* **Keep as the LP's facts:** the module's requires, the instruction shape, and the destination account.
* **Discharge from the `Ids` / `tokProgOk` facts:** the key distinctness premises.
* **Derive from the invariant:**
  * `amount ≤ vaultBalance` from INV-1;
  * `amount ≤` vault SPL, plus the vault's owner, size and authority, from INV-2;
  * a new pool clause: dex and market are Core's, `M_dex` matches, the market's auth is the pool key, and
    the pool key is an Ins PDA (this also gives `sigOk`);
  * a new clause: market cash ≤ the Dex bucket total.
* **Report as irreducible:** the token accounts' `T_state` (a freeze breaks the transfer requires; `tokSafe`
  does not pin it) and the mint's initialized/decimals fields (`SplSpec` says nothing about mints).

Non-vacuity: the `fx-linked-*` fixtures satisfy these requires at STEP level, but they run `coreProgram`
directly, not `world.run`. **To do:** a world-level fixture with a pool in the NonVacuity genesis.

**Irreducible premises reported (for the EXIT theorems still to come):**

* The vault Op 9 settle (`settle-succeeds-any`, STEP) also depends on the unported NAV scan (`VaultEnv.settleNav`) and on Core op 7's
  leg-freshness requires, now fully ported: the leg loop (`legsFresh`: refresh slot, lock and bankrupt mark of
  every open leg) and the per-leg live-market check (`verifyLegMktFresh` as `CoreLiq.legMktFresh`, against the
  trailing accounts; op 7 uses `Global.legMktC`). A flat portfolio passes with no requires.
* The quote mint's freeze authority (USDC has one) can freeze the Dex vault or a user's token account and
  block every exit. It is not on the owner's trust list.

`ins-receipt-safe` rests on these generic pieces:

* svm-antt `watch-step`: watches one account across any transaction. Either every instruction kept it, or
  some instruction satisfied `A`, and reaping cannot take a funded account.
* `core-others`: every ported Core op changes only Core- and token-owned accounts.
* `callee-own` / `callee-other`: module CPIs, to Core or to any third party, keep other programs' accounts.
* Per-op `touch-*` lemmas: an InsuranceModule op writes a live receipt only with its owner's signature.
  This holds for deposit, withdraw, request, cancel and close. A fresh all-zero receipt is not live.

Its non-vacuity is shown in `nv-rec`/`nv-rec-safe`: a live user receipt in the funded genesis, and the theorem
applied to the deposit step.

**FINDING (conservation line).** `V == SPL` is **not** a trace invariant, and Lean's five-bucket
conservation is Dex-local too. Anyone can SPL-transfer tokens **into** a Dex vault (a donation), which
gives `SPL > V` with nothing lost. The monitor's `conservation()` (`ok = V === SPL && SPL === sum`) would
then report FAIL. The invariant that holds over all sequences is `V == C+I+R+Rew+B ≤ SPL`, i.e. INV-1 + INV-2.

**Partial registry (why "from any Inv state, partial registry").** Core is ported for its cash ops:

* 6 DepositCollateral, 7 WithdrawCollateral;
* 8 DepositInsurance, 9 WithdrawInsurance;
* 24 DepositBuffer, 25 WithdrawBuffer.

So deposits credit a Dex and its vault (INV-1 `credit-keeps`; INV-2 `Credits` / `credit-move`), withdrawals
debit them (`Moves` / `debit-move`), and Ins Deposit now reaches Core op 8/24. Not modeled, so the theorems
say nothing about traces that use them:

* the other Core ops: InitDex/CreateMarket/InitPortfolio, trade, refresh/settle, liquidation, ADL, resolve
  and the rest, which are rejected in the model.
* Ins InitPool.
* Vault ops other than 5/6/9.
* Token-2022 transfers: Core's transfer CPI runs the classic model; INV-2 pins the vault to classic SPL.

Because InitDex/InitPool are not ported, the genesis state is any state that satisfies the invariant
(premise class (b)).

**Non-vacuity** (`src/NonVacuity.antt`, all computed):

* A concrete genesis with a funded Dex (V = I = 100), its market, a user token account and the vault
  satisfies both premises (`nv-inv1`, `nv-inv2`).
* A real one-transaction trace runs **through the world**: a user-signed Core op 8 deposit of 30
  (`nv-reach`, using `nv-run` and the Agave writable frame `nv-frame`).
* That trace moves the user's tokens to the vault and books them to the market, the Dex total and
  vaultBalance (`nv-moved`).
* Both TRACE theorems apply to it (`nv-trace-inv1/2`).
* Mutation check: a deposit of 60, more than the user holds, makes `nv-err`/`nv-run` fail.
* InsuranceModule ops through `world.run`, on the generated `fx-linked` state (Ins id 100, Core id 102):
  * an LP **Withdraw** succeeds and pays exactly `wPay` (`nv-ins-withdraw`). This exercises `coreCallee`,
    `sigOk`, Core op 9 through `coreRun`, and the token CPI; it is the owner-signed branch of
    `ins-receipt-safe` and the liveness witness.
  * the same withdrawal **without the owner's signature** is refused with `missingRequiredSignature`
    (`nv-ins-withdraw-unsigned`).
  * an Ins **Deposit** of 100 succeeds through the module's CPI into Core op 8, and the vault gains exactly
    100 (`nv-ins-deposit`). So the Deposit row is no longer vacuous.

**Third-party CPI callees are modeled, as leaves.** A CPI from Ins/Vault goes to Core when addressed to Core.
Otherwise it goes to **any** program `P.fc` (∀-quantified in `Params`), via svm-antt `foreignCallee`. **Not
modeled:** a third-party callee that itself calls back into a registry program (Ins → fake percProg → Core,
with the pool PDA's signature forwarded). `fChk` rejects any callee result that changes a registry-owned
account, so such nested paths are excluded from the traces, though Agave allows them. **The same holds for
Core op 23's matcher:** a matcher that CPIs into the InsuranceModule or the PercolatorVault (neither is on
the call stack) and runs one of their own-data ops with its own PDA's signature is excluded; "ANY
third-party matcher" means any matcher whose whole call tree leaves registry-owned accounts unchanged.
Its result stands only if the runtime's checks pass:

* Agave's signer rule: a program signs a CPI only with keys that signed its own instruction or with its
  own PDAs (`sigOk w me outer ss`; the module's instruction signers are threaded into `coreCallee`).
  Until 12-18 the model let a module sign with any key that was not another registry program's PDA. That
  over-approximation was sound for the safety rows but too weak for owner-signature promises. Two
  fixtures relied on it and now use PDAs: the pool in `P1` and the vault portfolio owner in `P3`.
* The Agave account rules and the SPL spec, at every account it was passed (`fChk`).

`foreign-callee-ok` proves such a callee obeys exactly what a top-level foreign instruction obeys, with the
CPI's signers. These traces are real: Lean `InitPool` (InsuranceModule.lean:436-473) accepts any
`percProg` that owns the given market and dex, and the CPI carries the pool PDA's signature.

**Slop audit (tools/slop_check.py, run on every TRACE row; exit 0).** The script also:

* Pins (sha256) the text of every trust-carrying declaration of the svm-antt trace model:
  `World`, `ForeignOk`, `SplSpec`, `tokSafe`, `authBy`, `Frame`, `Tx`, `Step`, `Reach`, `sigOk`, `fChk`,
  `foreignCallee`, and the rest. A change to what a foreign program, the SPL program, a signer, a
  transaction or a third-party callee may do fails the check until it is re-audited and re-pinned.
* Fails on any `axiom` / `postulate` or `?hole` in either repo.
* Fails on any TRACE row of this file that names a theorem not listed in `tools/promises.txt`.

* Every premise is (a) a pre-state fact at the trace's start or at the LP's own state, (b) the invariant
  at genesis, or (c) the trace premise `Reach`. Per-instruction facts (such as "this withdrawal
  succeeded") appear only inside conclusions (`QFirst`), never as premises. No mid-run or post-state
  premise, no "callee succeeds", no restated conclusion, no axioms or holes.
* The `∀` parameters are data, and the theorems hold for all of them:
  * `Ids`: the three program ids, with the checkable facts that Ins/Vault are not Core and none of
    them is a token program;
  * `Params`:
    * `env`: the vault NAV scan (any);
    * `isPda`/`pdaOf`: any PDA classification;
    * `fc`: any third-party CPI callee.
* STEP rows with a premise outside the allow-list:
  * The `Clean db` premise of the committed-frame STEP lemmas is a pre-state fact (class (a)).

## Core op 11 Trade, all modes (ported, in the world)

* **Model** (`src/CoreTrade.antt`): stages as for op 12. Mode 0 (open): allocs, both settles, the spread
  (clamped to imBps − mmBps of the mark, a UInt64-wrapping difference as in the source), OI / raw / notional
  limits, each side's trade fee to the market's rewards, the premium EWMA, OI / raw / ADL, credits + syncs,
  `requirePortfolioIm` on both. Mode 1 (bilateral close): settles, close caps and raw reductions, the market
  reduce, debits + syncs, the spread (unclamped for a signed close), the payer's IM check, frees. Modes 2/3
  (hand-off): the seller's leg passes to the buyer (OI untouched), the buyer pays the fee, IM on the buyer and
  on a seller who paid a spread. Mode 4 (netted): a close, then a hand-off of what is left, then an open of
  the rest, each sub-trade the same kernel.
* **Fixtures:** `tools/gen_trade.py` (a sequential port reusing gen_liq's kernels): open at mark / with spread, full close, partial wide close, LONG and SHORT hand-offs, a netted trade (close + hand-off + open); each also through `coreRun`.
* **Post** (`src/CoreTradePost.antt`): every successful trade is a chain of `SP` steps (settles, the market,
  credits / debits, syncs, fees, frees) and one `XP` transfer (the spread, from its payer); the two sides'
  owners signed. Folded into INV-1/2/3, receipts, capital (escape (a'')) and market cash / insurance (no
  escape: a trade keeps every market's insurance + fronted and buffer).

## Core op 23 TradeWithMatcher (ported, in the world)

* **Model** (`src/CoreMatch.antt`): the head (prefix accounts, the taker's owner signs, the LP's pinned
  `matcherCtx` = account 5 and nonzero, `matcherProg` executable and ≠ Core and the context's owner, the
  context ≥ 16 + 16k bytes), `prepMatcherOffersLoop`'s requires on the k ∈ [1, 8] markets (distinct accounts
  and market ids, owned / sized / magic, this Dex, modes 0 / 1 / 4 only, maxQty > 0), the request bytes
  exactly as `reqBuf` (32 + 48k; flags: stale / wind-down, ADL active, same-slot oracle; `imBps − mmBps`
  UInt64-wrapping; padding the handler does not write is 0), ONE zero-signer CPI (context writable; extraAcc
  and the LP portfolio read-only when an extraAcc is given), the header check (magic "MRET", status 0,
  seq = pre-CPI seq + 1 mod 2^64), and per leg `validateMatcherLeg` (0 < exec ≤ MAX_PRICE, 0 < fill ≤
  maxQty, the taker's limit by its buying direction) then the trade kernel of its mode (op 11's), the
  taker long when `takerIsLong ≠ 0`, the spread clamped unless a limit was given. The IM freshness list is
  the k markets then the trailing accounts from 6 + k. **SIMD-0460:** the matcher may shrink its context
  during the CPI, so the header and each leg's read are `loads` guards on the post-CPI state.
* **The matcher callee** (`perc.Global.matcherOf`): what the runtime runs for `matcherProg` with zero
  signers. Any non-deployed program is ANY third-party program (`P.fc`), its result standing only if the
  runtime's checks pass (the same `foreignCallee` as the modules' third-party CPIs). A deployed module runs
  its handler, and both fail on the request (`ins-req-fails`, `vault-req-fails`: tag 2 with 1 or 3 accounts; the
  InsuranceModule's Withdraw needs ≥ 10 accounts; the PercolatorVault model rejects op 2, and its source
  op 2 DepositVault needs ≥ 10 accounts too); Core itself is not re-entered (Agave refuses reentrancy).
  `matcher-facts`: a successful matcher CPI is a third-party step (`ForeignOk`, `SplSpec`) with no signers.
* **Fixtures:** `tools/gen_match.py` (sequential port; the fixture matchers quote mark + bump for maxQty,
  do nothing, or shrink their context): single open, open within a limit, limit missed (130), two-market
  cross (long one, short the other), clamped close (130), wide close (limit given), netted, the `noop.so`
  replay (131: stale seq), a shrunk context (fault), an LP that did not pin the context (131), netted with
  exec off the mark (no limit: the sub-close is clamped, 130; with a limit: wide, as `tradeNettedCore`
  passes `allowWideClose` to its close and the hand-offs always clamp), `takerIsLong = 5`, an extraAcc
  (a 3-account CPI); the successes also through `coreRun`. Through the WORLD (`nv-match-post`): the
  single open succeeds via `matcherOf` with the fixture matcher as `P.fc` (the runtime's checks pass), so
  `MPost (matcherOf I P)` is inhabited, and the LP carries the escape `Op23L` (`nv-op23-lp`).
* **Post** (`src/CoreMatchPost.antt`, `MPost`): the head's facts, the CPI (`kinds-cpi`: it cannot change a
  Core account's owner or bytes), then the legs' trade chain (`legs-seg`, op 11's segments with the escape
  `MCE`: a portfolio step lowers only the taker, whose owner signed, or the LP, whose pinned context is
  account 5). Folded into INV-1/2/3 (the CPI through `matcher-facts`), receipts (a receipt is
  registry-owned: `ForeignOk.others`), capital (escapes (a'') taker and (a''') LP), market cash /
  insurance (no market escape). Op 23 under a module CPI stands as is (`match-invoke`).
* **Not yet:** a concrete matcher (the OracleAmm), so no liveness through op 23; F1 EXIT (a) needs it.

## Core op 12 Liquidate (ported, in the world)

* **Model** (`src/CoreLiq.antt`): a chain of stages, each a `step` on the state the previous left.
  * the victim leg's settle (`settleAndRefreshLeg`; bankruptcy allowed in mode 0: the shortfall is charged
    to the market's buffer, which moves an ACTIVE market whose buffer empties to WINDDOWN);
  * freshness of every open victim leg (`verifyLegMktFresh`, now ported concretely as `freshAt`), the
    health test, and the fee;
  * mode 1: takeover into the liquidator's portfolio (`requirePortfolioIm` after the credit);
  * mode 0: proportional OI reduction with derived ADL, or the single-side wind-down close;
  * the victim's debit, re-sync and free;
  * the fee's vault-PDA-signed TransferChecked. The handler makes it mid-way; the model makes it last. It
    writes only the two token accounts, which no later stage reads, and a failure reverts everything.
* **Fixtures:** 48 (`tools/gen_liq.py`, a sequential port of the Lean handler and the SPL transfer), 7 of
  them through `coreRun`: LONG takeover full / partial, LONG bankrupt ADL, bankrupt wind-down, below-ADL-floor
  close, SHORT takeover, SHORT bankrupt ADL, healthy refused. Not yet: a victim with a second open leg checked
  against a trailing market.
* **Post** (`src/CoreLiqPost.antt`): every successful run is a `CoreStage.Chain` of `CoreOwn.SP` steps on
  the Dex, the market and one portfolio each, then the transfer. `SP` is the same generic step record the
  refresh and claim produce, so INV-1/3, receipts, capital and market cash fold over the chain with the
  lemmas already proved for `SP`.
* **INV-2:** `MovesG` (a debit whose two halves happen in different steps): the chain lowers the Dex's
  vaultBalance by the fee; the transfer then moves exactly the fee out of the vault.
* **Source facts reported to the lead:** op 12 requires ACTIVE and a fresh oracle on entry; mode 0 is
  bankruptcy-only (`mode == 1 || shortfall > 0`); on a WINDDOWN market legs leave only by a counterparty's
  close (tradeCore mode 1/2/3) or op 13 for dead legs.
* **Op 13 (ClearDeadLeg) is in the world's dispatch** (`perc.CoreAll.ownRun`, success = `CPost13`), and every
  TRACE row in this file covers it. Before commit db6fe7d it was not dispatched, and those rows held only for
  traces without op 13.

## Core's own-data ops: op 10 RefreshLeg, op 17 ClaimResolved, op 16 ResolveMarket, op 14 StartWindDown (ported, in the world)

`src/CoreRefresh.antt` ports `handleRefreshLeg` with `settleAndRefreshLeg` (allowBankrupt = false),
`settleFirewallLoss`, `creditMarketFromLoser`, `realizeWinnerPnl` (from realizedPool, then fronting from
insurance up to `maxFrontBps`), `syncLegMargins` with the ADL-floored margin kernels, the lock rebalance
and `freeLegIfEmpty`, and the bankrupt probe (`optFlag 2`). It is a final-values model in three stages, with
the requires listed in Lean's execution order.

* **Validation:** 12 fixtures in `RefreshFx.antt`. Their expected post bytes come from
  `tools/gen_refresh.py`, which follows the Lean handler with sequential writes, independently of the model.
* **Conservation, proved from the requires alone** (`settle-sums`, `realize-sums`, `sync-sums`, `RFacts`):
  * C+I+R on the Dex is kept;
  * the portfolio's capital + header lock and the Dex's totalCapital move together;
  * insurance + fronted is kept, and insurance moves as the Dex's totalInsurance does;
  * every written total fits its field.
* **In the world:** `coreRun` = op 10 ⊎ the cash ops. Every TRACE row re-proves with refresh included:
  * INV-1, INV-2 (`refresh-move`) and INV-3 (`refresh-inv3`);
  * the receipt watches;
  * `capital-trace` and `market-cash-trace`, both restated as above;
  * the exits.
* **Non-vacuity in the world:** `R-step` is a refresh transaction through the world from the `RefreshFx`
  gain state, with the runtime frame.
* **Op 17 ClaimResolved** (`src/CoreClaim.antt`): pays the flat leg's posPnl at the resolution ratio
  from realizedPool into capital, then `sweepResolvedDust`. The sweep sends dust to insurance or rewards,
  writes off fronted, and moves orphan insurance and buffer to rewards or insurance.
  * 6 fixtures from `tools/gen_claim.py`.
  * Conservation over all five Dex totals (`claim-sum5`), capital (`claim-cap`), and insurance and buffer
    (`claim-ins`).
* **Op 16 ResolveMarket / op 14 StartWindDown** (`src/CoreLife.antt`): wind-down writes only the status byte
  (stale oracle); resolve sets the resolution ratio, writes off fronted and runs the same sweep (`sweepV`,
  conservation `sweep-sums`). 7 fixtures from `tools/gen_life.py`, 2 through `coreRun`.
  `MPost` / `SPost` record what they did; `CoreOwn.Own = OPost ⊎ MPost ⊎ SPost`.
* **One record for portfolio ops (`CoreOwn.OPost`):**
  * `coreRun` = own-data ops ⊎ cash ops.
  * INV-1/2/3 and the receipt watches are proved once from `OPost` (`own-keeps`, `own-move`, `own-inv3`).
  * Op-specific facts stay in the record: only a refresh may lower a portfolio (`dnOp`); only a claim may
    lower a market's insurance + fronted or buffer (`mkt`).
* **Still to do:**
  * the k-index bound on a refresh's loss in F1 SAFE;
  * a fixture whose expected bytes come from the CLI (`unsettledPnl`).

## Owner acceptance checklist: F1–F6 × {EXIT, SAFE}

This is the owner's bar: from every reachable state, (EXIT) a sequence of transactions we sign returns
our exact entitlement, and (SAFE) nobody else extracts value except by protocol rules. LVR, oracle and
keeper assumptions are excluded.

| position | EXIT | SAFE |
|---|---|---|
| F1 cross portfolio (long BTC + short ETH vs AMM) | partial (target: proved modulo **AMM-QUOTE**, a TEMPORARY premise until the OracleAmm port; slop_check category `TEMP AMM-QUOTE`): `collateral-exit-trace` (TRACE) once flat; refresh, trade (all modes), op 23 against any matcher, liquidation, wind-down / resolve / claim ported; the closing path's liveness (the OracleAmm port, then path (a)) still to do | **partial**: `capital-trace` (TRACE; capital + lock falls only by the owner's op 7, signed takeover or signed trade (op 11, or op 23 as taker), an op 23 as an LP that pinned that matcher, or a refresh / liquidation of it, over ops 6/7/8/9/10/11/12/14/16/17/23/24/25; the liquidation escape carries its health and fee bounds) |
| F2 canary | not started | not started |
| F3 vault LP shares | partial: `settle-succeeds-any` (STEP, handler level; NAV scan and freshness named unported) | partial: `vault-receipt-trace` (TRACE; receipt bytes, and exactly what a settle does: burn = queued shares, bindings kept or closed to the owner); vault share ledger vs NAV not stated |
| F4 insurance receipts | **`ins-exit-trace`** (TRACE liveness; irreducible: vault/destination freeze) | partial: `ins-receipt-trace`, `ins-queue-trace` (receipt bytes, queue bound), `market-cash-trace` (the market's cash falls only by its auth's op 9/25). Still to compose: an Ins-PDA auth drains cash only through a withdrawal of some receipt, so each LP's share is preserved |
| F5 buffer receipts | **`ins-exit-trace`** (same theorem, buffer kind) | partial: as F4 |
| F6 liquidator collateral | partial: `collateral-exit-trace` (TRACE) for a flat liquidator portfolio; liquidation ported (op 12, both modes), the exit after a takeover still needs the trade close | partial: `capital-trace` covers its portfolio over the ported ops; a takeover into it needs its owner's signature |

## F1 EXIT (a): what Core requires of a voluntary close (in progress)

Path (a) for the cross portfolio is ONE transaction we sign: op 10 on our legs and the AMM's, one op 23 per leg (the
OracleAmm takes k = 1; a reducing fill, mode 1, priced off mark/feed with `reduceSpreadBps`, size capped at the AMM's
inventory), then op 7. What discharges each of `tradeClose`'s requires (src/CloseFwd.antt, src/LegUse.antt):

**Composed (src/CloseRun.antt):** `close-run` — from `CloseAt` (facts observable at the state the close starts from:
kinds, legs found / keyed / open on their sides, pointwise bounds `PB` and pair facts `PB2` (from the invariants by
`pb-of` / `pb2-of`), no shortfall once settled, every Core portfolio's margin bookkeeping `MO` (a TRACE invariant, `MargTrace.marg-trace`; `marg-room` gives each header 2^60 of room), lock bookkeeping, OI / notional,
activeLegs ≥ 2, qty within both close caps, `ResCap`), `tradeClose`'s steps 1-7 (both refreshes, the reduce, both
debits and syncs) all pass. `close-at-mark`: a close at the mark (no spread, no IM row) succeeds outright. Non-vacuity:
`CloseRunFx` (the generated close fixture satisfies every `CloseAt` fact; `crx-mark`). **Off the mark**
(`close-off-mark`, every AMM fill): from `CloseAt` and `SpreadAt` the whole close succeeds. `SpreadAt` names the
premises: at the starting state the quote band (AMM-QUOTE: |exec − mark| within Core's clamp when clamped, ≤ mark when
wide) and mmBps ≤ imBps under the clamp (config); at the settled state `closeD7` (Core's own steps 1-7 from d0, an
explicit function of d0) the payer funds the spread and the payee has room (SPREAD), and the payer's IM row (IM-GATE).
The clamp's overflow row and the spread's mulDiv row are derived (`spread-ok`: mark < 2^64, slip ≤ 10000, qty·|exec −
mark| ≤ OI·mark ≤ 1e23). Non-vacuity: `crxo-close` (the fixture's full close filled 1% above the mark). **Op 23**
(`MatchClose.match-close`): a one-leg op 23 whose leg is a close runs the header checks, the matcher CPI, the returned
header and leg checks, then `tradeClose` on the leg's TradeArgs; from those checks (the LP's reply: AMM-QUOTE) and
`CloseAt` / `SpreadAt` at the post-CPI state, the instruction succeeds. Non-vacuity: `MatchCloseFx.mcx-close` (the
generated `CloseWide` op 23: the fixture matcher quotes mark + 3.0, wide; spread 9.0 paid by the LP; only the context
moved in the CPI, `mcx-frame`). **One op-23 close is a world step** (`ExitTrace.exit-a-trace`, off
tools/promises.txt until F1 EXIT (a) is complete): from ANY state reachable from a genesis with INV-1, INV-3, INV-W and
`MargW`, our one-leg op-23 close of a whole leg is a step of the world, and the fully closed leg's raw basis is 0 in
the step's post-state (`close-rawA` / `close-rawB`: the snap takes the whole leg and no auto-clear changes that; the
spread and frees keep it; a reaped account reads 0). Not proved: the op 10s / op 7 of the exit transaction, the second
leg of the cross and the top-up route. Premises:
`CloseObs` (what we observe about the two legs), AMM-QUOTE (the LP's matcher replies with its header, fill and price,
touching only its context) and `SpreadAt`. Everything else (`CloseInv`: PB / PB2, MO, locks, OI ≤ raw, config,
activeLegs ≥ 2, residual rows) is derived from the trace invariants, carried across the matcher CPI (`ck-foreign`:
it keeps Core's accounts); the step's `Frame` from `match-close-frame` (the close writes only D, M, A, B:
`close-frame`). `CloseObs` is now stated at the PRE-state and carried across the CPI (`closeobs-tr`: the matcher moves only its
context, which `head-nd` shows is none of the Dex, market or portfolios). Open (why it is not a TRACE promise yet):
AMM-QUOTE is stated about the CPI's result and `SpreadAt`'s
pay / room / IM at the settled state (Core's own rows mid-instruction, not the approved pre-state premise "equity ≥ IM
left + spread"); slop_check refuses such premises. Also open: the full exit transaction, a world-level fixture.

| require | discharged by | status |
|---|---|---|
| qty > 0, status ∈ {active, wind-down}, both legs found / keyed / on their sides (`closePre`) | our leg: ours; the LP's opposite leg: AMM-QUOTE | premise |
| the settles' rows: `burned ≤ tp`, `lockDeb ≤ tl`, `bc ≤ B`, `capDeb ≤ C`, ins / I / rp / R + repay < 2^64 | `settle-core` from the pointwise bounds `PB` (`pb-of`: INV-W `LS` and `BR`, INV-3 buckets, `LockInv` (in `leg-trace`), `dex-sum` (INV-1)) | **proved** (STEP, from invariants) |
| the settle's `sf = 0` (no bankruptcy in op 10 / op 11 / op 23) | our leg not bankrupt once settled: ours; the LP's: AMM-QUOTE. Inside a close the second leg's shortfall is the one at the pre-state (`sf-eq`: A's refresh leaves B and the K indices) | premise (pre-state) |
| the second refresh inside a close (B after A) | `second-refresh` (src/CloseRun.antt): B's pointwise bounds carried across A's refresh (`pb-sp`), pair facts `PB2` from LS / Inv3 for [A, B] (`pb2-of`) | **proved** (STEP, from pre-state facts) |
| the sync's `effQOk`, `rel ≤ tl`, `cap + rel`, `tl + topUp` < 2^64 | `sync-pass` / `effq-pass`: leg raw ≤ market raw (`leg-trace`), `LockInv` (`settle-lock-le`), INV-3 + realize sums | **proved** (STEP); `refresh-pass` composes settle + realize + sync for one leg |
| the sync's `margOk` (MM / IM) and `tMm` / `tIm` < 2^64 | per leg: eff ≤ OI and OI·mark ≤ 1e23 (`market-oi-trace`) keep `mreq` ≤ 1e17 (`marg-pass`); totals: each leg's new margin ≤ 2^60 (`marg-le`, with minMm ≤ 1e17: **upstream init only requires minMm > 0**, so this is a config premise), so a header total with 2^60 of room fits (`tot-pass`; the room from `MO`, kept by `marg-trace`: header ≤ Σ in-use slot margins, flat slots 0, each slot ≤ 2^60). Fixture `MargOvFx`: outside the notional invariant a refresh overflows. | per-leg **proved**; totals from the TEMP premise HDR-ROOM (`Room`, observable at the pre-state), to be discharged by a margin-sum invariant (header ≤ Σ in-use slot margins; flat slots 0 at op boundaries, as every debit is followed by its sync) |
| reduce: `redOk` both sides, `reduceCs` on the APPLIED reductions (incl. 5803a0d's new leg raw ≤ side raw row and the final OI ≤ raw row after an auto-clear) | `reduce-pass`: qty within both close caps, OI ≤ raw (`market-oi-trace`), leg raw ≤ market raw (`leg-trace`, `leg-le-raw`); the pre-sweep `oi − qty ≤ raw − red` (upstream's hInv) is **derived** from OI ≤ raw at the op boundary and qty ≤ cap (`red-room`), where upstream's `bilateralReduceCore_full_close_fwd` (5803a0d) takes it as a premise; the post-sweep OI ≤ raw after a 0-cap auto-clear is proved in both (`clr-facts` via `cap0-room` / `dust-room`; upstream `sweep_preserves_oi_le_raw`) | **proved** (STEP) |
| `capCs` (5803a0d residual close caps: a 0-cap residual refused only while both legs keep raw) | `ResCap`; for a FULL close of either leg it holds outright (`rescap-full`, `rc-fullA` / `rc-fullB`): no full close is refused for dust | **proved** for full closes; premise for partial ones |
| debits: activeLegs ≥ 1 when a leg empties | `two-open` (two distinct open legs ⇒ activeLegs ≥ 2, from `leg-trace`), `debit-pass` | **proved** (STEP) |
| spread: the payer's capital ≥ spread; the payee's capital + spread < 2^64 | `SpreadAt.pay` / `.room` at the settled state `closeD7`; the clamp rows (`mdOk` mark·slip, diff ≤ band) from AMM-QUOTE + mm ≤ im; `mdcOk` qty·diff derived (`spread-ok`) | **assumed** at the settled state `closeD7` (`SpreadAt.pay` / `.room`: Core's own rows, a mid-instruction state, not the approved pre-state premise); only the clamp-overflow and mulDiv rows are derived |
| the payer's IM when exec ≠ mark (`imCs`: every leg fresh, capital + lock ≥ totalIm after the reduce) | fixtures `CloseBelowIm` 107 / `CloseAllBelowIm` ok (one market); **cross portfolio** (`CrossFx`, tools/gen_cross.py, model = Python port on all six): equity between MM and IM, a full close 1% off the mark passes only if equity ≥ the IM left + the spread: big leg first ok, small leg first 107, boundary pair `CrossSmallFirst` / `CrossSmallEdge`; **equal legs: refused in both orders** (`CrossEqualLong` / `CrossEqualShort` 107, `CrossEqualEdge` ok). So F1 EXIT (a) at max risk needs outside funds (a top-up) or a fill at the mark when no order has equity ≥ IM left + spread. In `close-off-mark` the row is `SpreadAt.im` (`imRow`, Core's own check at the post-spread state) | named premise IM-GATE "equity ≥ IM left + spread for some leg order, else a top-up" |

**Proved (src/CoreRed.antt, src/MarketOi.antt):** `market-oi-trace` (OI ≤ raw on each side, TRACE, no escapes) and `red-room` — reducing any `qty ≤ cap` of a leg keeps OI ≤ raw on its side
(`oi − qty ≤ raw − red`, via `floor-room` / `ceil-room`), so that require of `bilateralReduceCore` never
blocks a close once OI ≤ raw holds.

**FINDING (liveness, reported 12-19): a close can be refused by the counterparty's dust.**
`bilateralReduceCore` (Kernels.lean:925-927, `requirePosRemEff = true` from mode 1 at :1048) requires each
side's nonzero remainder to have `legCloseCap > 0`. After an ADL (oi < raw) the counterparty's reduction is
a ceiling and its close cap a floor, so its remainder can have raw > 0 and cap 0: long side oi 4 raw 4, the
taker long raw 1 (full close qty 1); short side oi 4 raw 6, the LP short raw 3 → the LP keeps raw 1 on oi 3
raw 4, cap ⌊3/4⌋ = 0 → 103. Reproduced by the sequential Python port of the source (tools/gen_trade.py
`core`), not a run of the deployed program. A two-sided search (values < 14; the taker can close, the LP
can absorb the taker's size; stuck = no sequence of mode-1 quantities gets the taker flat) finds 233 stuck
states and none where the LP holds its whole side: it needs an ADL'd LP side with another holder on it.
Op 23 offers only modes 0/1/4, so the taker cannot hand off instead. F1 EXIT (a) must
carry "the AMM's remainder keeps a positive close cap" until this is fixed upstream.
**Fixed upstream in 5803a0d (#237) and followed here:** the model's `tradeClose` now auto-clears the counterparty's
0-cap residual when the other leg closes in full (`redClr`, Op 13's ACTIVE accounting) and refuses 0-cap dust only on
partial closes (`capCs`); the Python port follows it (tools/gen_trade.py), and fixtures `CloseAutoClear` (exactly the
case above: oiShort 3, rawShort 3, the LP leg flat and freed) and `CloseDustRefused` (103) check the model against
it. F1 EXIT (a) closes our legs in full, so it carries no dust premise (`rc-fullA` / `rc-fullB`).

The market-aggregate column needs new TRACE invariants (per market and side: the open legs' raw basis sums
to the market's, OI ≤ raw, activeLegs = the number of open legs), or premises listed as not derived.

## Ledger coverage (#200: 546 WEAKER rows at percolator-lean `8d2d566`)

`proof-ledger/replacements.tsv` WEAKER rows by story, and what the AnTT TRACE theorems address (model level,
partial registry; "partly" means the AnTT statement covers part of the LOST list, never the compiled level):

| story (WEAKER rows) | LOST items the AnTT port addresses | AnTT theorem(s) | status |
|---|---|---|---|
| S07 exact Core rules / PnL solvency / market sums (18) | market sums: every Dex total bounds any set of its markets' / portfolios' cash; five-bucket conservation over traces | `buckets-trace` (INV-3), `dex-conservation-trace` (INV-1) | partly (cash buckets only; PnL/trade not ported) |
| S10 flat exit / genesis / owner NI / multi-DEX (20) | multi-DEX: per-Dex conservation and backing with distinct vaults; owner non-interference for LP receipts and for portfolio capital (ported Core ops) | INV-1, `backing-trace` (INV-2), the receipt SAFE theorems, `capital-trace` | partly |
| S12 Token-2022 (68) | — | — | NOT PORTED (classic SPL only; INV-2 pins the vault to classic) |
| S04, S05, S06, S08, S09, S11, S13–S16 | — | — | NOT PORTED (trade, liquidation, buffer charges, resolve/claim, wind-down, oracle, governance/incentives/rewards, matchers, ELF) |

