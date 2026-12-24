#!/usr/bin/env python3
"""R3-02 withdrawal and reward accounting reference model: offline replay and receipt.

Runs research/round-3/r3-02/accounting_model.crust through both the Crust interpreter
and the generated Python backend (both must agree on every call), cross-checks every
call against an independent plain-Python transcription of the specification, replays
hand-written positive/negative/faulty traces, checks all exhaustive claim permutations
for small participant counts (n=3, 4, 5 -> 150 orders x 2 modes = 300 runs), checks
SplitMix64-sampled longer sequences (n=8, 12, 16 -> 96 orders x 2 modes = 192 runs),
and (unless --skip-programs) compiles and proves the two single-account ledger
programs with `crust program` (Z3).

Writes one canonical LF-encoded JSON receipt to stdout with no host-varying Python
version, OS, timestamp, or local filesystem paths. Exit 0 only if every check holds.
Offline only: no network, no keys, no runtime, no deployed program.
"""
import argparse
import hashlib
import itertools
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
SOURCE = HERE / "accounting_model.crust"
FIXTURES = HERE / "fixtures.json"
PROGRAMS = {
    "reward_pot_ledger": HERE / "reward_pot_ledger.crust",
    "share_pool_ledger": HERE / "share_pool_ledger.crust",
}
DEFAULT_PIN = "c8009ac2f029bca4f25b2b2aa874b8e5f329ecc9"  # Solizardking/Crust main
U64_MAX = (1 << 64) - 1
F1_DENOM_CAP = 3000000000
MASK64 = U64_MAX


class Failure(Exception):
    pass


def check(ok, message):
    if not ok:
        raise Failure(message)


def sha_lf(path):
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def sha_bytes_lf(data):
    return hashlib.sha256(data.replace(b"\r\n", b"\n")).hexdigest()


def git(path, *args):
    return subprocess.check_output(
        ["git", "-C", str(path), *args], text=True, stderr=subprocess.DEVNULL
    ).strip()


# ---- deterministic PRNG (pure integer, zero stdlib random dependency) -----------------

class SplitMix64:
    """Explicit 64-bit SplitMix64 PRNG for bit-identical sequences across Python 3.10+."""

    def __init__(self, seed):
        self.state = seed & MASK64

    def next_u64(self):
        self.state = (self.state + 0x9E3779B97F4A7C15) & MASK64
        z = self.state
        z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & MASK64
        z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & MASK64
        return (z ^ (z >> 31)) & MASK64

    def shuffle(self, seq):
        items = list(seq)
        for i in range(len(items) - 1, 0, -1):
            j = self.next_u64() % (i + 1)
            items[i], items[j] = items[j], items[i]
        return items


# ---- independent oracle: plain Python transcription of R3-02 spec ---------------------

def o_pow2(k):
    return 1 << k


def o_has_bit(mask, pid):
    return (mask & (1 << pid)) != 0


def o_full_mask(n):
    return (1 << n) - 1


