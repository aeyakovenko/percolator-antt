#!/usr/bin/env python3
"""Percolator Evidence Check: one local command, one short report.

    python3 crust/evidence_check.py

1. Proofs: Anton's offline checker puts every rule in crust/evidence/SPEC.md to the Lean kernel,
   which has to accept the theorem as a proof of the exact Lean statement written there.
   With --antt it also re-checks this repository's own AnTT proofs.
2. Local execution: Crust replays its models against the recorded fixtures, and the proved Lean
   model is run against the Crust model on the same inputs.
3. What neither of them settles.

No wallet, RPC, key or deployment. The first run fetches Crust and Anton from GitHub at pinned
commits into .evidence/; after that it works offline. Needs Python 3.11+, git and Lean 4.36.0,
the version percolator-lean already uses.

Exit code: 0 everything that ran passed, 1 something failed, 2 a required part could not run.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import importlib
import json
import os
from pathlib import Path
import random
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
EVIDENCE = HERE / "evidence"
CACHE = ROOT / ".evidence"
MODEL = "VaultQueue"
TOOLS = {
    "Crust": ("https://github.com/Solizardking/Crust", "d435a917441abc7323a6ace64787cc5f73b56006"),
    "Anton": ("https://github.com/Solizardking/Anton", "f975a1a3316682ebb0b4ca323fcbc5a78383d8e7"),
}
LEAN = "4.36.0"
MAX = (1 << 64) - 1
PASS, FAIL, MISSING = "PASS", "FAIL", "NOT RUN"


class CannotRun(Exception):
    """A required part is missing. Not a verdict."""


def git(*args, cwd):
    done = subprocess.run(["git", "-c", "core.autocrlf=false", *args], cwd=cwd, capture_output=True, text=True, stdin=subprocess.DEVNULL,
                          env=dict(os.environ, GIT_TERMINAL_PROMPT="0"))
    if done.returncode:
        raise CannotRun(f"git {args[0]} failed: {done.stderr.strip()[-200:]}")
    return done.stdout.strip()


def checkout(name, given):
    """A clean checkout of the tool at its pinned commit."""
    url, pin = TOOLS[name]
    home = Path(given).resolve() if given else CACHE / f"{name.lower()}-{pin[:12]}"
    if not given and not home.exists():
        print(f"fetching {name} {pin[:12]} from {url}", file=sys.stderr)
        CACHE.mkdir(exist_ok=True)
        with TemporaryDirectory(dir=CACHE) as tmp:
            git("init", "-q", cwd=tmp)
            git("fetch", "-q", "--depth", "1", url, pin, cwd=tmp)
            git("checkout", "-q", "FETCH_HEAD", cwd=tmp)
            shutil.copytree(tmp, home, symlinks=True)
    if not home.is_dir() or git("rev-parse", "HEAD", cwd=home) != pin:
        raise CannotRun(f"{home} is not {name} at {pin}")
    if git("status", "--porcelain", cwd=home):
        raise CannotRun(f"{home} has local changes")
    return home


def find_lean(given):
    options = [given] if given else [shutil.which("lean")]
    if not given and shutil.which("elan"):
        done = subprocess.run(["elan", "which", "lean"], capture_output=True, text=True,
                              env=dict(os.environ, ELAN_TOOLCHAIN=f"leanprover/lean4:v{LEAN}"))
        options.insert(0, done.stdout.strip())
    for exe in filter(None, options):
        try:
            version = subprocess.run([exe, "--version"], capture_output=True, text=True).stdout
        except OSError:
            continue
        if f"version {LEAN}," in version:
            return str(Path(exe).absolute())
    raise CannotRun(f"Lean {LEAN} not found. Install it with: elan toolchain install leanprover/lean4:v{LEAN}")


def statements(spec):
    """{rule: the Lean statement written under it in SPEC.md}"""
    parts = re.split(r"^- \*\*R-\d+ `(\w+)`\*\*", spec, flags=re.M)
    found = {}
    for name, body in zip(parts[1::2], parts[2::2]):
        block = re.search(r"^ *```lean\n(.*?)^ *```", body, re.S | re.M)
        if block:
            found.setdefault(name, block[1].rstrip())
    return found


def proofs(anton, lean, folder=EVIDENCE):
    """[(rule, meaning, why it is not proved or None)]"""
    sys.path.insert(0, str(anton))
    checker = importlib.import_module("anton.evidence")
    spec = (folder / "SPEC.md").read_text()
    rules = importlib.import_module("anton.specparse").parse_rules(spec)
    if not rules:
        raise CannotRun("SPEC.md has no rules")
    source = (folder / f"{MODEL}.lean").read_text()
    proved = importlib.import_module("anton.lean").theorem_names(source)
    said = statements(spec)
    why = {name: "SPEC.md has no Lean statement for it" if name not in said else "no theorem has this name"
           for name, _ in rules if name not in said or f"{MODEL}.{name}" not in proved}

    def ask(names):
        # A name proves nothing by itself, so Lean has to accept each theorem as a proof of what SPEC.md says.
        text = source + f"\nnamespace {MODEL}\n" + "".join(
            f"theorem Stated.{n} :\n{said[n]} :=\n  @{MODEL}.{n}\n" for n in names) + f"end {MODEL}\n"
        got = checker.ask_lean(text, [f"{MODEL}.Stated.{n}" for n in names], lean)
        return {n: got[f"{MODEL}.Stated.{n}"] for n in names}

    left = [name for name, _ in rules if name not in why]
    verdicts = ask(left)
    if any(verdicts.values()):
        # One bad rule makes Lean refuse the whole file. Ask again one at a time to find out which.
        alone = checker.ask_lean(source, [f"{MODEL}.{n}" for n in left], lean)
        with ThreadPoolExecutor(4) as pool:
            verdicts = {n: alone[f"{MODEL}.{n}"] or v and "the theorem does not say what SPEC.md says"
                        for n, v in zip(left, pool.map(lambda n: ask([n])[n], left))}
    return [(name, text, why.get(name) or verdicts.get(name)) for name, text in rules]


def cases():
    """Fixed inputs for both models: random states, with every guard pushed to and past its edge."""
    rng = random.Random(194)
    out = []
    for _ in range(600):
        big = rng.choice((5_000, 10**9, 1 << 40, 1 << 63))
        total = rng.randrange(1001, big)
        shares = min(total, rng.randrange(1, total + 1) + rng.choice((0, 0, 1)))
        room = max(1, min(shares, total - 1000))
        pending = rng.choice((0, 1, room, min(shares, room + 1), rng.randrange(1, room + 1), rng.randrange(1, room + 1)))
        queued = max(0, pending + rng.choice((0, 0, 5, 10**6, -1)))
        unlock, last, lockup = rng.randrange(500), rng.randrange(500), rng.randrange(200)
        slot = max(unlock, last + lockup) + rng.choice((0, 0, 1, 50, -1))
        nav = rng.choice((0, 1, total, rng.randrange(1 << 64), MAX))
        cap = rng.choice((0, MAX, rng.randrange(1 << 64), pending * nav // total))
        cap = min(cap, MAX)
        state = (total, queued, shares, pending, unlock, cap, last)
        out.append(("settle", state, (nav, max(0, slot), lockup)))
        out.append(("cancel", state, ()))
        req = rng.choice((0, 1, room, room + 1, shares, shares + 1, rng.randrange(1, room + 1)))
        when, delay = rng.choice(((slot + 1, lockup), (MAX - 10, 10), (MAX - 10, 11)))
        held = rng.choice((queued, queued, MAX - req if req <= MAX else 0, MAX - req + 1 if req else 0))
        idle = (total, held, shares, rng.choice((0, 0, 0, pending)), unlock, cap, last)
        out.append(("request", idle, (req, nav, max(0, when), delay)))
    return out


def crust_model(f5, f9, kind, s, a):
    total, queued, shares, pending, unlock, cap, last = s
    if kind == "request":
        req, nav, slot, delay = a
        if f5("request_pre_nav_check", 5, 9, 5, True, True, 1, 1, 304, 1414288976, 7, 7, 1, 152, 1380734544,
              2, 2, 3, 3, req, shares, total, pending, slot, delay) or f5("request_post_nav_check", True, queued, req):
            return None
        return [total, f5("request_total_pending", queued, req), shares, req, f5("request_unlock", slot, delay),
                f5("request_exit_cap", req, nav, total)]
    if kind == "cancel":
        if f5("cancel_check", 3, 3, True, True, 1, 1, 304, 1414288976, 1, 152, 1380734544, 2, 2, 3, 3, True,
              pending, queued):
            return None
        return [total, f5("cancel_total_pending", queued, pending), shares, 0, 0, 0]
    nav, slot, lockup = a
    if pending == shares:
        allowed = f9("close_allowed", slot, unlock, last, lockup, pending, shares, total, queued, 0, 0)
    else:
        allowed = f9("remaining_allowed", slot, unlock, last, lockup, pending, shares, total, queued)
    if not allowed or f9("settle_post_nav_check", pending, shares, total, nav, unlock, slot, 0, 0):
        return None
    return [f9("after_burn", total, pending), f9("after_burn", queued, pending), f9("after_burn", shares, pending),
            0, 0, 0, f9("settle_payout", pending, nav, total, cap)]


SHOW = """
def showState (s : State) := s!"{s.total} {s.totalPending} {s.shares} {s.pending} {s.unlock} {s.exitCap}"
def show1 : Option State → IO Unit | some s => IO.println (showState s) | none => IO.println "none"
def show2 : Option (State × Nat) → IO Unit | some (s, p) => IO.println s!"{showState s} {p}" | none => IO.println "none"
"""


def models_agree(crust, lean):
    """(cases, accepted, first difference or None): the proved Lean model against the Crust model."""
    sys.path.insert(0, str(crust))
    from compiler import interp
    ops56 = interp.load_module((HERE / "vault_op56.crust").read_text())
    op9 = interp.load_module((HERE / "vault_op9.crust").read_text())
    rows = cases()
    want = [crust_model(lambda *x: interp.call(ops56, *x), lambda *x: interp.call(op9, *x), *row) for row in rows]
    lines = [f"  {'show2' if kind == 'settle' else 'show1'} ({kind} ⟨{', '.join(map(str, s))}⟩ {' '.join(map(str, a))})"
             for kind, s, a in rows]
    text = (EVIDENCE / f"{MODEL}.lean").read_text() + f"\nopen {MODEL}\n" + SHOW
    for i in range(0, len(lines), 100):
        text += "\n#eval do\n" + "\n".join(lines[i:i + 100]) + "\n"
    with TemporaryDirectory(prefix="evidence-") as tmp:
        (Path(tmp) / "Compare.lean").write_text(text)
        done = subprocess.run([lean, "Compare.lean"], cwd=tmp, capture_output=True, text=True, timeout=600)
    got = [None if x == "none" else [int(n) for n in x.split()]
           for x in done.stdout.splitlines() if x == "none" or x.replace(" ", "").isdigit()]
    if done.returncode or len(got) != len(rows):
        return len(rows), 0, f"Lean gave {len(got)} answers for {len(rows)} cases"
    for row, w, g in zip(rows, want, got):
        if w != g:
            return len(rows), 0, f"{row[0]} {row[1]} {row[2]}: Crust {w}, Lean {g}"
    return len(rows), sum(w is not None for w in want), None


def run(*command):
    done = subprocess.run([sys.executable, *map(str, command)], cwd=ROOT, capture_output=True, text=True,
                          env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"))
    return done.returncode == 0, (done.stdout + done.stderr).strip().splitlines()


def antt_check(exe, lib, svm):
    """(passed, last line) for this repository's own AnTT proofs."""
    if not shutil.which(exe):
        raise CannotRun(f"--antt: {exe} is not an executable")
    for path, flag in ((lib, "--antt-lib"), (svm, "--svm-antt")):
        if not (Path(path) / "antt-project.json").is_file():
            raise CannotRun(f"{flag}: no antt-project.json in {path}")
    # The layout README.md describes. Both project files find their libraries by relative path.
    with TemporaryDirectory(prefix="evidence-antt-") as tmp:
        tree, here = Path(tmp), Path(tmp) / "percolator-antt"
        (tree / "rattle-src/rattle/antt").mkdir(parents=True)
        (tree / "rattle-src/rattle/antt/lib").symlink_to(Path(lib).resolve())
        shutil.copytree(svm, tree / "svm-antt", ignore=shutil.ignore_patterns(".git", ".antt-cache"))
        shutil.copytree(ROOT / "src", here / "src")
        shutil.copy(ROOT / "antt-project.json", here)
        done = subprocess.run([str(Path(shutil.which(exe)).resolve()), "check", "--no-cache", "--memory-limit", "3GiB", "src"],
                              cwd=here, capture_output=True, text=True)
    lines = (done.stdout + done.stderr).strip().splitlines() or ["no output"]
    # antt: 0 accepted, 1 refused, anything else is not a verdict.
    if done.returncode not in (0, 1) or lines[-1].startswith("antt: "):
        raise CannotRun(f"antt gave no verdict (exit {done.returncode}): {lines[-1][:300]}")
    return done.returncode == 0, lines[-1].strip()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--crust-home", help="an existing Crust checkout at the pinned commit")
    ap.add_argument("--anton-home", help="an existing Anton checkout at the pinned commit")
    ap.add_argument("--lean", help=f"a Lean {LEAN} executable")
    ap.add_argument("--antt", help="an antt executable: also re-check the AnTT proofs in src/")
    ap.add_argument("--antt-lib", default=ROOT.parent / "rattle-src/rattle/antt/lib",
                    help="AnTT's lib folder (default: %(default)s)")
    ap.add_argument("--svm-antt", default=ROOT.parent / "svm-antt", help="an svm-antt checkout (default: %(default)s)")
    ap.add_argument("--out", type=Path, help="also write the report to this file")
    args = ap.parse_args()
    began, spent, state = time.perf_counter(), {}, []

    def timed(label, work, *rest):
        start = time.perf_counter()
        try:
            return work(*rest)
        finally:
            spent[label] = time.perf_counter() - start

    try:
        crust = timed("get tools", checkout, "Crust", args.crust_home)
        start = time.perf_counter()
        anton = checkout("Anton", args.anton_home)
        spent["get tools"] += time.perf_counter() - start
        lean = find_lean(args.lean)
        # None of these reads what another one writes, so they run side by side.
        with TemporaryDirectory(prefix="evidence-") as tmp, ThreadPoolExecutor() as pool:
            jobs = [pool.submit(timed, *job) for job in (
                ("proofs", proofs, anton, lean),
                ("fixtures", lambda: (run("tools/gen_abi.py", "--check"), run("tools/check_op9_fixture.py", "--check"))),
                ("replay", run, HERE / "verify_op9_receipts.py", "--crust-home", crust, "--out-dir", Path(tmp) / "receipts"),
                ("model comparison", models_agree, crust, lean))]
            if args.antt:
                jobs.append(pool.submit(timed, "AnTT", antt_check, args.antt, args.antt_lib, args.svm_antt))
            rules, fixtures, lanes, (compared, accepted, differs), *rest = [job.result() for job in jobs]
            antt = rest[0] if rest else None
    except CannotRun as e:
        print(f"Evidence Check: no verdict. {e}", file=sys.stderr)
        return 2

    def mark(ok):
        state.append(ok)
        return PASS if ok else FAIL

    matched = sum(line.endswith(": matched") for line in lanes[1])
    out = ["# Percolator Evidence Check", "",
           f"Source: `{git('rev-parse', '--short=12', 'HEAD', cwd=ROOT)}`"
           + (" with local changes" if git("status", "--porcelain", cwd=ROOT) else "")
           + f". Crust `{TOOLS['Crust'][1][:12]}`, Anton `{TOOLS['Anton'][1][:12]}`, Lean {LEAN}.", "",
           "## 1. Proofs", "",
           f"Vault withdrawal queue, checked by the Lean kernel through Anton. These are about a Lean model "
           f"(`crust/evidence/{MODEL}.lean`), not the deployed program.", "",
           "PASS means that the Lean statement under the rule in `crust/evidence/SPEC.md` is proved. No tool checks that the "
           "English says the same: that is for a reader.", "",
           "| Rule | Result |", "| --- | --- |"]
    for name, text, why in rules:
        out.append(f"| {text[0].upper() + text[1:].rstrip('.')} (`{name}`) | {mark(why is None)}{'' if why is None else ': ' + why} |")
    out += ["", "AnTT proofs in `src/`: " + (f"{mark(antt[0])}, re-checked now. `{antt[1]}`" if antt else
            f"{MISSING} here. Pass `--antt` to re-check them; README.md records the last full check.")]
    out += ["", "## 2. Local execution", "", "| Check | Result |", "| --- | --- |",
            f"| ABI fixtures match their generator | {mark(fixtures[0][0])} |",
            f"| Op 9 settle fixture agrees with an independent derivation | {mark(fixtures[1][0])} |",
            f"| Crust replays its seven models against the recorded receipts | {mark(lanes[0])}, {matched} of 7"
            + ("" if lanes[0] else f". Run `crust/verify_op9_receipts.py` for the reason") + " |",
            f"| The proved Lean model and the Crust model give the same answer | {mark(differs is None)}, "
            + (f"{compared} cases, {accepted} accepted and {compared - accepted} refused by both" if differs is None else differs) + " |",
            f"| Compiled programs in LiteSVM | {MISSING} here. `crust/lifecycle-replay-receipt.json` records an earlier run |"]
    out += ["", "## 3. Not settled by this check", "",
            "- **The deployed program.** Nothing here proves anything about sBPF bytecode.",
            "- **Whether the models match the handlers.** The Lean, Crust and AnTT models were each written by reading "
            "source. Fixtures and the comparison above test that; they do not prove it.",
            "- **NAV.** It is an input. How the vault values its portfolio is not modeled.",
            "- **Accounts and the token transfer.** Signers, owners, PDAs and the Core CPI are outside the proofs in the "
            "table.",
            "- **The rules themselves.** An agent drafted them, and no Percolator maintainer has reviewed them.", "",
            "## Pick the next rule", "",
            "Add a sentence and its Lean statement to `crust/evidence/SPEC.md` and a theorem of the same name, then run "
            "this again. Until it is proved it shows as a failure.", "",
            "Time: " + ", ".join(f"{k} {v:.1f}s" for k, v in spent.items()) + f". Side by side, {time.perf_counter() - began:.1f}s in all.", ""]
    report = "\n".join(out)
    print(report)
    if args.out:
        args.out.write_text(report)
    return 0 if all(state) else 1


if __name__ == "__main__":
    if not sys.flags.utf8_mode:
        # Windows reads text as cp1252 by default. Start again in UTF-8, for the tools this calls too.
        sys.exit(subprocess.run([sys.executable, "-X", "utf8", *sys.argv], env=dict(os.environ, PYTHONUTF8="1")).returncode)
    sys.exit(main())
