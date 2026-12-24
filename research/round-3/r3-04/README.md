# R3-04 — Handler migration performance

Offline comparison of two Crust handler forms for one harmless checked counter,
for Crust Round 3 slot `R3-04` (activation:
<https://github.com/Solizardking/Crust/issues/321#issuecomment-8039061506>,
baseline `percolator-crust` `crust` branch `661d3f2`, brief
`docs/round-3/R3-04-handler-migration-performance.md`). The upstream reference
is lean-svm#210, cited for context only; nothing here modifies upstream
handlers or claims anything about deployed programs.

## The two forms

- **Form A, separate instructions** (`counter_separate.crust`): `create`,
  `increment(amount)`, `decrement(amount)`, each with its own guards.
- **Form B, one dispatch instruction** (`counter_dispatch.crust`): `create`,
  `handle(kind, amount)` with kind 1 = increment, kind 2 = decrement, anything
  else rejected. The guards are the same checks, written per kind.

Both share one account (`value`, `capacity`, `always value <= capacity`).
Capacity is set at creation and never changes. Amount zero is rejected,
increment past capacity is rejected, decrement past the current value is
rejected.

## Equal semantics before any number

`bench_r3_04.py` runs one fixed corpus of 74 cases through both compiled ELFs
in local LiteSVM: capacities 0, 1, 100 and `u64::MAX`; values at empty, part
full, one below capacity and exactly capacity; amounts covering zero, one,
exact remaining capacity, one over capacity, exact drain, one over drain and
`u64::MAX`, for both operations. Every case must match an independent Python
oracle (accepted or rejected, and the final value), and the final account
bytes of the two forms must be identical. 18 cases are accepted and 56 are
rejected in both forms. If any case diverged, the bench would exit 2 and the
numbers below would not be a comparison. They did not diverge.

## Results (receipt `receipts/r3-04-receipt.json`)

Pins: Crust `c8009ac2f029bca4f25b2b2aa874b8e5f329ecc9` (clean checkout,
verified by the bench), Python 3.12.3, z3-solver 4.13.0, solders 0.29.0
(LiteSVM), Linux x86_64. Build/proof: 10 clean `crustcli program` runs per
form, alternating which form builds first. That command compiles to sBPF and
proves the written rules with Z3; no proof check was skipped for either form.
CU: each corpus case replayed 3 times per form in a fresh local LiteSVM.

| Measure | A: separate | B: dispatch |
| --- | ---: | ---: |
| ELF size | 1256 bytes | 1064 bytes |
| ELF SHA-256 | `99724e4033071c50…` | `368dcc2273809ac0…` |
| Build+proof wall, median / worst | 1.00 s / 1.17 s | 0.96 s / 1.13 s |
| Proof seconds (receipt), median / worst | 0.75 s / 0.9 s | 0.7 s / 0.9 s |
| Written rules proved | 9/9 | 7/7 |
| Bytes proof | proved, 56 paths, 587 queries | proved, 47 paths, 479 queries |
| CU increment accepted, median / worst | 54 / 54 | 60 / 60 |
| CU decrement accepted, median / worst | 62 / 62 | 58 / 58 |
| CU increment rejected, median / worst | 49 / 49 | 50 / 50 |
| CU decrement rejected, median / worst | 57 / 57 | 51 / 51 |

ELF hashes were identical across all 10 repeats of each form. Full hashes,
raw build runs and raw per-case CU runs are in the receipt.

## Reading the result honestly

The dispatch form is smaller (192 bytes, about 15%) and slightly faster to
build and prove on this host, but it is not uniformly cheaper to run. Accepted
increment costs 6 CU more through dispatch (60 vs 54), while accepted
decrement costs 4 CU less (58 vs 62). Rejected increment is 1 CU more through
dispatch; rejected decrement is 6 CU less. So on this example, migrating to
one handler form trades a smaller binary and cheaper decrement path against a
more expensive increment path. Which side wins depends on the operation mix,
and these CU figures are local LiteSVM numbers on synthetic fixtures, not
on-chain results.

## What each form verifies

Form A: Z3 proves every written rule of `create`, `increment` and `decrement`
over the compiled sBPF, plus the `always value <= capacity` invariant; the
bytes proof covers the compiled instructions against the source meaning.
Form B: Z3 proves every written rule of `create` and `handle` over the
compiled sBPF, plus the same invariant; the `handle` rules are stated per
kind, so the branch not taken is proved vacuous rather than skipped. The rule
counts differ (9 vs 7) because form A states the capacity-unchanged and
post-value rules once per instruction; the statements proved are equivalent
per operation. Neither form proves anything about upstream Lean-SVM handlers,
deployed programs, CPI, or on-chain compute units.

## Reproduce

```sh
python3 -m pip install z3-solver==4.13.0 solders==0.29.0
git clone https://github.com/Solizardking/Crust.git /tmp/Crust
git -C /tmp/Crust checkout c8009ac2f029bca4f25b2b2aa874b8e5f329ecc9
python3 research/round-3/r3-04/bench_r3_04.py \
  --crust-home /tmp/Crust --repeat 10 --cu-repeat 3 \
  --out /tmp/r3-04-receipt.json
sha256sum research/round-3/r3-04/counter_separate.crust \
          research/round-3/r3-04/counter_dispatch.crust \
          research/round-3/r3-04/bench_r3_04.py \
          research/round-3/r3-04/receipts/r3-04-receipt.json
```

Recorded hashes: `counter_separate.crust`
`a6b7db07f20d91a91450624f81fc74df5f7de685ec8fe6aa406231d0d378c6bb`,
`counter_dispatch.crust`
`bd1773e388ecaa7bbb0c728049b0f504bdace4be5be638fbe7c268fe035a948f`,
`bench_r3_04.py`
`dbe569b2ac41524f199a6b18d8ade001016da1c06ce20058e69388bb9ef8cb8e`,
receipt `e3417c46c6611fe81e4571c9a96313cc38cb084fee02edc55ceb2caa88cdb269`.
Timings will differ on another host; ELF hashes, corpus verdicts and CU should
not, at the same pins.

## Limitations

- One harmless example, one host, one Crust pin. A larger handler with more
  operations could move every number.
- Local LiteSVM compute units only; create and setup transactions are excluded
  from the measured operation CU, and the measured transaction runs after a
  slot advance so it cannot collide with an identical setup transaction.
- Build wall time includes Python startup and the Z3 proof; the receipt's own
  proof seconds are reported next to it.
- The 74-case corpus is a finite grid including boundary values, not a
  theorem. The theorems are the Z3 rule proofs listed above.
- No live or mainnet interaction, no signing keys with value, no deployed
  program, no audit or production claim.
