# One withdrawal rule, in Crust and in Lean

Percolator's collateral withdrawal math (`withdrawComputeSpec`, Core op 7) as two small standalone programs with the same
account checks. Both run the same 4,000 cases in LiteSVM, and each answer is compared with Percolator's own Lean formula.

| | Crust | Lean |
| --- | ---: | ---: |
| Successful withdrawal | 67 CU | 94 CU |
| Of which checks and arithmetic of the rule | 9 CU | 9 CU |
| Program size | 784 bytes | 1,632 bytes |
| Wrong answers in 4,000 cases | 0 | 0 |

**The math is a tie.** Crust's lower total comes from the account checks and from loading and saving.

Four Crust versions were broken on purpose. The cases caught all four. Crust's own proof rejected only one, the version
that forgets the vault. The other three refuse some valid withdrawals, and no rule in `core_withdraw.crust` says when a
withdrawal must be accepted.

## Run it

```sh
git clone https://github.com/Solizardking/Crust && git -C Crust checkout dcb175a
pip install solders==0.29.0 z3-solver==5.5.0
python3 crust/benchmarks/withdrawal/run.py --crust-home Crust --check
```

`--check` compares everything with `results.json`. It takes about 15 seconds.

## Files

- `core_withdraw.crust`: the Crust program and its rules. `run.py` compiles and proves it with `--optimize`.
- `WithdrawBench.lean`: the Lean program. It calls `withdrawCompute` from
  [percolator-lean](https://github.com/aeyakovenko/percolator-lean) at `20b68f11` (Apache-2.0).
- `lean_withdraw.so`: that program, built with `lean-svm build WithdrawBench WithdrawBench.entrypoint --certify`.
- `Expected.lean`, `expected.txt`: Percolator's formula and what it answers for each case.

## Limits

- These programs only update a record. They do not move tokens or check that prices are fresh, so the numbers are not the
  cost of Percolator's real withdrawal.
- Without `--optimize`, the Crust program takes 77 CU.
- The Crust proof uses Z3 and Crust's model of the Solana VM. The Lean proofs are checked by Lean's kernel, which is a
  stronger guarantee.
- LiteSVM is a local simulator. Nothing was deployed.
