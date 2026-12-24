# R3-04 — Handler migration performance (candidate brief)

**Status: proposed — not funded/activated, owner approval required before publishing.**

**Proposed budget (proposal only):** 0.25 SOL equivalent for this slot, accepted work only. Round 3 proposes four slots, 1.00 SOL equivalent in total. Nothing is offered, activated or promised by this document.

## Upstream reference

- [lean-svm#210 "One handler form: remove the old handler types after #137, #140, #188 and #191"](https://github.com/aeyakovenko/lean-svm/issues/210), aeyakovenko, opened 2026-12-23, open. The issue notes that `Handler` always reads the clock (about 150 CU) and asks for compute-unit comparisons when Percolator handlers move to `Handler`. The author's 2026-12-24 comment records step 1 on lean-svm main.
- Pinned upstream revision when read: lean-svm `main` `be8dce200f467c4267d6bc453035247412f4b6c9`.

This slot compares **Crust** example operations through supported Crust toolchains, to inform that
effort. It does not modify upstream handlers.

## Goal

Compare equivalent harmless example operations through supported toolchains, to inform the current
handler simplification effort.

## Acceptance checklist

- [ ] Equal semantics, input corpus and execution environment for every compared variant.
- [ ] Operations and included overhead clearly identified.
- [ ] Median and worst CU where applicable, binary size, proof-check time and build time.
- [ ] Repeated runs with raw receipts.
- [ ] Checked rules preserved; a statement of exactly what each backend verifies.
- [ ] Skipped proof checks are not counted as wins.
- [ ] Gains and losses both reported.
- [ ] Local runtime measurements clearly distinguished from on-chain results.
- [ ] AI disclosure and limitations.

## Verification commands (proposed)

```sh
python3 research/round-3/r3-04/bench_r3_04.py --crust-home /path/to/Crust-at-c8009ac2 --repeat 10 --out /tmp/r3-04
python3 research/round-3/r3-04/summarize.py /tmp/r3-04 > /tmp/r3-04-receipt.json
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
