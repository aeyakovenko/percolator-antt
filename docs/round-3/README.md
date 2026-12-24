# Crust × Percolator — Round 3 (research and bounty handoff)

**Status: proposed — not funded/activated, owner approval required before publishing.**

Prepared 2026-12-24 from the owner's Round 3 handoff. Goal: help the Solana developer community make
current Percolator and Lean-SVM research independently reproducible. Crust is an additional executable
reference model and evidence tool, not a replacement for the upstream proof system.

| Slot | Topic | Upstream | State in this draft | Proposed reward |
| --- | --- | --- | --- | --- |
| R3-01 | Joint invariant reference model | [lean-svm#248](https://github.com/aeyakovenko/lean-svm/issues/248) | Candidate implementation in [`research/round-3/r3-01/`](../../research/round-3/r3-01/README.md) | 0.25 SOL equivalent |
| R3-02 | Withdrawal and reward accounting | [percolator-lean#443](https://github.com/aeyakovenko/percolator-lean/issues/443), [#437](https://github.com/aeyakovenko/percolator-lean/issues/437), related [#442](https://github.com/aeyakovenko/percolator-lean/issues/442) | [Brief and checklist](R3-02-withdrawal-reward-accounting.md) | 0.25 SOL equivalent |
| R3-03 | Compiler artifact reproducibility | [lean-svm#228](https://github.com/aeyakovenko/lean-svm/issues/228) | [Brief and checklist](R3-03-compiler-artifact-reproducibility.md) | 0.25 SOL equivalent |
| R3-04 | Handler migration performance | [lean-svm#210](https://github.com/aeyakovenko/lean-svm/issues/210) | [Brief and checklist](R3-04-handler-migration-performance.md) | 0.25 SOL equivalent |

Proposed total: 1.00 SOL equivalent, proposal only.

## Pinned inputs (read 2026-12-24)

| Input | Revision / state |
| --- | --- |
| Solizardking/percolator-crust `crust` branch (base of this work) | `ef64181d350844019bb7140a246ab7c0c8c03731` |
| Solizardking/percolator-crust `main` (default) | `7da923d90b90f5f88b22db00044c1fce9f4c806b` |
| Solizardking/Crust `main` (compiler used) | `c8009ac2f029bca4f25b2b2aa874b8e5f329ecc9` |
| aeyakovenko/lean-svm `main` | `be8dce200f467c4267d6bc453035247412f4b6c9` |
| aeyakovenko/percolator-lean `main` | `a09b1fb0ed76532309c7555b886f79dbfe9cc3af` |
| lean-svm#248 | open, "One invariant over two programs", created 2026-12-24 |
| percolator-lean#443 | open, "Insurance: everybody can leave a pool one after the other, and the last one is still paid"; author note: being worked on, do not start a prover on it |
| percolator-lean#437 | open, "Reward: once an epoch is over, everybody who bid is paid" |
| percolator-lean#442 | open, "Core: when every market of a DEX is over, everybody leaves with their money, also who has positions in several markets" |
| lean-svm#228 | open, "The emitted bytes can change with the revision although neither the program nor the compiler changed" |
| lean-svm#210 | open, "One handler form: remove the old handler types after #137, #140, #188 and #191" |

Local toolchain used for R3-01: Crust 0.1.0 at `c8009ac2`, Python 3.13.5, z3-solver 5.5.0. Lean 4.36.0,
Rust 1.97.1 and Solana CLI 4.0.0 are installed but were not used.

## Common rules for every slot

- Work only in owner-controlled repositories, on research branches, as draft PRs.
- Use only synthetic offline examples, fixtures and local runtimes. No deployed financial programs, live
  accounts, signing keys, mainnet or third-party infrastructure.
- Cite upstream public specifications and their authors accurately. Do not imply endorsement.
- Keep exhaustive finite checks, sampled tests and formal theorems separate in every receipt.
- Include AI contribution disclosure and an honest limitations section.
- Independent review and explicit maintainer acceptance are separate from merging. Payment stays under
  the owner-approved treasury workflow.
