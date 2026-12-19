# HANDOFF: F1 EXIT (a), from antt-port to antt-show

This is an experimental port and has not been audited. The state below is at the commit that adds this file. `--no-cache` admits every declaration with none rejected, and slop_check reports 0.

## What is proved (STEP lemmas; none lifted to TRACE / the world yet)

### src/CloseFwd.antt: one leg's refresh and the close's arithmetic requires

- **`PB`** is the pointwise bounds record. It holds:
  - posPnl ≤ the market's totalPosPnl;
  - the slot's lock ≤ the header lock;
  - capital + lock ≤ C;
  - ins ≤ I, buf ≤ B, rp ≤ R;
  - the five Dex totals sum to < 2^64;
  - leg raw ≤ market raw for its side;
  - OI·mark ≤ 1e23 for its side;
  - maxFrontBps, MM bps and IM bps ≤ 10000;
  - minMm ≤ 1e17.
- **`pb-of`** builds `PB` at an op boundary from the invariants: INV-W `LS` / `BR`, INV-3, INV-1 (`dex-sum`), `LockInv`, `leg-trace`, `OiR` (`market-oi-trace`), and the config facts.
- The per-stage requires lemmas:
  - **`settle-core`** (the settle) and its op-boundary wrapper `settle-pass`;
  - **`settle-after`** and **`realize-pass`** (the realize);
  - **`sync-pass`** together with `effq-pass`, `effq-le`, `marg-pass` (each leg's MM/IM rows from the notional) and `tot-pass` (the header totals given `RoomS`);
  - **`refresh-core`**, which proves the whole refresh from `PB` + no shortfall + `Room`;
  - **`refresh-pass`**, the op-boundary wrapper for `refresh-core`;
  - **`reduce-pass`**: the bilateral reduce, given the residual close-cap rows `ResCap` (the old #236 rule);
  - **`debit-pass`** and **`sync-step-pass`**.
- `marg-le`: each leg's new margin ≤ `BND` = 2^60.
- `Room` / `RoomS`: the header has room for that margin.

### src/CloseRun.antt: composing the close

- `pb-sp`, `sar-mq`, `sf-eq` and `pair-cap-sp` carry B's bounds across A's refresh.
- **`PB2`** (with `pb2-of`) is the pair facts: from LS / Inv3 over the list [A, B].
- **`second-refresh`**: B's refresh after A's, from facts at the pre-state.
- **`debit-sync-pass`** and **`close-mid`** (steps 3-7).
- **`CloseAt`** is the record of facts a close needs; all of them can be checked at the starting state.
- **`close-run`**: `tradeClose` steps 1-7 pass and reduce to `closeRest`.
- **`close-at-mark`**: a close at the mark succeeds outright.
- Non-vacuity: `CloseRunFx` (all of `CloseAt` on the generated close fixture, plus `crx-mark`) and `RefreshPassFx`.

### `market-oi-trace` (TRACE)

`OiR` now also carries OI·mark ≤ 1e23 on each side:
- op 4's oiLimitExceeded row bounds the new mark (`oracle-oir`);
- the open bounds the new OI (`openv-oir`);
- every other write lowers OI at a fixed mark (`oir-dn`).

Fixture `MargOvFx` (`mov-out`) shows a refresh overflowing outside this invariant. The margin-overflow candidate was retracted: op 4 refuses to reach that state.

### src/MargSum.antt: step lemmas only, not threaded

- **`SumAt`**: the header MM/IM totals are ≤ the sums of the in-use slots' margins (`ssumS` at offsets 72 / 80).
- **`FlatAt` / `FlatEx`**: an in-use flat slot has margins 0. `FlatEx` exempts the slot that was just debited.
- **`MargAt`** = `SumAt` × `FlatAt`.
- Step lemmas: `sar-margat`, `debit-sync-margat`, `sync-margat`, `credit-margat`, `alloc-margat`, `free-margat`, and the miss / confined lemmas.

## Temporary premises

- **HDR-ROOM**: DONE (discharged). `MargTrace.marg-trace` (TRACE) keeps `MargW` = `LegW` × `AllMkt` × `MO` over every
  step of the world (Core ops incl. op 12 takeover / ADL and op 23, module CPIs into Core, third-party CPIs, reaps).
  `MO`: every Core portfolio's header MM / IM ≤ the sums of its in-use slots' margins, flat slots 0, each slot ≤ 2^60;
  `marg-room` turns that into `Room`. `CloseAt` now takes `mo : MO core d0` (an invariant) instead of `roomA` / `roomB`.
  `AllMkt` (every Core market's `OiR` + `MarketCfg`) is a genesis premise of the trace theorem. Non-vacuity: `MargFx`
  (`nv-marg-trace`: MargW at the end of the op-23 open, legs open on both sides); `CloseRunFx.crx-mo`.
- **Config premises** (done: `MarketOi.MarketCfg` genesis clause: `MktO` now carries
  `CfgEq`, `SP.keep` the four fields), as listed in `PB`. Put them in ONE genesis clause `MarketCfg` (maxFrontBps ≤ 10000, MM/IM bps ≤ 10000, minMm ≤ 1e17, the OI cap), plus a frame lemma that no ported op writes those fields.
  - Upstream init only requires minMm > 0.

## Next (in order)

1. ~~MarginSum + FlatM~~ DONE (`marg-trace`, see HDR-ROOM above).
2. ~~The spread rows and IM row for exec ≠ mark~~ DONE: `CloseRun.close-off-mark` with `SpreadAt` (AMM-QUOTE band + mm ≤ im at d0; SPREAD / IM-GATE at `closeD7`); non-vacuity `crxo-close`. Open: derive the payee's room from INV-3.
   - Payee overflow follows from `pair-cap-sp`.
   - For a full close, the payer's capital at d7 is ≥ cap + lock_j − capDeb at d0.
   - Under the clamp, the slip needs mmBps ≤ imBps (a config fact).
   - Core's `execPriceClamp` belongs inside AMM-QUOTE.
3. ~~Lift to op 23~~ DONE (`MatchClose.match-close`, non-vacuity `MatchCloseFx.mcx-close`); open: CloseAt transport from the pre-CPI state. Partial: `ExitTrace.exit-a-trace` shows ONE op-23 close is a world step (CloseInv from the trace invariants via `CloseInv.closeat-of`), with CloseObs / AMM-QUOTE at the post-CPI state and SPREAD / IM-GATE at the settled state. Not F1 EXIT (a) yet: no flat-after clause, no full exit tx (op 10s, op 23 per leg, op 7), no top-up route, mid-state premises (STEP in promises.txt).
   - Do NOT pass `CloseAt` as a premise. Itemize it, with TEMP premises at top level.
   - Consider sequencing the exit as single-instruction transactions in one slot (op 10, op 10, op 23, op 7) so that every intermediate state is a `Reach` state.
4. Port OracleAmmQuote, which discharges AMM-QUOTE.

## Decisions (team-lead)

- **Follow upstream 5803a0d.** ABI is unchanged. **Done:** `redClr` / `capCs` in `tradeClose`, fixtures
  `CloseAutoClear` / `CloseDustRefused`, hInv (pre-sweep) derived by `red-room`, the post-sweep row by `clr-facts`
  (upstream proves that one too: `sweep_preserves_oi_le_raw`), `rc-fullA` /
  `rc-fullB` discharge `ResCap` for full closes.
  - #236: reduceCs checks both residual close caps only when both legs keep raw.
  - #237: a 0-cap survivor is auto-cleared with Op 13 ACTIVE accounting.
  - New require: side raw ≥ leg raw (103).
  - Then drop `ResCap` from `reduce-pass` and DERIVE hInv (oi − qty ≤ raw − red), which upstream only assumes. That is a SHOWDOWN win.
- **Op 13 is in the world** (done: `CPost13`, every TRACE theorem carries it; ADL-made 0-cap legs, #192, can leave by it).
  - Dispatch split hoisted (done): `Global.CoreEqG` / `run-eq` / `invoke-eq` is the one case analysis; `run-split`,
    `invoke-run-split`, LegTrace's `run-splitL` / `invoke-splitL`, PnlTrace's `run-splitW` / `invoke-splitW` and
    DebtTrace's `run-splitF` are maps of it (`eq-own`, `eqL`, `eqW`). A new op is one case there plus its maps.
- **Lift the "no third-party CPI into Core" restriction** in Global/world.

## IM gate

- Fixtures `CloseBelowIm` (refused, 107) and `CloseAllBelowIm` (passes) exist, single-leg.
- The two-market cross fixture is built (`CrossFx`, tools/gen_cross.py; model = Python port): big-leg-first passes,
  small-leg-first 107 with its boundary pair, and equal legs between MM and IM are refused in BOTH orders. So F1 carries
  the named premise "equity ≥ IM left + spread for some leg order, else a top-up (outside funds)". Not filed upstream:
  the IM gate on a spread-paying reduce is the protocol's rule, not a defect.
- If a top-up works, F1 carries "needs outside funds" as a named premise.

## #236 counts (one enumeration)

| rule | full close refused | sequence stuck |
|---|---|---|
| old (pinned bec5e1c) | 5,991 | 3,347 |
| new (ef1d4c6+) | 0 | 0 |

An earlier figure of 233 came from a different filter.
