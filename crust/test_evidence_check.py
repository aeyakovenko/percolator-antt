#!/usr/bin/env python3
"""Break the rules, the proofs and the model in small ways. Evidence Check must refuse each one.

    python3 crust/test_evidence_check.py [--lean LEAN]

Needs what evidence_check.py needs, and the tools it fetched. About a minute.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory

import evidence_check as check

CAP = "settle_never_pays_more_than_the_request_cap"
# From the definition of Backed to the end of the theorem about it, without the rules in between.
BACKED = re.compile(r"def Backed .*?(?=\n/-! ## The rules)|theorem step_keeps_backed.*?(?=\n/-! The next four)", re.S)
# (what is broken, file, old text, new text, a rule that must fail)
BROKEN = [
    ("theorem weakened, name kept", "VaultQueue.lean", "pay ≤ s.exitCap := by\n  unfold settle at h\n  split at h <;> simp at h\n"
     "  rw [← h.2]; exact Nat.min_le_right _ _", "pay ≤ s.exitCap ∨ True := Or.inr trivial", CAP),
    ("false extra assumption", "VaultQueue.lean", "(h : settle s nav slot lockup = some (s', pay)) : pay ≤ s.exitCap",
     "(h : settle s nav slot lockup = some (s', pay)) (_ : False) : pay ≤ s.exitCap", CAP),
    ("dead shares lowered", "VaultQueue.lean", "def deadShares : Nat := 1000", "def deadShares : Nat := 999", "settle_leaves_the_dead_shares"),
    # Every proof in this one still works. Only the statement in SPEC.md can catch it.
    ("Backed says nothing, proofs repaired", "VaultQueue.lean", BACKED, lambda m: "def Backed (_ : State) : Prop := True\n"
     if m[0].startswith("def") else "theorem the_queue_stays_backed_through_any_history (ops : List Op) (s : State) (_ : Backed s) :\n"
     "    Backed (ops.foldl step s) := trivial\n", "the_queue_stays_backed_through_any_history"),
    ("no lockup check", "VaultQueue.lean", " ∧ s.lastDeposit + lockup ≤ slot then", " ∧ True then", "settle_waits_out_the_deposit_lockup"),
    ("cap stored one too high", "VaultQueue.lean", "exitCap := req * nav / s.total }", "exitCap := req * nav / s.total + 1 }",
     "a_request_fixes_the_cap_and_queue"),
    ("sorry", "VaultQueue.lean", "rw [← h.2]; exact Nat.min_le_right _ _", "sorry", CAP),
    ("Lean statement strengthened", "SPEC.md", "→ pay ≤ s.exitCap", "→ pay = s.exitCap", CAP),
    ("Lean statement missing", "SPEC.md", "```lean", "```", CAP),
    ("rule without a theorem", "SPEC.md", f"`{CAP}`", "`nobody_proved_this`", "nobody_proved_this"),
]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--lean")
    args = ap.parse_args()
    anton, lean = check.checkout("Anton", None), check.find_lean(args.lean)

    def verdicts(file=None, old="", new=""):
        with TemporaryDirectory() as tmp:
            for name in ("SPEC.md", "VaultQueue.lean"):
                text = (check.EVIDENCE / name).read_text(encoding="utf-8")
                if name == file:
                    broken = old.sub(new, text) if isinstance(old, re.Pattern) else text.replace(old, new, 1)
                    assert broken != text, f"{name} no longer has: {old}"
                    text = broken
                (Path(tmp) / name).write_text(text, encoding="utf-8")
            return {rule: why for rule, _, why in check.proofs(anton, lean, Path(tmp))}

    bad = [f"unchanged files: {rule}: {why}" for rule, why in verdicts().items() if why]
    with ThreadPoolExecutor(2) as pool:
        for (what, *_, rule), got in zip(BROKEN, pool.map(lambda b: verdicts(*b[1:4]), BROKEN)):
            print(f"{what}: {got[rule] or 'NOT CAUGHT'}")
            if not got[rule]:
                bad.append(what)
    print("\n".join(bad) or f"all {len(BROKEN)} caught, and the unchanged files pass")
    return 1 if bad else 0


if __name__ == "__main__":
    if not sys.flags.utf8_mode:  # as evidence_check.py does, for Windows
        sys.exit(subprocess.run([sys.executable, "-X", "utf8", *sys.argv]).returncode)
    sys.exit(main())
