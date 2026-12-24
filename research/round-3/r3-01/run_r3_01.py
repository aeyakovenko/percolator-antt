#!/usr/bin/env python3
"""R3-01 joint invariant reference model: offline replay and receipt.

Runs research/round-3/r3-01/joint_model.crust through the Crust interpreter and the
generated Python backend (both must agree), replays the hand-written fixtures, checks
an independent Python transcription of the model on every fixture step and on a bounded
exhaustive enumeration of reachable states, and (unless --skip-programs) compiles and
proves the two single-program ledgers with `crust program` (Z3).

Writes one deterministic JSON receipt to stdout. Exit 0 only if every check holds.
Offline only: no network, no keys, no runtime, no deployed program.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
SOURCE = HERE / "joint_model.crust"
FIXTURES = HERE / "fixtures.json"
PROGRAMS = {"pool_ledger": HERE / "pool_ledger.crust", "market_ledger": HERE / "market_ledger.crust"}
DEFAULT_PIN = "c8009ac2f029bca4f25b2b2aa874b8e5f329ecc9"  # Solizardking/Crust main, 2026-12-24
U64_MAX = (1 << 64) - 1
FIELDS = ("pool_cash", "pool_issued", "market_held", "market_seen_issued")


class Failure(Exception):
    pass


def check(ok, message):
    if not ok:
        raise Failure(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def git(path, *args):
    return subprocess.check_output(["git", "-C", str(path), *args], text=True, stderr=subprocess.DEVNULL).strip()


# ---- independent oracle: plain Python transcription of joint_model.crust -------------

def o_error(kind, amount, pc, pi, mh, ms):
    if not 1 <= kind <= 8:
        return 1
    if kind == 5:
        return 0
    if amount == 0:
        return 2
    if kind == 1:
        return 6 if pc > U64_MAX - amount or pi > U64_MAX - amount else 0
    if kind in (2, 8):
        return 3 if amount > pc else 5 if amount > pi else 0
    if kind in (3, 6):
        if amount > pc:
            return 3
        if mh > U64_MAX - amount:
            return 6
        return 7 if kind == 3 and mh + amount > ms else 0
    if kind in (4, 7):
        if amount > mh:
            return 4
        if pc > U64_MAX - amount:
            return 6
        return 7 if kind == 4 and pc + amount > pi else 0
    return 1


def o_step(kind, amount, state):
    pc, pi, mh, ms = state
    err = o_error(kind, amount, pc, pi, mh, ms)
    if err:
        return err, tuple(state)
    if kind == 1:
        return 0, (pc + amount, pi + amount, mh, ms + amount)
    if kind == 2:
        return 0, (pc - amount, pi - amount, mh, ms - amount)
    if kind == 3:
        return 0, (pc - amount, pi, mh + amount, ms)
    if kind == 4:
        return 0, (pc + amount, pi, mh - amount, ms)
    if kind == 6:
        return 0, (pc - amount, pi, mh, ms)
    if kind == 7:
        return 0, (pc, pi, mh - amount, ms)
    if kind == 8:
        return 0, (pc - amount, pi - amount, mh, ms)
    return 0, tuple(state)


def o_joint(s):
    pc, pi, mh, ms = s
    return pc <= pi and mh == pi - pc and ms == pi


def o_pool_local(s):
    return s[0] <= s[1]


def o_market_local(s):
    return s[2] <= s[3]


# ---- Crust backends -------------------------------------------------------------------

def load_backends(home, out):
    generated = out / "joint_model_compiled.py"
    subprocess.run([sys.executable, "-m", "compiler", "compile", str(SOURCE), "--target", "python",
                    "--out", str(generated)], cwd=home, check=True, stdout=subprocess.DEVNULL)
    sys.path.insert(0, str(home))
    from compiler import interp
    module = interp.load_module(SOURCE.read_text(encoding="utf-8"))
    namespace = {}
    exec(compile(generated.read_bytes().replace(b"\r\n", b"\n"), str(generated), "exec"), namespace)

    def call(name, *values):
        a = interp.call(module, name, *values)
        b = namespace[name](*values)
        check(type(a) is type(b) and a == b, "backend divergence: " + name)
        return a
    return call, sha(generated.read_bytes().replace(b"\r\n", b"\n"))


def c_step(call, kind, amount, state):
    args = (kind, amount, *state)
    err = call("step_error", *args)
    post = tuple(call(name, *args) for name in
                 ("next_pool_cash", "next_pool_issued", "next_market_held", "next_market_seen_issued"))
    return err, post


def c_flags(call, state):
    pc, pi, mh, ms = state
    return {"joint_ok": call("joint_ok", pc, pi, mh, ms),
            "pool_local_ok": call("pool_local_ok", pc, pi),
            "market_local_ok": call("market_local_ok", mh, ms)}


def run_programs(home, out_root):
    results = {}
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    for name, src in PROGRAMS.items():
        out = out_root / name
        proc = subprocess.run([sys.executable, "-m", "crustcli", "program", str(src), "--out-dir", str(out), "--json"],
                              cwd=home, env=env, capture_output=True, text=True)
        receipts = sorted(out.glob("*.proof.json"))
        check(len(receipts) == 1, f"{name}: no proof receipt (exit {proc.returncode}): {proc.stderr[-400:]}")
        receipt = json.loads(receipts[0].read_text())
        elfs = sorted(out.glob("*.so"))
        elf = elfs[0] if len(elfs) == 1 else out / "missing.so"
        rules = [{"instruction": r["instruction"], "rule": r["rule"], "status": r["status"]} for r in receipt["rules"]]
        results[name] = {
            "exit_code": proc.returncode,
            "status": receipt["status"],
            "bytes_status": receipt["bytes"]["status"],
            "source_sha256": sha(src.read_bytes()),
            "receipt_source_sha256": receipt["source_sha256"],
            "elf_sha256": sha(elf.read_bytes()) if elf.exists() else None,
            "elf_bytes": elf.stat().st_size if elf.exists() else None,
            "z3": receipt["toolchain"].get("z3"),
            "compiler_sha256": receipt["toolchain"].get("compiler_sha256"),
            "rules": rules,
            "rules_proved": sum(r["status"] == "proved" for r in rules),
            "rules_total": len(rules),
            "limits": receipt.get("limits", []),
        }
        check(receipt["source_sha256"] == results[name]["source_sha256"], name + ": receipt source hash mismatch")
        check(proc.returncode == 0 and receipt["status"] == "proved" and all(r["status"] == "proved" for r in rules),
              name + ": not every rule is proved")
    return results


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--crust-home", type=Path, required=True, help="clean Solizardking/Crust checkout")
    p.add_argument("--crust-pin", default=DEFAULT_PIN)
    p.add_argument("--allow-unpinned-local-tree", action="store_true",
                   help="developer-only; the receipt is labeled unpinned")
    p.add_argument("--skip-programs", action="store_true",
                   help="skip the Z3 single-program proofs (receipt records them as not run)")
    a = p.parse_args()
    home = a.crust_home.resolve()
    try:
        rev = git(home, "rev-parse", "HEAD")
        clean = not git(home, "status", "--porcelain")
    except subprocess.CalledProcessError:
        rev, clean = None, False
    pinned = rev == a.crust_pin and clean
    check(pinned or a.allow_unpinned_local_tree, "use the pinned, clean Crust checkout (or --allow-unpinned-local-tree)")

    fixtures_raw = FIXTURES.read_bytes()
    fx = json.loads(fixtures_raw)
    trace_results = []
    counts = {"trace_steps": 0, "accepted_steps": 0, "rejected_steps": 0, "faulty_steps_detected": 0}
    with TemporaryDirectory(prefix="crust-r3-01-") as tmp:
        tmp = Path(tmp)
        call, generated_sha = load_backends(home, tmp)
        for trace in fx["traces"]:
            state = tuple(trace.get("start", fx["initial"]))
            if trace["id"].startswith("receiving-ledger"):
                check(not o_joint(state), trace["id"] + ": start should violate J")
            else:
                check(o_joint(state), trace["id"] + ": start violates J")
            rows = []
            for item in trace["steps"]:
                kind, amount = item["step"]
                err, post = c_step(call, kind, amount, state)
                o_err, o_post = o_step(kind, amount, state)
                check((err, post) == (o_err, o_post), f"{trace['id']}: Crust {(err, post)} vs oracle {(o_err, o_post)}")
                exp = item["expect"]
                check(err == exp["error"] and list(post) == exp["state"],
                      f"{trace['id']} step {[kind, amount]}: got {(err, list(post))}, expected {(exp['error'], exp['state'])}")
                flags = c_flags(call, post)
                check(flags == {"joint_ok": o_joint(post), "pool_local_ok": o_pool_local(post),
                                "market_local_ok": o_market_local(post)}, trace["id"] + ": flag divergence")
                for key in ("joint_ok", "pool_local_ok", "market_local_ok"):
                    if key in exp:
                        check(flags[key] == exp[key], f"{trace['id']}: {key} got {flags[key]}")
                if kind <= 5:
                    check(flags["joint_ok"] == c_flags(call, state)["joint_ok"],
                          f"{trace['id']}: permitted step changed J")
                counts["trace_steps"] += 1
                counts["accepted_steps" if err == 0 else "rejected_steps"] += 1
                if kind >= 6 and err == 0 and not flags["joint_ok"]:
                    counts["faulty_steps_detected"] += 1
                rows.append({"step": [kind, amount], "error": err, "state": list(post), **flags})
                state = post
            trace_results.append({"id": trace["id"], "steps": rows})

        # Bounded exhaustive enumeration of states reachable by permitted steps.
        b = fx["bounded_exploration"]
        max_value, max_amount = b["max_value"], b["max_amount"]
        start = tuple(fx["initial"])
        seen, frontier = {start}, [start]
        transitions = 0
        rejected_in_bounds = 0
        while frontier:
            state = frontier.pop()
            for kind in range(1, 6):
                for amount in ([0] if kind == 5 else range(0, max_amount + 1)):
                    err, post = c_step(call, kind, amount, state)
                    check((err, post) == o_step(kind, amount, state), "exploration: Crust vs oracle")
                    if err:
                        rejected_in_bounds += 1
                        check(post == state, "exploration: rejected step changed state")
                        continue
                    if max(post) > max_value:
                        continue
                    transitions += 1
                    flags = c_flags(call, post)
                    check(flags["joint_ok"] and flags["pool_local_ok"] and flags["market_local_ok"],
                          f"exploration: invariant broken by {[kind, amount]} from {state} to {post}")
                    if post not in seen:
                        seen.add(post)
                        frontier.append(post)
        # Faulty steps from every reachable state: each must break J while both local checks still hold.
        faulty = {"attempted": 0, "broke_joint": 0, "kept_both_local": 0, "rejected_by_guard": 0}
        for state in sorted(seen):
            for kind in (6, 7, 8):
                for amount in range(1, max_amount + 1):
                    err, post = c_step(call, kind, amount, state)
                    check((err, post) == o_step(kind, amount, state), "faulty: Crust vs oracle")
                    if err:
                        faulty["rejected_by_guard"] += 1
                        continue
                    faulty["attempted"] += 1
                    flags = c_flags(call, post)
                    faulty["broke_joint"] += not flags["joint_ok"]
                    faulty["kept_both_local"] += flags["pool_local_ok"] and flags["market_local_ok"]
        check(faulty["attempted"] > 0 and faulty["broke_joint"] == faulty["attempted"],
              "faulty steps: some single-sided step did not break J")
        check(faulty["kept_both_local"] == faulty["attempted"],
              "faulty steps: a local check caught a single-sided step")

        programs = None if a.skip_programs else run_programs(home, tmp / "programs")

    receipt = {
        "schema": "crust-r3/joint-invariant-receipt/v1",
        "slot": "R3-01",
        "status": "proposed research, not funded or activated",
        "upstream_reference": "https://github.com/aeyakovenko/lean-svm/issues/248",
        "crust_pin": a.crust_pin,
        "crust_checkout_revision": rev,
        "crust_checkout_clean": clean,
        "crust_checkout_pin_verified": pinned,
        "python": platform.python_version(),
        "sources": {p.name: sha(p.read_bytes()) for p in [SOURCE, *PROGRAMS.values(), FIXTURES, Path(__file__)]},
        "generated_python_sha256": generated_sha,
        "backends_agree": "interpreter and generated Python agreed on every call",
        "fixture_counts": counts,
        "traces": trace_results,
        "bounded_exploration": {
            "max_value": max_value, "max_amount": max_amount,
            "reachable_states": len(seen),
            "permitted_transitions_checked": transitions,
            "rejected_steps_checked": rejected_in_bounds,
            "joint_invariant_held_everywhere": True,
            "exhaustive_only_within_bounds": True,
        },
        "faulty_single_sided_steps": faulty,
        "single_program_proofs": programs if programs is not None else "not run (--skip-programs)",
        "evidence_kind": {
            "single_program": "Z3 proofs over the compiled sBPF of each ledger program, for every input, of the rules written in it",
            "joint_state": "finite fixture replay plus bounded exhaustive enumeration in the Crust interpreter and generated Python; not a theorem",
        },
        "not_established": [
            "No theorem about upstream Percolator, Lean-SVM or any deployed program.",
            "No statement about actual CPI behavior, runtime account rules, signers or reentrancy.",
            "The joint step is modeled as one atomic function; Crust program syntax cannot call another program.",
            "Bounded enumeration is exhaustive only inside the stated bounds.",
        ],
    }
    print(json.dumps(receipt, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Failure as e:
        print("FAIL: " + str(e), file=sys.stderr)
        sys.exit(1)