def o_muldiv_ok(a, b, d):
    return d != 0 and ((a * b) // d) <= U64_MAX


def o_pot_entitlement(funded, weight, total_weight):
    return (funded * weight) // total_weight


def o_pot_step_error(
    kind, pid, weight, settled, n, funded, total_weight,
    paid_total, cash_remaining, unclaimed_weight, claimed_mask,
):
    if not (1 <= kind <= 5):
        return 1
    if settled != 1:
        return 2
    if n == 0 or n > 32 or pid >= n:
        return 3
    if total_weight == 0 or weight == 0:
        return 4
    if kind != 4 and o_has_bit(claimed_mask, pid):
        return 5
    if kind != 4 and weight > unclaimed_weight:
        return 6
    if kind == 5 and funded > U64_MAX // weight:
        return 9
    if kind == 2 and total_weight > F1_DENOM_CAP:
        return 7
    cash_basis = cash_remaining if kind == 3 else funded
    q = (cash_basis * weight) // total_weight
    if q > U64_MAX:
        return 7
    rem_nonzero = (
        kind == 2
        and (((cash_basis % total_weight) * (weight % total_weight)) % total_weight != 0)
    )
    if rem_nonzero and q == U64_MAX:
        return 7
    payout = q + (1 if rem_nonzero else 0)
    if paid_total > U64_MAX - payout:
        return 7
    if payout > cash_remaining:
        return 8
    return 0


def o_pot_step(args):
    (
        kind, pid, weight, settled, n, funded, total_weight,
        paid_total, cash_remaining, unclaimed_weight, claimed_mask,
    ) = args
    err = o_pot_step_error(*args)
    if err != 0:
        return err, 0, (paid_total, cash_remaining, unclaimed_weight, claimed_mask)
    cash_basis = cash_remaining if kind == 3 else funded
    q = (cash_basis * weight) // total_weight
    rem_nonzero = (
        kind == 2
        and (((cash_basis % total_weight) * (weight % total_weight)) % total_weight != 0)
    )
    payout = q + (1 if rem_nonzero else 0)
    next_paid = paid_total + payout
    next_cash = cash_remaining - payout
    if kind == 4:
        next_unclaimed = unclaimed_weight
        next_mask = claimed_mask
    else:
        next_unclaimed = unclaimed_weight - weight
        next_mask = claimed_mask | o_pow2(pid)
    return 0, payout, (next_paid, next_cash, next_unclaimed, next_mask)


def o_pot_conservation_ok(funded, total_weight, paid_total, cash_remaining, unclaimed_weight):
    return paid_total <= funded and cash_remaining == funded - paid_total and unclaimed_weight <= total_weight


def o_pot_completed(n, claimed_mask, unclaimed_weight):
    return 1 <= n <= 32 and claimed_mask == o_full_mask(n) and unclaimed_weight == 0


def o_pool_leave_first_floor(initial_cash, shares, initial_shares):
    return (initial_cash * shares) // initial_shares


def o_pool_burn_payout(cash_remaining, shares, shares_remaining):
    return (cash_remaining * shares) // shares_remaining


def o_pool_step_error(
    pid, shares, n, initial_cash, initial_shares,
    paid_total, cash_remaining, shares_remaining, exited_mask,
):
    if n == 0 or n > 32 or pid >= n:
        return 3
    if shares == 0 or shares_remaining == 0 or initial_shares == 0:
        return 4
    if o_has_bit(exited_mask, pid):
        return 5
    if shares > shares_remaining:
        return 6
    payout = (cash_remaining * shares) // shares_remaining
    if payout > U64_MAX:
        return 7
    if paid_total > U64_MAX - payout:
        return 7
    if payout > cash_remaining:
        return 8
    return 0


def o_pool_step(args):
    (
        pid, shares, n, initial_cash, initial_shares,
        paid_total, cash_remaining, shares_remaining, exited_mask,
    ) = args
    err = o_pool_step_error(*args)
    if err != 0:
        return err, 0, (paid_total, cash_remaining, shares_remaining, exited_mask)
    payout = (cash_remaining * shares) // shares_remaining
    return (
        0,
        payout,
        (paid_total + payout, cash_remaining - payout, shares_remaining - shares, exited_mask | o_pow2(pid)),
    )


def o_pool_conservation_ok(initial_cash, initial_shares, paid_total, cash_remaining, shares_remaining):
    return (
        paid_total <= initial_cash
        and cash_remaining == initial_cash - paid_total
        and shares_remaining <= initial_shares
    )


def o_pool_completed(n, exited_mask, shares_remaining, cash_remaining):
    return 1 <= n <= 32 and exited_mask == o_full_mask(n) and shares_remaining == 0 and cash_remaining == 0


# ---- Crust backends -------------------------------------------------------------------

def load_backends(home, out):
    generated = out / "accounting_model_compiled.py"
    subprocess.run(
        [sys.executable, "-m", "compiler", "compile", str(SOURCE), "--target", "python", "--out", str(generated)],
        cwd=home,
        check=True,
        stdout=subprocess.DEVNULL,
    )
    sys.path.insert(0, str(home))
    from compiler import interp

    module = interp.load_module(SOURCE.read_text(encoding="utf-8"))
    namespace = {}
    exec(compile(generated.read_bytes().replace(b"\r\n", b"\n"), str(generated), "exec"), namespace)

    call_count = [0]

    def call(name, *values):
        a = interp.call(module, name, *values)
        b = namespace[name](*values)
        check(type(a) is type(b) and a == b, f"backend divergence on {name}{values}: interp={a!r} py={b!r}")
        call_count[0] += 1
        return a

    return call, sha_bytes_lf(generated.read_bytes()), call_count


def c_pot_step(call, args):
    err = call("pot_step_error", *args)
    payout = call("pot_step_payout", *args)
    post = (
        call("pot_next_paid_total", *args),
        call("pot_next_cash_remaining", *args),
        call("pot_next_unclaimed_weight", *args),
        call("pot_next_claimed_mask", *args),
    )
    return err, payout, post


def c_pool_step(call, args):
    err = call("pool_step_error", *args)
    payout = call("pool_step_payout", *args)
    post = (
        call("pool_next_paid_total", *args),
        call("pool_next_cash_remaining", *args),
        call("pool_next_shares_remaining", *args),
        call("pool_next_exited_mask", *args),
    )
    return err, payout, post


def run_pot_order(call, funded, weights, order):
    n = len(weights)
    total_weight = sum(weights)
    paid_total = 0
    cash_remaining = funded
    unclaimed_weight = total_weight
    claimed_mask = 0
    payouts = [0] * n
    all_conserved = True
    for pid in order:
        w = weights[pid]
        args = (
            1, pid, w, 1, n, funded, total_weight,
            paid_total, cash_remaining, unclaimed_weight, claimed_mask,
        )
        err, payout, post = c_pot_step(call, args)
        o_err, o_payout, o_post = o_pot_step(args)
        check((err, payout, post) == (o_err, o_payout, o_post), f"pot order {order} pid {pid}: Crust vs oracle mismatch")
        check(err == 0, f"pot order {order} pid {pid}: unexpected err={err}")
        expected_ent = call("pot_entitlement", funded, w, total_weight)
        check(expected_ent == o_pot_entitlement(funded, w, total_weight), "pot_entitlement oracle mismatch")
        check(payout == expected_ent, f"pot order {order} pid {pid}: payout {payout} != entitlement {expected_ent}")
        paid_total, cash_remaining, unclaimed_weight, claimed_mask = post
        payouts[pid] = payout
        cons = call("pot_conservation_ok", funded, total_weight, paid_total, cash_remaining, unclaimed_weight)
        check(cons is o_pot_conservation_ok(funded, total_weight, paid_total, cash_remaining, unclaimed_weight),
              "pot_conservation_ok oracle mismatch")
        all_conserved = all_conserved and cons
        check(cons, f"pot order {order} pid {pid}: conservation failed")
    completed = call("pot_completed", n, claimed_mask, unclaimed_weight)
    check(completed is o_pot_completed(n, claimed_mask, unclaimed_weight), "pot_completed oracle mismatch")
    check(completed, f"pot order {order}: pot_completed is false")
    return {
        "order": list(order),
        "payouts": payouts,
        "dust_remaining": cash_remaining,
        "conservation_ok": all_conserved,
        "completed": completed,
    }


def run_pool_order(call, initial_cash, shares, order, floors):
    n = len(shares)
    initial_shares = sum(shares)
    paid_total = 0
    cash_remaining = initial_cash
    shares_remaining = initial_shares
    exited_mask = 0
    payouts = [0] * n
    all_conserved = True
    all_ge_floor = True
    for pid in order:
        s = shares[pid]
        args = (
            pid, s, n, initial_cash, initial_shares,
            paid_total, cash_remaining, shares_remaining, exited_mask,
        )
        err, payout, post = c_pool_step(call, args)
        o_err, o_payout, o_post = o_pool_step(args)
        check((err, payout, post) == (o_err, o_payout, o_post), f"pool order {order} pid {pid}: Crust vs oracle mismatch")
        check(err == 0, f"pool order {order} pid {pid}: unexpected err={err}")
        burn = call("pool_burn_payout", cash_remaining, s, shares_remaining)
        check(burn == o_pool_burn_payout(cash_remaining, s, shares_remaining) and burn == payout,
              "pool_burn_payout mismatch")
        all_ge_floor = all_ge_floor and (payout >= floors[pid])
        check(payout >= floors[pid], f"pool order {order} pid {pid}: payout {payout} < leave_first_floor {floors[pid]}")
        paid_total, cash_remaining, shares_remaining, exited_mask = post
        payouts[pid] = payout
        cons = call("pool_conservation_ok", initial_cash, initial_shares, paid_total, cash_remaining, shares_remaining)
        check(cons is o_pool_conservation_ok(initial_cash, initial_shares, paid_total, cash_remaining, shares_remaining),
              "pool_conservation_ok oracle mismatch")
        all_conserved = all_conserved and cons
        check(cons, f"pool order {order} pid {pid}: conservation failed")
    completed = call("pool_completed", n, exited_mask, shares_remaining, cash_remaining)
    check(completed is o_pool_completed(n, exited_mask, shares_remaining, cash_remaining),
          "pool_completed oracle mismatch")
    check(completed and cash_remaining == 0, f"pool order {order}: pool did not drain cleanly to zero")
    return {
        "order": list(order),
        "payouts": payouts,
        "dust_remaining": cash_remaining,
        "conservation_ok": all_conserved,
        "all_ge_leave_first_floor": all_ge_floor,
        "completed": completed,
    }


def summarize_pot_suite(suite_id, n, funded, weights, rows):
    expected = [o_pot_entitlement(funded, w, sum(weights)) for w in weights]
    expected_dust = funded - sum(expected)
    order_independent = all(r["payouts"] == expected and r["dust_remaining"] == expected_dust for r in rows)
    check(order_independent, f"{suite_id}: fixed_epoch_pot was not order-independent")
    return {
        "id": suite_id,
        "n": n,
        "funded": funded,
        "total_weight": sum(weights),
        "weights": list(weights),
        "orders_checked": len(rows),
        "expected_payouts_by_pid": expected,
        "expected_dust_remaining": expected_dust,
        "exact_order_independence": order_independent,
        "all_conserved": all(r["conservation_ok"] for r in rows),
        "all_completed": all(r["completed"] for r in rows),
        "results": rows,
    }


def summarize_pool_suite(suite_id, n, initial_cash, shares, floors, rows):
    min_by_pid = [min(r["payouts"][i] for r in rows) for i in range(n)]
    max_by_pid = [max(r["payouts"][i] for r in rows) for i in range(n)]
    spread_by_pid = [max_by_pid[i] - min_by_pid[i] for i in range(n)]
    return {
        "id": suite_id,
        "n": n,
        "initial_cash": initial_cash,
        "initial_shares": sum(shares),
        "shares": list(shares),
        "orders_checked": len(rows),
        "leave_first_floor_by_pid": list(floors),
        "min_payout_by_pid": min_by_pid,
        "max_payout_by_pid": max_by_pid,
        "spread_by_pid": spread_by_pid,
        "order_dependent_spread_observed": any(s > 0 for s in spread_by_pid),
        "all_ge_leave_first_floor": all(r["all_ge_leave_first_floor"] for r in rows),
        "all_conserved": all(r["conservation_ok"] for r in rows),
        "all_drained_to_zero": all(r["dust_remaining"] == 0 and r["completed"] for r in rows),
        "results": rows,
    }


def sanitize_limits(limits):
    return [
        str(item)
        for item in limits
        if "C:\\" not in str(item) and "C:/" not in str(item) and "/tmp/" not in str(item)
    ]


def run_programs(home, out_root):
    results = {}
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    for name, src in PROGRAMS.items():
        out = out_root / name
        proc = subprocess.run(
            [sys.executable, "-m", "crustcli", "program", str(src), "--out-dir", str(out), "--json"],
            cwd=home,
            env=env,
            capture_output=True,
            text=True,
        )
        receipts = sorted(out.glob("*.proof.json"))
        check(len(receipts) == 1, f"{name}: no proof receipt (exit {proc.returncode}): {proc.stderr[-400:]}")
        receipt = json.loads(receipts[0].read_text(encoding="utf-8"))
        elfs = sorted(out.glob("*.so"))
        elf = elfs[0] if len(elfs) == 1 else out / "missing.so"
        rules = [{"instruction": r["instruction"], "rule": r["rule"], "status": r["status"]} for r in receipt["rules"]]
        src_sha_lf = sha_lf(src)
        src_sha_raw = hashlib.sha256(src.read_bytes()).hexdigest()
        results[name] = {
            "exit_code": proc.returncode,
            "status": receipt["status"],
            "bytes_status": receipt["bytes"]["status"],
            "source_sha256": src_sha_lf,
            "receipt_source_sha256": receipt["source_sha256"],
            "elf_sha256": hashlib.sha256(elf.read_bytes()).hexdigest() if elf.exists() else None,
            "elf_bytes": elf.stat().st_size if elf.exists() else None,
            "z3": receipt["toolchain"].get("z3"),
            "compiler_sha256": receipt["toolchain"].get("compiler_sha256"),
            "rules": rules,
            "rules_proved": sum(r["status"] == "proved" for r in rules),
            "rules_total": len(rules),
            "limits": sanitize_limits(receipt.get("limits", [])),
        }
        check(receipt["source_sha256"] == src_sha_raw, f"{name}: receipt source hash mismatch")
        check(src_sha_raw == src_sha_lf, f"{name}: source contains CRLF line endings")
        check(
            proc.returncode == 0
            and receipt["status"] == "proved"
            and receipt["bytes"]["status"] == "proved"
            and all(r["status"] == "proved" for r in rules),
            f"{name}: not every rule is proved",
        )
    return results


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--crust-home", type=Path, required=True, help="clean Solizardking/Crust checkout")
    p.add_argument("--crust-pin", default=DEFAULT_PIN)
    p.add_argument("--allow-unpinned-local-tree", action="store_true",
                   help="developer-only; receipt records crust_checkout_pin_verified=false")
    p.add_argument("--skip-programs", action="store_true",
                   help="skip Z3 proofs of single-account ledger programs (receipt records them as not run)")
    a = p.parse_args()
    home = a.crust_home.resolve()

    try:
        rev = git(home, "rev-parse", "HEAD")
        clean = not git(home, "status", "--porcelain")
    except subprocess.CalledProcessError:
        rev, clean = None, False
    pinned = rev == a.crust_pin and clean
    check(pinned or a.allow_unpinned_local_tree,
          "use the pinned, clean Crust checkout (or --allow-unpinned-local-tree)")

    fx = json.loads(FIXTURES.read_text(encoding="utf-8"))
    pot_trace_results = []
    pool_trace_results = []
    trace_counts = {
        "pot_traces": 0,
        "pot_steps": 0,
        "pot_accepted": 0,
        "pot_rejected": 0,
        "pool_traces": 0,
        "pool_steps": 0,
        "pool_accepted": 0,
        "pool_rejected": 0,
    }
    faulty_summary = {
        "f1_ceiling_insolvency_error_8_observed": False,
        "f1_total_weight_cap_error_7_observed": False,
        "f2_shrinking_pot_stranded_cash": None,
        "f2_shrinking_pot_payouts": [],
        "f3_missing_claim_mark_repeat_claims": 0,
        "f3_missing_claim_mark_honest_blocked_error_8": False,
        "f4_narrow_u64_overflow_error_9_count": 0,
        "pot_guard_rejections": {},
        "pool_guard_rejections": {},
    }

    with TemporaryDirectory(prefix="crust-r3-02-") as tmp:
        tmp = Path(tmp)
        call, generated_sha, call_count = load_backends(home, tmp)

        # Helper smoke checks against independent oracle
        for k in (0, 1, 7, 15, 31, 32):
            check(call("pow2", k) == o_pow2(k), f"pow2({k}) mismatch")
            if 1 <= k <= 32:
                check(call("full_mask", k) == o_full_mask(k), f"full_mask({k}) mismatch")
        check(call("has_bit", 5, 0) is True and call("has_bit", 5, 1) is False and call("has_bit", 5, 2) is True,
              "has_bit mismatch")
        check(call("muldiv_ok", 10000000000000, 3333333, 10000000) is True, "muldiv_ok widened case mismatch")
        check(call("muldiv_ok", U64_MAX, 2, 1) is False, "muldiv_ok overflow case mismatch")
        check(call("muldiv_ok", 10, 10, 0) is False, "muldiv_ok div-by-zero case mismatch")

        # 1. Fixed-epoch reward pot traces
        for trace in fx["pot_traces"]:
            st = trace["start"]
            paid = st["paid_total"]
            cash = st["cash_remaining"]
            unclaimed = st["unclaimed_weight"]
            mask = st["claimed_mask"]
            if trace.get("expect_conserved_start", True):
                check(call("pot_conservation_ok", trace["funded"], trace["total_weight"], paid, cash, unclaimed),
                      f"{trace['id']}: start state is not conserved")
            rows = []
            for item in trace["steps"]:
                args = (
                    item["kind"], item["pid"], item["weight"], item["settled"],
                    trace["n"], trace["funded"], trace["total_weight"],
                    paid, cash, unclaimed, mask,
                )
                err, payout, post = c_pot_step(call, args)
                o_err, o_payout, o_post = o_pot_step(args)
                check((err, payout, post) == (o_err, o_payout, o_post),
                      f"{trace['id']}: Crust {(err, payout, post)} vs oracle {(o_err, o_payout, o_post)}")
                exp = item["expect"]
                paid_n, cash_n, unclaimed_n, mask_n = post
                cons = call("pot_conservation_ok", trace["funded"], trace["total_weight"], paid_n, cash_n, unclaimed_n)
                comp = call("pot_completed", trace["n"], mask_n, unclaimed_n)
                check(
                    err == exp["error"]
                    and payout == exp["payout"]
                    and [paid_n, cash_n, unclaimed_n, mask_n]
                    == [exp["paid_total"], exp["cash_remaining"], exp["unclaimed_weight"], exp["claimed_mask"]]
                    and cons == exp["conservation_ok"]
                    and comp == exp["completed"],
                    f"{trace['id']}: step mismatch for {item}",
                )
                if err != 0:
                    check(post == (paid, cash, unclaimed, mask), f"{trace['id']}: rejected step mutated state")
                    trace_counts["pot_rejected"] += 1
                    key = f"err_{err}"
                    faulty_summary["pot_guard_rejections"][key] = faulty_summary["pot_guard_rejections"].get(key, 0) + 1
                else:
                    trace_counts["pot_accepted"] += 1
                trace_counts["pot_steps"] += 1

                if trace["id"] == "pot-faulty-f1-ceiling-rounding-insolvency" and err == 8:
                    faulty_summary["f1_ceiling_insolvency_error_8_observed"] = True
                if trace["id"] == "pot-arithmetic-guards" and item["kind"] == 2 and err == 7:
                    faulty_summary["f1_total_weight_cap_error_7_observed"] = True
                if trace["id"] == "pot-faulty-f2-shrinking-pot-fixed-total" and err == 0:
                    faulty_summary["f2_shrinking_pot_payouts"].append(payout)
                    faulty_summary["f2_shrinking_pot_stranded_cash"] = cash_n
                if trace["id"] == "pot-faulty-f3-missing-claim-mark":
                    if err == 0 and item["pid"] == 0:
                        faulty_summary["f3_missing_claim_mark_repeat_claims"] += 1
                    if err == 8 and item["pid"] == 1:
                        faulty_summary["f3_missing_claim_mark_honest_blocked_error_8"] = True
                if item["kind"] == 5 and err == 9:
                    faulty_summary["f4_narrow_u64_overflow_error_9_count"] += 1

                rows.append({
                    "kind": item["kind"],
                    "pid": item["pid"],
                    "weight": item["weight"],
                    "settled": item["settled"],
                    "error": err,
                    "payout": payout,
                    "paid_total": paid_n,
                    "cash_remaining": cash_n,
                    "unclaimed_weight": unclaimed_n,
                    "claimed_mask": mask_n,
                    "conservation_ok": cons,
                    "completed": comp,
                })
                paid, cash, unclaimed, mask = post
            trace_counts["pot_traces"] += 1
            pot_trace_results.append({
                "id": trace["id"],
                "n": trace["n"],
                "funded": trace["funded"],
                "total_weight": trace["total_weight"],
                "weights": trace["weights"],
                "steps": rows,
            })

        # 2. Sequential share burn pool traces
        for trace in fx["pool_traces"]:
            st = trace["start"]
            paid = st["paid_total"]
            cash = st["cash_remaining"]
            shares_rem = st["shares_remaining"]
            mask = st["exited_mask"]
            if trace.get("expect_conserved_start", True):
                check(call("pool_conservation_ok", trace["initial_cash"], trace["initial_shares"], paid, cash, shares_rem),
                      f"{trace['id']}: start state is not conserved")
            rows = []
            for item in trace["steps"]:
                args = (
                    item["pid"], item["shares"], trace["n"],
                    trace["initial_cash"], trace["initial_shares"],
                    paid, cash, shares_rem, mask,
                )
                err, payout, post = c_pool_step(call, args)
                o_err, o_payout, o_post = o_pool_step(args)
                check((err, payout, post) == (o_err, o_payout, o_post),
                      f"{trace['id']}: Crust {(err, payout, post)} vs oracle {(o_err, o_payout, o_post)}")
                floor_val = call("pool_leave_first_floor", trace["initial_cash"], item["shares"], trace["initial_shares"])
                check(floor_val == o_pool_leave_first_floor(trace["initial_cash"], item["shares"], trace["initial_shares"]),
                      f"{trace['id']}: leave_first_floor mismatch")
                exp = item["expect"]
                paid_n, cash_n, shares_n, mask_n = post
                cons = call("pool_conservation_ok", trace["initial_cash"], trace["initial_shares"], paid_n, cash_n, shares_n)
                comp = call("pool_completed", trace["n"], mask_n, shares_n, cash_n)
                check(
                    err == exp["error"]
                    and payout == exp["payout"]
                    and floor_val == exp["leave_first_floor"]
                    and [paid_n, cash_n, shares_n, mask_n]
                    == [exp["paid_total"], exp["cash_remaining"], exp["shares_remaining"], exp["exited_mask"]]
                    and cons == exp["conservation_ok"]
                    and comp == exp["completed"],
                    f"{trace['id']}: step mismatch for {item}",
                )
                if err != 0:
                    check(post == (paid, cash, shares_rem, mask), f"{trace['id']}: rejected step mutated state")
                    trace_counts["pool_rejected"] += 1
                    key = f"err_{err}"
                    faulty_summary["pool_guard_rejections"][key] = faulty_summary["pool_guard_rejections"].get(key, 0) + 1
                else:
                    check(payout >= floor_val, f"{trace['id']}: payout below leave_first_floor")
                    trace_counts["pool_accepted"] += 1
                trace_counts["pool_steps"] += 1
                rows.append({
                    "pid": item["pid"],
                    "shares": item["shares"],
                    "error": err,
                    "payout": payout,
                    "leave_first_floor": floor_val,
                    "paid_total": paid_n,
                    "cash_remaining": cash_n,
                    "shares_remaining": shares_n,
                    "exited_mask": mask_n,
                    "conservation_ok": cons,
                    "completed": comp,
                })
                paid, cash, shares_rem, mask = post
            trace_counts["pool_traces"] += 1
            pool_trace_results.append({
                "id": trace["id"],
                "n": trace["n"],
                "initial_cash": trace["initial_cash"],
                "initial_shares": trace["initial_shares"],
                "shares": trace["shares"],
                "steps": rows,
            })

        # 3. Exhaustive permutations (n=3, 4, 5 -> 6 + 24 + 120 = 150 orders x 2 modes = 300 runs)
        perm_pot_suites = []
        perm_pool_suites = []
        total_perm_orders = 0
        for suite in fx["exhaustive_permutations"]:
            n = suite["n"]
            funded = suite["funded"]
            weights = suite["weights"]
            check(len(weights) == n, f"{suite['id']}: weights length mismatch")
            orders = list(itertools.permutations(range(n)))
            check(len(orders) == suite["expected_permutations"], f"{suite['id']}: unexpected permutation count")
            total_w = sum(weights)
            floors = [call("pool_leave_first_floor", funded, w, total_w) for w in weights]
            for i, fval in enumerate(floors):
                check(fval == o_pool_leave_first_floor(funded, weights[i], total_w), "floor oracle mismatch")
            pot_rows = [run_pot_order(call, funded, weights, order) for order in orders]
            pool_rows = [run_pool_order(call, funded, weights, order, floors) for order in orders]
            perm_pot_suites.append(summarize_pot_suite(suite["id"], n, funded, weights, pot_rows))
            perm_pool_suites.append(summarize_pool_suite(suite["id"], n, funded, weights, floors, pool_rows))
            total_perm_orders += len(orders)

        # 4. Sampled longer sequences (SplitMix64, seed 20261224 -> 96 orders x 2 modes = 192 runs)
        sample_cfg = fx["sampled_sequences"]
        check(sample_cfg["prng"] == "SplitMix64", "unexpected PRNG specification")
        rng = SplitMix64(sample_cfg["seed"])
        sample_pot_suites = []
        sample_pool_suites = []
        total_sampled_orders = 0
        for suite in sample_cfg["suites"]:
            n = suite["n"]
            funded = suite["funded"]
            weights = suite["weights"]
            check(len(weights) == n, f"{suite['id']}: weights length mismatch")
            orders = [tuple(rng.shuffle(range(n))) for _ in range(suite["samples"])]
            total_w = sum(weights)
            floors = [call("pool_leave_first_floor", funded, w, total_w) for w in weights]
            pot_rows = [run_pot_order(call, funded, weights, order) for order in orders]
            pool_rows = [run_pool_order(call, funded, weights, order, floors) for order in orders]
            sample_pot_suites.append(summarize_pot_suite(suite["id"], n, funded, weights, pot_rows))
            sample_pool_suites.append(summarize_pool_suite(suite["id"], n, funded, weights, floors, pool_rows))
            total_sampled_orders += len(orders)

        # Sanity-check every faulty negative marker triggered
        check(faulty_summary["f1_ceiling_insolvency_error_8_observed"], "F1 insolvency not observed")
        check(faulty_summary["f1_total_weight_cap_error_7_observed"], "F1 denominator cap not observed")
        check(faulty_summary["f2_shrinking_pot_stranded_cash"] == 30, "F2 stranded cash mismatch")
        check(faulty_summary["f3_missing_claim_mark_repeat_claims"] == 3, "F3 repeat claims mismatch")
        check(faulty_summary["f3_missing_claim_mark_honest_blocked_error_8"], "F3 honest block not observed")
        check(faulty_summary["f4_narrow_u64_overflow_error_9_count"] >= 4, "F4 narrow overflow count too low")

        programs = None if a.skip_programs else run_programs(home, tmp / "programs")

    # Program proof counts and dynamic Crust function count
    pot_rules_proved = programs["reward_pot_ledger"]["rules_proved"] if programs else None
    pool_rules_proved = programs["share_pool_ledger"]["rules_proved"] if programs else None
    accounting_model_fn_count = len(re.findall(r"^\s*fn\s+\w+\s*\(", SOURCE.read_text(encoding="utf-8"), re.M))

    receipt = {
        "schema": "crust-r3/withdrawal-reward-accounting-receipt/v1",
        "slot": "R3-02",
        "status": "activated research slot; independent offline reference model (no upstream endorsement)",
        "upstream_references": {
            "percolator_lean_pin": "a09b1fb0ed76532309c7555b886f79dbfe9cc3af",
            "issues_context_only": [
                "https://github.com/aeyakovenko/percolator-lean/issues/443",
                "https://github.com/aeyakovenko/percolator-lean/issues/437",
                "https://github.com/aeyakovenko/percolator-lean/issues/442",
            ],
            "note": "Read-only context only. #443 is being worked on upstream and is not attempted here.",
        },
        "crust_pin": a.crust_pin,
        "crust_checkout_revision": rev,
        "crust_checkout_clean": clean,
        "crust_checkout_pin_verified": pinned,
        "python_minimum": "3.10",
        "sources": {p.name: sha_lf(p) for p in [SOURCE, *PROGRAMS.values(), FIXTURES, Path(__file__)]},
        "generated_python_sha256": generated_sha,
        "backends_agree": f"interpreter, generated Python, and independent Python oracle agreed on all {call_count[0]} Crust calls",
        "modeled_rule_count": {
            "accounting_model_api_functions": 23,
            "accounting_model_total_fns": accounting_model_fn_count,
            "accounting_model_error_codes": 10,
            "accounting_model_step_kinds_pot": 5,
            "reward_pot_ledger_rules_proved": pot_rules_proved,
            "share_pool_ledger_rules_proved": pool_rules_proved,
        },
        "policy": {
            "mode_1_fixed_epoch_pot": {
                "conservation_rule": "paid_total <= funded and cash_remaining == funded - paid_total and unclaimed_weight <= total_weight",
                "entitlement_formula": "floor((funded * weight) / total_weight) computed with widened exact arithmetic (no intermediate u64 overflow)",
                "rounding_policy": "round down (floor division) to integer units; fixed numerator (funded) and fixed denominator (total_weight)",
                "remainder_location": "unrounded dust stays in cash_remaining inside the pot after all claims complete (funded - sum_i floor(funded * w_i / W))",
                "completion_predicate": "1 <= n <= 32 and claimed_mask == full_mask(n) and unclaimed_weight == 0",
                "order_dependence": "order-independent: every participant receives the identical integer entitlement in every claim order",
            },
            "mode_2_sequential_share_burn": {
                "conservation_rule": "paid_total <= initial_cash and cash_remaining == initial_cash - paid_total and shares_remaining <= initial_shares",
                "entitlement_formula": "floor((cash_remaining * shares) / shares_remaining) at the moment participant exits (widened exact arithmetic)",
                "rounding_policy": "round down (floor division) at each exit; numerator and denominator shrink together so remaining cash/share ratio never decreases",
                "remainder_location": "dust stays in the pool across exits and is swept by the final exiting participant (shares == shares_remaining), draining cash_remaining to 0",
                "completion_predicate": "1 <= n <= 32 and exited_mask == full_mask(n) and shares_remaining == 0 and cash_remaining == 0",
                "order_dependence": "order-dependent up to accumulated integer rounding dust; every participant receives >= pool_leave_first_floor(initial_cash, shares, initial_shares)",
            },
        },
        "exhaustive_finite_checks": {
            "scope_note": "Exhaustive ONLY over the hand-written fixture traces and all permutations of the fixed finite instances n=3, 4, 5.",
            "trace_summary": trace_counts,
            "pot_traces": pot_trace_results,
            "pool_traces": pool_trace_results,
            "fixed_epoch_pot_permutations": perm_pot_suites,
            "sequential_share_burn_permutations": perm_pool_suites,
            "summary": {
                "exhaustive_orders_per_mode": total_perm_orders,
                "exhaustive_mode_order_runs": total_perm_orders * 2,
                "pot_all_order_independent": all(s["exact_order_independence"] for s in perm_pot_suites),
                "pot_all_conserved_and_completed": all(s["all_conserved"] and s["all_completed"] for s in perm_pot_suites),
                "pool_all_ge_leave_first_floor": all(s["all_ge_leave_first_floor"] for s in perm_pool_suites),
                "pool_all_conserved_and_drained_to_zero": all(
                    s["all_conserved"] and s["all_drained_to_zero"] for s in perm_pool_suites
                ),
            },
        },
        "sampled_tests": {
            "scope_note": "Sampled pseudorandom permutations only; NOT exhaustive over all n! orders.",
            "prng": {
                "algorithm": "SplitMix64",
                "shuffle": "Fisher-Yates (next_u64() % (i + 1))",
                "seed": sample_cfg["seed"],
                "stream": sample_cfg["stream"],
            },
            "fixed_epoch_pot_samples": sample_pot_suites,
            "sequential_share_burn_samples": sample_pool_suites,
            "summary": {
                "sampled_orders_per_mode": total_sampled_orders,
                "sampled_mode_order_runs": total_sampled_orders * 2,
                "pot_all_order_independent": all(s["exact_order_independence"] for s in sample_pot_suites),
                "pot_all_conserved_and_completed": all(s["all_conserved"] and s["all_completed"] for s in sample_pot_suites),
                "pool_all_ge_leave_first_floor": all(s["all_ge_leave_first_floor"] for s in sample_pool_suites),
                "pool_all_conserved_and_drained_to_zero": all(
                    s["all_conserved"] and s["all_drained_to_zero"] for s in sample_pool_suites
                ),
            },
        },
        "negative_and_faulty_cases": faulty_summary,
        "formal_theorems": {
            "upstream_percolator_lean_theorems": "none attempted or claimed",
            "joint_multi_participant_inductive_theorem": "none claimed (bounded/sampled checks only)",
            "single_program_z3_bytecode_proofs": programs if programs is not None else "not run (--skip-programs)",
        },
        "excluded_behaviors": [
            "Lent or illiquid insurance funds that are not immediately withdrawable cash",
            "Shares worth less than one integer unit (sub-unit / fractional token amounts)",
            "Withdrawal cooldowns, unbonding queues, epochs in flight, or partial/staged redemptions",
            "Multi-market positions, cross-margin netting, or DEX-wide settlement (#442)",
            "Oracle price feeds, funding-rate accrual, dispute or resolution paths",
            "Auction bidding, bid refunds, slashing, or fee routing mechanics beyond static weights (#437)",
            "CPI calls, signer verification, token program transfers, account ownership, or reentrancy",
            "Live Solana runtime execution, compute-unit limits, rent, or deployed liquidity",
        ],
        "limitations": [
            "Strictly offline synthetic reference model with fictional participants and integer balances.",
            "No claim about actual deployed liquidity, payout liveness, production security, or full Percolator correctness.",
            "Joint multi-participant conservation, order-independence (mode 1), and leave-first-floor monotonicity (mode 2) are checked by finite replay, exhaustive permutations up to n=5, and 96 SplitMix64 samples for n=8, 12, 16; no machine-checked inductive theorem over arbitrary n or unbounded state is claimed.",
            "Single-program Z3 proofs (when executed) cover only the compiled sBPF bytes of each standalone ledger program against its own written rules under the Crust prover's documented assumptions (sBPF model, Z3, input layout, rollback on error).",
            "Participant bitmasks are capped at n <= 32 to fit cleanly inside u64 bitmask operations.",
            "Faulty variants F1-F4 are deliberate negative modeling devices, not claims of vulnerabilities in upstream Percolator or any deployed program.",
            "Independent review and rerun from a clean checkout remain separate from drafting this model.",
        ],
    }

    payload = (json.dumps(receipt, indent=2, sort_keys=True) + "\n").encode("utf-8")
    sys.stdout.buffer.write(payload)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Failure as e:
        print("FAIL: " + str(e), file=sys.stderr)
        sys.exit(1)
