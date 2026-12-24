# R3-02 — Withdrawal and reward accounting (candidate brief)

**Status: proposed — not funded/activated, owner approval required before publishing.**

**Proposed budget (proposal only):** 0.25 SOL equivalent for this slot, accepted work only. Round 3 proposes four slots, 1.00 SOL equivalent in total. Nothing is offered, activated or promised by this document.

## Upstream references

- [percolator-lean#443 "Insurance: everybody can leave a pool one after the other, and the last one is still paid"](https://github.com/aeyakovenko/percolator-lean/issues/443), aeyakovenko, opened 2026-12-24, open. The author's later comment says a proof of a very close statement exists and is being fitted, and asks others not to start a prover on it.
- [percolator-lean#437 "Reward: once an epoch is over, everybody who bid is paid"](https://github.com/aeyakovenko/percolator-lean/issues/437), aeyakovenko, opened 2026-12-24, open.
- Related: [percolator-lean#442 "Core: when every market of a DEX is over, everybody leaves with their money, also who has positions in several markets"](https://github.com/aeyakovenko/percolator-lean/issues/442), aeyakovenko, opened 2026-12-24, open.
- Pinned upstream revision when read: percolator-lean `main` `a09b1fb0ed76532309c7555b886f79dbfe9cc3af`.

Because #443 is being worked on upstream, this slot is an **independent offline reference example** only.
It does not attempt the upstream Lean statements.

## Goal

Build an offline reference accounting example with fictional participants and balances. Explain how the
model's assumptions differ from Percolator's full withdrawal and reward statements.

## Acceptance checklist

- [ ] A written conservation rule for the modeled pool or reward pot.
- [ ] An entitlement definition for each fictional participant (for example shares times a stated value rule).
- [ ] A rounding policy, stated exactly (for example round down, and where the remainder stays).
- [ ] A definition of what it means to complete all modeled claims.
- [ ] Bounded offline comparisons of participants collecting in different orders (every permutation for a
      small fixed participant count, plus sampled longer sequences), with raw results.
- [ ] An explicit list of excluded behavior (for example lent insurance that is not cash, shares worth less
      than one unit, cooldowns, multi-market positions, oracle or resolution paths).
- [ ] A receipt with the modeled rule count and fixture results, separating exhaustive finite checks,
      sampled tests and formal theorems.
- [ ] No claim about actual deployed liquidity, payout liveness or full Percolator correctness.
- [ ] Pinned source and toolchain, rerun commands from a clean checkout, AI disclosure, limitations.

## Verification commands (proposed)

```sh
python3 research/round-3/r3-02/run_r3_02.py --crust-home /path/to/Crust-at-c8009ac2 > /tmp/r3-02-receipt.json
# rerun and compare:
python3 research/round-3/r3-02/run_r3_02.py --crust-home /path/to/Crust-at-c8009ac2 | diff - /tmp/r3-02-receipt.json
```

The paths are placeholders until the candidate exists.

## Common rules for every slot

- Work only in owner-controlled repositories, on research branches, as draft PRs.
- Use only synthetic offline examples, fixtures and local runtimes. No deployed financial programs, live
  accounts, signing keys, mainnet or third-party infrastructure.
- Cite upstream public specifications and their authors accurately. Do not imply endorsement.
- Keep exhaustive finite checks, sampled tests and formal theorems separate in every receipt.
- Include AI contribution disclosure and an honest limitations section.
- Independent review and explicit maintainer acceptance are separate from merging. Payment stays under
  the owner-approved treasury workflow.
