# R3-03 — Compiler artifact reproducibility (candidate brief)

**Status: proposed — not funded/activated, owner approval required before publishing.**

**Proposed budget (proposal only):** 0.25 SOL equivalent for this slot, accepted work only. Round 3 proposes four slots, 1.00 SOL equivalent in total. Nothing is offered, activated or promised by this document.

## Upstream reference

- [lean-svm#228 "The emitted bytes can change with the revision although neither the program nor the compiler changed"](https://github.com/aeyakovenko/lean-svm/issues/228), aeyakovenko, opened 2026-12-23, open, low priority upstream. The author's comments trace the cause to the order of added join-point parameters in Lean 4.36.0's `extendJoinPointContext` pass, note that programs stay certified, and leave a later canonical-order solution open.
- Pinned upstream revision when read: lean-svm `main` `be8dce200f467c4267d6bc453035247412f4b6c9`.

This slot measures reproducibility of **Crust** example builds with provenance. It does not alter
upstream compiler semantics and does not claim to fix #228.

## Goal

Make benign compiler example builds independently reproducible with useful provenance across pinned revisions.

## Acceptance checklist

- [ ] Harmless counter or arithmetic examples chosen and listed.
- [ ] Pinned source, compiler/toolchain, dependency lock, target architecture and environment.
- [ ] Two fresh builds per environment.
- [ ] Comparison of exact ELF hashes, sizes, compiler receipt hashes and build results.
- [ ] Cross-platform differences reported separately from same-host repeatability; no claim of
      determinism across unpinned hosts.
- [ ] A versioned reproducibility manifest and a documented comparison procedure.
- [ ] No change to upstream compiler semantics.
- [ ] AI disclosure and limitations.

## Verification commands (proposed)

```sh
python3 research/round-3/r3-03/build_twice.py --crust-home /path/to/Crust-at-c8009ac2 --out /tmp/r3-03-a
python3 research/round-3/r3-03/build_twice.py --crust-home /path/to/Crust-at-c8009ac2 --out /tmp/r3-03-b
python3 research/round-3/r3-03/compare.py /tmp/r3-03-a /tmp/r3-03-b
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
