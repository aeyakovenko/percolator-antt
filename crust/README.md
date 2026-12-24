# Percolator in Crust

**Start here:** `python3 crust/evidence_check.py` runs the whole cross-check locally and prints one report: what is
proved, what was executed, and what neither settles. Rules are in [evidence/SPEC.md](evidence/SPEC.md),
each with the exact Lean statement that its proof has to match. `python3 crust/test_evidence_check.py` breaks rules,
proofs and the model on purpose and expects each one to be refused.

**Benchmark:** [benchmarks/withdrawal](benchmarks/withdrawal/README.md) runs one withdrawal rule in Crust and in Lean on 4,000 cases.

This branch ports the Percolator AnTT model into Crust in slices. The existing
AnTT and ABI fixtures remain the reference and are not removed.

## Implemented: Vault Op 9 accounting with a remaining position

The Crust source computes maturity and lockup guards, capped payout using wide
arithmetic, saturating accrual, share burns and queue clearing. The Python
adapter only decodes/encodes fixture bytes and compares both Crust execution
paths against the recorded bytes. It does not send CPI or modify accounts.

From a separate Crust checkout, pin the compiler to
`d435a917441abc7323a6ace64787cc5f73b56006`. Then, from this branch:

```sh
python3 crust/replay_op9.py --crust-home /path/to/pinned/Crust > receipt.json
```

The compiler at that revision is under Apache License 2.0. The receipts were first
recorded at `2345bcda58620082a3b9cd96cdd43a7cbfd4ac36`. Every model lane gives the same
results at both revisions; only the recorded revision changed.

The receipt records interpreter vs generated Python agreement, 2,051 arithmetic
cases, five out-of-scope refusals and a saturating-accrual case. On the shared
fixture both post-state byte arrays match; 2,500 shares burn, payout is 1,800,
and the expected Core Op 7 instruction payload matches. The replay's compiler
pin is enforced by default, and developer runs against source snapshots are
explicitly marked unpinned.

## Implemented: synthetic zero-remainder accounting

On a full burn, the model credits the receipt lamports to the owner, zeros
the receipt lamports, and encodes the 152-byte receipt with a four-byte
little-endian tombstone (0x44454144) followed by zeroes. Combined balances
are conserved, vault shares are reduced, and lamport overflow is refused.
The replay checks 1,027 synthetic close accounting cases and seven refusals
against separate integer/byte expectations. The original positive fixture
remains unchanged. No upstream executable was run for the new close vectors.

Reference: [Vault settle effects](https://github.com/aeyakovenko/percolator-antt/blob/1c1f9414541822e4005f729cf5f044ca0394d94e/src/Vault/Module.antt#L179-L205)
and the upstream [close effects model](https://github.com/aeyakovenko/svm-antt/blob/main/src/Contract.antt).
NAV resolution and CPI are out of scope here; the account checks before NAV are the next section.

## Implemented: ordered checks after NAV resolution

The Crust model reports the first failed guard and its upstream numeric error
after NAV is supplied. The replay compares interpreter and generated Python
against a literal, big-integer transcription of all seven
[AnTT post-NAV guards](https://github.com/aeyakovenko/percolator-antt/blob/1c1f9414541822e4005f729cf5f044ca0394d94e/src/Vault/Module.antt#L179-L189).
The 18,144 scalar combinations include overlapping failures, with 1,440
accepts and 16,704 rejects. Three guard positions cannot fail after the
earlier guards pass for u64 inputs; the oracle retains them.

This is model agreement, not a run of the upstream AnTT executable. Some
combinations exercise the post-NAV helper in isolation and would never reach
it through the full instruction. The original positive fixture must also
pass this guard. The CPI tail is not covered.

## Implemented: account checks before NAV resolution

`vault_op9_prenav.crust` returns the first failed guard of the 40 pre-NAV
checks (`settleChecks1` in the pinned
[AnTT source](https://github.com/aeyakovenko/percolator-antt/blob/1c1f9414541822e4005f729cf5f044ca0394d94e/src/Vault/Module.antt))
and its numeric error. The adapter in `replay_op9_prenav.py` reduces raw
account bytes to scalars (key identities become small ids; magics, lengths,
owner and token fields are read at their layout offsets) and compares the
interpreter and generated Python against a literal oracle over the raw bytes.
Guard position maps to error: 1 invalid instruction data; 2 to 12 and 16
aliased accounts (109); 13 to 15 and 18 invalid account data; 17 and 23 illegal
owner; 19 and 25 bad magic (100); 20 to 22 program or dex binding (503, 127,
120); 24 receipt size; 26 and 27 vault and owner binding (506, 111);
28 to 31 destination token account (505, 505, 505, 111); 32 and 36 account
data too small; 33 mint mismatch (112); 34 lockup sum overflow (overflow);
35 and 37 deposit timing (501);
38 zero burn (512); 39 unlock slot (514); 40 burn above pending (overflow).

The replay checks 40 single-failure controls, all 1,600 ordered pairs, 6,000
random multi-failure cases, 6,000 byte-level fuzz cases and 13 truncated or
missing-input cases, and that the NAV helper is never called after a refusal.
Guards 2 and 16 are unreachable under the key-equality duplicate rule used
here; the oracle retains them. A guard-order swap makes the replay fail.

The replay also checks:

- **Constants:** every offset, size, magic and error code it hardcodes
  matches the single definition in `src/Vault/Layout.antt`,
  `src/Errors.antt` or `src/Core.antt`. The receipt records each file:line.
  The token program ids and token-account offsets come from svm-antt, which
  is not vendored here.
- **Reads past the end:** every model input is computed twice, once with
  zero bytes past an account's end and once with all-ones bytes. Both must
  give the same guard, so nothing behind a failed size guard can matter.
- **Lockup boundary:** a lockup sum of exactly 2^64 - 1 passes the overflow
  guard, and one more refuses.

`python3 crust/mutants_op9_prenav.py --crust-home /path/to/pinned/Crust`
edits temporary copies of the model and requires the replay to refuse
all seven: two size bounds, the vault magic, the overflow boundary, two
error codes and a swap of guards 38 and 39. The boundary case above was
added because the first run of this script accepted the off-by-one mutant.

This is model agreement, not a run of the upstream AnTT executable. The
account owner, signer and PDA checks beyond these 40 guards, NAV, and the CPI
tail are not covered.

## Implemented: the paying tail with a mock Core Op 7

`vault_op9_tail.crust` covers what happens after the post-NAV effects
([`settlePay`, `settleTail`, `exitGate`](https://github.com/aeyakovenko/percolator-antt/blob/1c1f9414541822e4005f729cf5f044ca0394d94e/src/Vault/Module.antt#L207-L227)).
`settle_cpi_plan` skips Core on a zero payout, and refuses more than eight
trailing markets with invalidParams (103). `settle_tail_stage` orders four
failures: a Core error (passed through with Core's own code), a broken CPI
account rule (0x1f00000000), then the two exit-gate guards on the portfolio
after the CPI (overflow, then the IM cap with code 510). The exit gate runs
even when nothing is paid.

`replay_op9_tail.py` builds the Core Op 7 instruction by account role,
runs a local mock of Core, and applies Agave's account rules:

- a read-only account must come back unchanged;
- an account the vault owns keeps its data and owner and loses no lamports;
- changes to accounts that were not passed are dropped.

The oracle is a literal transcription of `settleCpi`, `settlePay`,
`settleTail`, `exitGate` and svm-antt's `invoke`, `okAll`, `okChange` and
`restrict` (read at svm-antt `0257302`). The replay checks:

- the full account-meta order, signer, writable set and payload against
  the fixture's recorded CPI, and against the oracle for 0 to 8 trailing
  markets;
- 19 named scenarios: success with `coreNop` (the fixture's post-state bytes
  are unchanged) and with a mock withdraw; zero payout (Core is never
  called); eight and nine trailing markets; Core failures; read-only,
  unpassed and vault-owned account changes; and IM cap and overflow
  boundaries;
- 3,000 random mixes, compared with the oracle on outcome, error code and
  every account;
- on every error, the caller keeps its pre-instruction accounts;
- with `--mutants`, seven edits to the model, all of which must be refused.

The receipt is `op9-tail-model-receipt.json`.

Not covered: the real Core program, the token program, NAV resolution, and
any runtime. The mock withdraw is synthetic: it credits the destination
token amount and debits portfolio capital, and it reproduces no Core
accounting.

## Implemented: Vault Ops 5 and 6, request and cancel

`vault_op56.crust` returns the first failed guard of `requestW` (20 checks
before NAV, then 3 after) and `cancelW` (16 checks), the numeric error for
each, and the receipt and vault fields each operation writes: total pending,
pending, request slot, unlock slot (slot plus withdraw delay), exit cap
(`req * nav / total`, rounded down, 0 when NAV is 0) and the accrued
cumulative counter, which saturates at 2^64 - 1.

`replay_op56.py` reads its inputs and expected bytes from the recorded
literals in `src/Abi.antt` (`ixPvRequest`, `ixPvCancel`, `ixPvSettle`,
`dbPv`, `dbPvIdle`). A literal oracle of `requestW`, `cancelW` and `settle`
runs over account maps. The Crust interpreter and its generated Python must
agree with it on every outcome, error code and account at every step.

The replay checks:

- **Recorded fixtures:** the request and cancel receipt and vault bytes
  match `fx-pv-request-*` and `fx-pv-cancel-*`, and a second request on a
  busy receipt fails with 515, as `fx-pv-request-busy` records.
- **Lifecycles:** request, then mature, then settle (through the existing
  pre-NAV and post-NAV Op 9 models); request, cancel, then request again;
  request then settle to close; and cancel on an idle receipt, which the
  pinned source allows.
- **Failure order:** 529 ordered request cases and 225 ordered cancel
  cases, each with one or two failing guards.
- **Boundaries:** the 1000-share dead floor (one share below refuses), the
  exit cap's rounding, and accrual saturation.
- **Random sequences:** 300 random lifecycles, 1,160 steps.

`python3 crust/replay_op56.py --crust-home /path/to/pinned/Crust --mutants`
edits temporary copies of the model and requires the replay to refuse all
eight: the dead-share floor, a dropped busy check, exit-cap rounding up, the
post-NAV vault guard, the busy error code, swapped cancel guards, the
pending bound and accrual saturation. The first run accepted three of them,
so the boundary cases above were added. A mutant that zeroed the exit cap
when NAV is 0 was replaced: `muldiv` already returns 0 there, so it is
equivalent.

Guard 21 (`mulDivOk`) cannot fail after the earlier guards and is kept for
order only. Settle runs with the fixture's `coreNop` Core and an empty
trail; the CPI tail itself is the subject of the Op 9 tail mock. This is
model agreement over recorded literals, not a run of the upstream AnTT
executable, a Core program or sBPF.

## Implemented: the whole withdrawal, against the compiled programs

`replay_lifecycle.py` runs request -> settle and request -> cancel through the
Crust rules and through the real Percolator programs, and compares every step.
The sections above compare Crust with a Python transcription. This one
compares it with `percolator_vault.so` and `percolator.so`, compiled from
[percolator-lean](https://github.com/Solizardking/percolator-lean/tree/94ea245b6ca28b074512984b4f02ab97d70f58c2)
and executed in LiteSVM.

```sh
crust/build_percolator_elfs.sh /path/to/work        # about an hour, once
pip install solders==0.29.0
python3 crust/replay_lifecycle.py --crust-home /path/to/pinned/Crust --elf-dir /path/to/work/build
```

The build must reproduce the SHA-256 digests percolator-lean pins for both
programs. No wallet or RPC is used. The receipt is
`lifecycle-replay-receipt.json`; running the command again gives the same file.

`vault_lifecycle.crust` holds the rules that were missing between request and
settle: the NAV the program reads from its portfolio, and the balances left by
the Core and SPL Token calls. The older files are used unchanged.

- **On success**, the owner, lamports and every data byte of every account must
  match, including the Dex, the portfolio and both token accounts.
- **On failure**, the error code must match and no account may change. Each
  operation is broken in every single way listed in `failures()` and in every
  ordered pair: 86 single failures and 2,772 pairs.
- **Lifecycles:** value rising, falling and reaching zero while a request is
  queued, rounding, the dead-share floor, a full exit that closes the receipt,
  and 400 random sequences.
- **`--mutants`** edits 11 rules in temporary copies and requires the programs
  to refute all of them.

What ran for real and what was only written into place is listed under
`execution` in the receipt. Nothing is mocked: a vault with no open position
needs no market price, and the payout is a real Core and token call. Starting
accounts, and changes in the vault's value between steps, are written directly.

Two differences are recorded, both on a truncated Core-owned account. The
AnTT port, and so guards 32 and 36 here, returns AccountDataTooSmall. The
compiled program has no such check at that point and fails a later one:

| Account | Compiled program | AnTT port and Crust |
| --- | --- | --- |
| Dex shorter than 40 bytes | 112 (mint mismatch) | AccountDataTooSmall |
| Portfolio shorter than 112 bytes | InvalidAccountData | AccountDataTooSmall |

Both refuse, so no withdrawal succeeds in one and fails in the other.

Not covered: a vault with open positions (market prices, spot alignment and
the initial-margin exit gate), Token-2022, and Ops 0 to 3. Crust supplies the
rules here, not a compiled Percolator program, and nothing was deployed.

## Implemented: insurance receipt lifecycle (Ops 3, 4 and 5)

`ins_receipt.crust` models the InsuranceModule's operations that make no CPI:

- Op 3 CloseReceipt (11 guards);
- Op 4 RequestWithdraw (23 guards);
- Op 5 CancelWithdraw (8 guards);
- the entrypoint's dispatch on the first data byte.

The reference is the Prog program in
[`src/Prog/Ins.antt`](https://github.com/aeyakovenko/percolator-antt/blob/1c1f9414541822e4005f729cf5f044ca0394d94e/src/Prog/Ins.antt)
(`closeL`, `requestL`, `cancelL`, `insL`). `perc.Ins.Module` takes that
program as the model for Ops 4 and 5.

The model returns the first failed guard in upstream order and its error
code. On success it returns what each operation writes:

- **Close:** zeroes the receipt, stamps it closed and moves its rent to the
  owner.
- **Cancel:** clears the queue fields and restamps the start slot.
- **Request:** sets pending, the request slot, the unlock slot, and the exit
  cap `req * nav / total`, rounded down.

The NAV at request is computed in the model from the market account. It is
`I + F`, saturated, for an insurance pool, or `B` for any other kind byte. It
is 0 unless the market is a live Core market of the pool's bound instance.
The `mulDivF` overflow guard is checked exactly in u64, without a wider type.

`replay_ins_receipt.py` reuses the Ops 5/6 fixture parsers and runs a literal
oracle of the four Prog lists over account maps. The Crust interpreter and
its generated Python must agree with the oracle on every outcome, error code,
account byte and lamport balance. The replay checks:

- **Recorded fixtures:** the close, cancel and request receipt bytes match
  `fx-ins-close`, `fx-ins-cancel` and `fx-ins-request`. The owner's balance
  after close matches `fx-ins-close-rent`. Closing a receipt that holds
  shares fails with 509 (`fx-ins-close-nonempty`). A second request fails
  with 514 (`fx-ins-request-busy`).
- **Failure order:** each operation gets every single mutation and every
  ordered pair: 240 close, 156 cancel and 1,482 request cases. Every error
  code each operation can return is reached, as is the dispatch refusal of
  Ops 0 to 2 and unknown bytes.
- **NAV:** both pool kinds, unsaturated and saturated fronted funds, and a
  market that is dead, too short, owned elsewhere, of another instance or
  bound to another program.
- **Random sequences:** 400 lifecycles (1,827 steps) of request, cancel and close at random
  slots, amounts and NAVs.
- **Boundaries:** 2,008 `mulDivF` fit cases against exact integer arithmetic.

`--mutants` requires the replay to refuse ten edited models. They cover the
close shares guard, a swapped close guard pair, the cancel owner check, the
busy code, swapped request guards, NAV without fronted funds, NAV without the
market-instance check, exit-cap rounding, the `mulDivF` boundary and a
dispatcher that routes Deposit. The first run accepted the fronted-funds
mutant, so an unsaturated fronted case was added.

Not covered:

- Op 0 InitPool, Op 1 Deposit and Op 2 Withdraw, which need CPI (Ops 1 and 2
  are covered in the next section);
- executable receipt accounts;
- PDA derivation.

This is model agreement over recorded literals, not a run of the upstream
AnTT executable or sBPF.

## Implemented: insurance deposit and withdraw (Ops 1 and 2)

`ins_depwd.crust` models the InsuranceModule's two paying operations up to and
around their Core CPI:

- Op 1 Deposit: 48 guards, the share mint and receipt writes, then the
  Core Op 8 (insurance) or Op 24 (buffer) CPI signed by the owner;
- Op 2 Withdraw: 39 guards, the share burn and exit-queue consumption, then,
  only when the payout is nonzero, 5 paying-branch guards and the Core Op 9
  or Op 25 CPI signed by the pool PDA.

The reference is
[`src/Ins/Module.antt`](https://github.com/aeyakovenko/percolator-antt/blob/1c1f9414541822e4005f729cf5f044ca0394d94e/src/Ins/Module.antt)
(`depositChecks`, `depositEffects`, `depositCpi`, `deposit`,
`withdrawChecks`, `wLocal`, `wQueue`, `payChecks`, `withdrawCpi`,
`withdraw`), with svm-antt `invoke`, `okChange`, `restrict`, `capLimit`
and `consume` read at `0257302`.

The model returns the first failed guard in upstream order and its error
code, the values each operation writes, and the CPI's opcode, amount and
account roles. Pricing follows upstream: the first deposit locks 1,000 dead
shares, and once `I + F` passes 2^64 a deposit is priced on half the amount
over `ceil(tn / 2)`, without a wider type. The adapter runs the Core program
and reports whether it kept Agave's account rules. The model then passes the
callee's error through, or aborts with `CPI_VIOLATION`.

`replay_ins_depwd.py` runs a literal oracle of the AnTT lists and of
svm-antt `invoke` over account maps. The Crust interpreter and its generated
Python must agree with the oracle on every outcome, error code and account,
and on the Core instruction itself. The replay checks:

- **Recorded fixtures:** `fx-ins-deposit-receipt`, `-pool` and `-fresh`,
  `fx-ins-deposit-fresh-unsigned`, `fx-ins-withdraw-receipt`, `-pool`,
  `-min`, `-paid` and `-paid-receipt`, and the CPI shapes in
  `fx-cpi-deposit(-meta)` and `fx-cpi-withdraw(-meta)`. They run with the
  fixture Core programs `coreNop`, `coreFail` and `coreRef`.
- **Failure order:** every single mutation and every ordered pair, for 3,192
  deposit and 2,550 withdraw cases. Every error code each operation can
  return is reached. The cases include both pool kinds, a fresh receipt,
  dead-share and pricing edges, the cooldown, queue and timer, token-2022,
  and a failing Core.
- **CPI rules:** synthetic Core programs that drain the pool PDA, credit a
  read-only owner, or touch an account not passed to them. The first two
  abort with `CPI_VIOLATION`; the third has its change discarded.
- **Random sequences:** 300 runs (1,321 steps) of deposits and withdrawals
  chained on one pool, at random amounts, slots, NAVs and Core programs.
- **Boundaries:** 2,013 `mulDiv` fit and `tNav` half-up cases against exact
  integer arithmetic.

`--mutants` requires the replay to refuse 19 edited models. They include
the fresh-receipt signer guard, guard order, dead-share and cooldown
boundaries, unsaturated NAV, full-amount pricing above 2^64, the minimum-share
rule, the optional trailing u64 at 17 bytes, the queue cap, the market-instance
check, the token-program check, the PDA signer, the buffer opcode, a read-only
vault and an ignored CPI violation. On the first run two mutants survived. One,
a minimum-shares read from 9 bytes, is equivalent, because the length guard
already refuses 10 to 16 bytes; it was replaced by an 18-byte variant. The
other showed that the long-data withdraw row padded with zeros, so that row now
carries a nonzero minimum payout.

Not covered:

- Op 0 InitPool;
- the `fx-linked-*` fixtures, which run `coreProgram` over the token program
  (covered in the next section);
- the real Core program, token program or PDA signer seeds;
- executable flags.

This is model agreement over recorded literals and mock Core programs, not a
run of the upstream AnTT executable, Core or sBPF.

## Implemented: linked Core Ops 9/25 and SPL TransferChecked

`core_linked.crust` models the two callees beneath Insurance Withdraw in the
`fx-linked-*` fixtures, which run `withdraw coreLinked ixWithdraw dbWithdrawCore`
with `coreLinked = coreProgram tokenProgram`:

- Core as a callee: the op 9 / op 25 route (any other op is
  `invalidInstruction`), the 33 `cwChecks` guards in upstream order, the
  three debits of market cash, Dex total and Dex vault balance, and the
  vault-PDA-signed TransferChecked `[12, amount, decimals]` over accounts
  5, 4, 3, 5;
- the token program: tag 12 only, the 14 `tcChecks` guards, and `tcEffects`
  (a self-transfer changes nothing).

The reference is
[`src/CoreOps.antt`](https://github.com/aeyakovenko/percolator-antt/blob/1c1f9414541822e4005f729cf5f044ca0394d94e/src/CoreOps.antt)
(`coreProgram`, `coreWithdraw`, `coreDebit`, `cwChecks`, `cwEffects`,
`cwTransfer`), with svm-antt `tokenProgram`, `transferChecked`, `tcChecks`,
`tcEffects` and `invoke` read at `0257302`. The Insurance side is the
`ins_depwd.crust` model above, so the chain is Crust at all three levels.

`replay_core_linked.py` runs a literal oracle of those lists and of
svm-antt `invoke`, nested two CPIs deep. Model and oracle must agree on every
outcome, error code and account, on the Core instruction Insurance sends and
on the TransferChecked instruction Core sends. The replay checks:

- **Recorded fixtures:** `fx-linked-dest`, `-vault`, `-market` and `-dex`
  (a 658 payout: destination 1,000 to 1,658, vault 1,000,000 to 999,342).
- **Failure order:** every single mutation and ordered pair, for 2,070 Core
  cases and 506 token cases, plus 32 end-to-end withdrawals. Every Core and
  token error code is reached, including token failures surfacing through Core.
- **CPI rules:** hostile token programs that drain the Dex, edit the read-only
  mint, touch an unpassed market or fail, under Core alone and through the chain.
- **Random sequences:** 200 runs (483 steps) of withdrawals through the whole
  chain at random burns, slots, market cash, Dex totals and vault balances.

`--mutants` requires the replay to refuse 15 edited models. They include the
zero-authority guard, the mint-owner check, guard order, the buffer offsets, an
op 7 route, the unauthorized code, the transfer signer and writable roles, token
guard order, decimals, frozen accounts, self-transfers, the overflow boundary
and an ignored nested CPI violation. On the first run five survived. Two were
equivalent: the zero-authority guard, until a row signed with the zero key,
and the destination-is-vault guard, which `nonDup` always catches first with
the same code, so it was replaced by the mint-owner check. The token adapter
skipped the model on self-transfers, and the overflow boundary and Core-level
hostile tokens had no rows; all three were fixed.

Not covered:

- Core ops other than 9 and 25 as callees, including Op 7 and the
  `fx-pv-linked-*` fixtures;
- SPL instructions other than TransferChecked, and Token-2022 extensions;
- PDA signer seeds and executable flags;
- the deployed Core or token programs.

This is model agreement over recorded literals, not a run of the upstream
AnTT executable, Core, the token program or sBPF.

## Verify all committed receipts

Run one command from the repository root against the same clean compiler pin
used by CI. Choose an output directory that does not already exist:

```sh
python3 crust/verify_op9_receipts.py --crust-home /path/to/pinned/Crust --out-dir /tmp/op9-verified
```

The verifier runs all seven model lanes (the three Op 9 lanes, Ops 5/6, the two insurance lanes and the linked Core lane),
compares every recorded field, and writes receipts only if all of them match. A stale fixture or result
fails CI instead of producing a new artifact unnoticed. The explicit
`--allow-unpinned-local-tree` mode is a diagnostic, not pinned evidence,
and ignores only the compiler-pin status difference.

## Port checklist

| Area | Status and next acceptance gate |
| --- | --- |
| Vault Op 9 | Nonzero-remainder accounting and fixture byte comparison done. Close effects covered by synthetic vectors. Post-NAV and pre-NAV failure order, and the paying tail against a mock Core Op 7, covered as model agreement. Unsigned local runtime parity with the real Core program, then NAV resolution, are next. |
| Vault Ops 5 and 6 | Request and cancel checks, effects and recorded fixtures covered as model agreement, with request/cancel/settle lifecycles. Account ownership, PDA derivation and NAV freshness are not modeled. |
| Insurance dispatcher | Dispatch byte, close, request, cancel, deposit and withdraw covered as model agreement for both pool kinds, with recorded fixtures; deposit and withdraw run against mock Core programs under svm-antt `invoke`. Withdraw also runs through the Crust Core and token models over the `fx-linked-*` fixtures. Initialization CPI is next. |
| Core Ops 7, 9, 25 | Ops 9 and 25 as callees, with SPL TransferChecked, covered as model agreement over the `fx-linked-*` fixtures: guard order, error codes, debits, the transfer instruction and nested CPI rules. Op 7 and the `fx-pv-linked-*` fixtures are next. |
| Other Core models | Inventory remaining AnTT declarations and match the executable model behavior lane by lane. |
| Native sBPF and proofs | Require Crust account-layout, bounds and CPI support, stock Agave replay, and scoped Lean correspondence against each exact ELF. |

Not modeled here: account ownership and signing rules, PDA derivation, NAV
freshness/portfolio scanning, fee and mint checks, closing paths, effect ordering
under CPI or production settlement. No native sBPF was generated or executed.
This is an offline model port, not a production deployment or an AnTT/Lean proof.
