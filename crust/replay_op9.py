#!/usr/bin/env python3
"""Compare the Crust accounting model with the existing positive ABI fixture."""
import argparse
import hashlib
import json
from pathlib import Path
import random
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
MAX = (1 << 64) - 1
SOURCE = HERE / "vault_op9.crust"
PIN = "d435a917441abc7323a6ace64787cc5f73b56006"


def check(condition, message):
    if not condition:
        raise ValueError(message)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def compiled(home, out):
    source = SOURCE.read_text(encoding="utf-8")
    output = out / "vault_op9_compiled.py"
    subprocess.run([sys.executable, "-m", "compiler", "compile", str(SOURCE),
                    "--target", "python", "--out", str(output)], cwd=home, check=True, stdout=sys.stderr)
    sys.path.insert(0, str(home))
    from compiler import interp
    model = interp.load_module(source)
    generated = output.read_bytes().replace(b"\r\n", b"\n")  # Windows writes CRLF
    namespace = {}
    exec(compile(generated, str(output), "exec"), namespace)

    def evaluate(name, *values):
        a = interp.call(model, name, *values)
        b = namespace[name](*values)
        check(type(a) is type(b) and a == b, "backend divergence: " + name)
        return a
    return evaluate, digest(generated)


def fixture_check(f, fixture):
    check(fixture["format"] == "percolator-op9-fixture/1", "unexpected fixture format")
    keys = [x["key"] for x in sorted(fixture["instruction"]["accounts"], key=lambda x: x["idx"])]
    pre = {key: bytes.fromhex(value["bytes_hex"]) for key, value in fixture["accounts_pre"].items()}
    check(all(digest(raw) == fixture["accounts_pre"][key]["sha256"] for key, raw in pre.items()),
          "pre-state digest mismatch")
    vault, receipt = bytearray(pre[keys[0]]), bytearray(pre[keys[1]])

    def u64(data, offset):
        return struct.unpack_from("<Q", data, offset)[0]

    def put(data, offset, value):
        struct.pack_into("<Q", data, offset, value)

    pending, shares, total = u64(receipt, 88), u64(receipt, 72), u64(vault, 152)
    total_pending = u64(vault, 296)
    slot = fixture["scenario"]["slot"]
    nav = fixture["scenario"]["env"]["settle_nav"]
    cap = u64(receipt, 120)
    check(f("remaining_allowed", slot, u64(receipt, 96), u64(receipt, 80),
            u64(vault, 136), pending, shares, total, total_pending),
          "accounting guard rejected the positive fixture")
    check(f("settle_post_nav_check", pending, shares, total, nav, u64(receipt, 96), slot,
            fixture["accounts_pre"][keys[2]]["lamports"],
            fixture["accounts_pre"][keys[1]]["lamports"]) == 0,
          "post-NAV guard rejected the shared fixture")
    cap_pay = f("settle_payout", pending, nav, total, cap)
    want = fixture["expected"]
    check(pending == want["burn"] and cap_pay == want["payout"]
          and f("live_payout", pending, nav, total) == want["live_payout"], "payout mismatch")
    put(vault, 296, f("after_burn", total_pending, pending))
    put(vault, 152, f("after_burn", total, pending))
    put(receipt, 136, f("accrue", shares, pending, u64(receipt, 144), slot, u64(receipt, 136)))
    put(receipt, 144, slot)
    remaining = f("after_burn", shares, pending)
    put(receipt, 72, remaining)
    put(receipt, 128, f("clamp_min_shares", u64(receipt, 128), remaining))
    for offset in (88, 96, 112, 120):
        put(receipt, offset, f("cleared_queue_field"))
    results = {}
    for label, key, raw in (("vault", keys[0], vault), ("receipt", keys[1], receipt)):
        record = want["accounts_post"][key]
        check(raw.hex() == record["bytes_hex"] and digest(raw) == record["sha256"],
              label + " post-state mismatch")
        results[label] = digest(raw)
    cpi_data = bytes([7]) + cap_pay.to_bytes(8, "little")
    check(list(cpi_data) == want["cpi"]["data"], "Core Op 7 payload differs")
    return {"burn": pending, "payout": cap_pay, "post_state_sha256": results,
            "expected_cpi_data_hex": cpi_data.hex(), "cpi_executed": False}


def arithmetic_checks(f):
    rng = random.Random(9)
    rows = [(1, MAX, MAX, 0), (MAX, MAX, MAX, MAX), (2500, 40000, 50000, 1800)]
    for _ in range(2048):
        total = rng.randrange(1, MAX + 1)
        rows.append((rng.randrange(1, total + 1), rng.getrandbits(64), total, rng.getrandbits(64)))
    for pending, nav, total, cap in rows:
        check(f("settle_payout", pending, nav, total, cap) == min(pending * nav // total, cap),
              "wide payout differs from integer reference")
    for values in ((0, 1, 0, 0, 1, 2, 1001, 1),
                   (6, 5, 5, 2, 1, 2, 1002, 1),
                   (7, 5, 5, 2, 1, 1, 1002, 1),
                   (7, 5, 5, 2, 1, 2, 1000, 1),
                   (7, 5, 5, 2, 1, 2, 1002, 0)):
        check(f("remaining_allowed", *values) is False, "outside-scope case was admitted")
    check(f("accrue", MAX, 1, 0, MAX, MAX) == MAX, "accrual should saturate")
    return {"wide_payout_cases": len(rows), "refusal_cases": 5, "saturating_accrual_cases": 1}


def close_checks(f):
    """Synthetic accounting vectors derived from upstream closeEffs, not an ABI fixture."""
    rng = random.Random(9009)
    rows = [(1, 1001, 1, MAX - 1, 1), (2500, 50000, 2500, 10**9, 2143680),
            (17, 1017, 17, MAX, 0)]
    for _ in range(1024):
        burn = rng.randrange(1, 2**32)
        rows.append((burn, burn + rng.randrange(1000, 2**32), burn,
                     rng.randrange(MAX - (1 << 32)), rng.getrandbits(32)))
    for burn, total, pending, owner, receipt in rows:
        check(f("close_allowed", 123, 123, 100, 23, burn, burn, total, pending, owner, receipt),
              "valid close refused")
        after_owner = f("close_owner_balance", owner, receipt)
        after_receipt = f("close_receipt_balance")
        check(after_owner == owner + receipt and after_receipt == 0 and
              after_owner + after_receipt == owner + receipt, "wrong close lamport effects")
        raw = f("close_receipt_magic").to_bytes(4, "little") + bytes(148)
        check(raw == b"DAED" + bytes(148), "wrong 152-byte close tombstone")
        check(f("after_burn", total, burn) == total - burn and
              f("after_burn", pending, burn) == pending - burn, "wrong vault share effects")
    refused = [(123, 123, 100, 23, 1, 1, 1001, 1, MAX, 1),
               (122, 123, 100, 22, 1, 1, 1001, 1, 0, 0),
               (123, 123, 100, 24, 1, 1, 1001, 1, 0, 0),
               (123, 123, 100, 23, 0, 0, 1001, 1, 0, 0),
               (123, 123, 100, 23, 1, 2, 1002, 1, 0, 0),
               (123, 123, 100, 23, 1, 1, 1000, 1, 0, 0),
               (123, 123, 100, 23, 1, 1, 1001, 0, 0, 0)]
    for row in refused:
        check(f("close_allowed", *row) is False, "invalid close admitted")
    return {"synthetic_close_cases": len(rows), "refusal_cases": len(refused),
            "receipt_bytes": 152, "tombstone_hex": "44414544",
            "upstream_close_executable_replayed": False}


def ordered_post_nav_checks(f):
    """Compare with the literal seven guards in Percolator AnTT settleChecks2."""
    import itertools

    def model_oracle(burn, shares, total, nav, unlock, slot, owner, receipt, cap):
        def mul_div_ok(a, b, d):
            return d > 0 and a * b // d <= MAX

        guards = ((burn <= shares <= total and max(0, total - burn) >= 1000, 108),
                  (nav == 0 or mul_div_ok(burn, nav, total), 0x1800000000),
                  (burn > 0, 512),
                  (burn <= burn, 513),
                  (unlock <= slot, 514),
                  (mul_div_ok(burn, cap, burn), 0x1800000000),
                  (max(0, shares - burn) != 0 or owner + receipt <= MAX, 0x1800000000))
        return next(((i, err) for i, (ok, err) in enumerate(guards, 1) if not ok), (0, 0))

    # Cross-product keeps competing errors together, not just one bad input at a time.
    totals = (0, 999, 1000, 1001, 2000, MAX)
    burns = (0, 1, 999, 1000, 1001, MAX)
    shares = (0, 1, 999, 1000, 1001, 2000, MAX)
    timing = ((0, 0), (1, 0), (MAX, MAX))
    balances = ((0, 0), (MAX - 1, 1), (MAX, 1), (1, MAX))
    rows = itertools.product(burns, shares, totals, (0, 1, MAX), timing, balances, (0, MAX))
    counts = {}
    for burn, sh, total, nav, (unlock, slot), (owner, receipt), cap in rows:
        args = (burn, sh, total, nav, unlock, slot, owner, receipt)
        expected = model_oracle(*args, cap)
        guard = f("settle_post_nav_check", *args)
        actual = guard, f("settle_post_nav_error", guard)
        check(actual == expected, "wrong post-NAV failure order: " + repr((args, cap, actual, expected)))
        counts[str(guard)] = counts.get(str(guard), 0) + 1
    check(set(counts) == {"0", "1", "3", "5", "7"}, "missing a reachable post-NAV outcome")
    return {"cases": sum(counts.values()), "by_first_failed_guard_zero_is_accept": counts,
            "reference_commit": "1c1f9414541822e4005f729cf5f044ca0394d94e",
            "reference_function": "settleChecks2",
            "oracle": "literal seven-guard Python transcription using unbounded integers",
            "upstream_executable_replayed": False, "pre_nav_guards_covered": False}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--crust-home", type=Path, required=True)
    p.add_argument("--fixture", type=Path, default=HERE.parent / "tools/fixtures/op9/settle-positive.json")
    p.add_argument("--allow-unpinned-local-tree", action="store_true",
                   help="developer-only; labels the receipt as unpinned")
    a = p.parse_args()
    home = a.crust_home.resolve()
    if not a.allow_unpinned_local_tree:
        rev = subprocess.check_output(["git", "-C", str(home), "rev-parse", "HEAD"], text=True).strip()
        check(rev == PIN and not subprocess.check_output(["git", "-C", str(home), "status", "--porcelain"]),
              "use the pinned, clean Crust checkout")
    raw = a.fixture.read_bytes()
    with TemporaryDirectory(prefix="percolator-crust-") as tmp:
        f, py = compiled(home, Path(tmp))
        record = {"schema": "percolator/crust-op9-model/v1", "scope": "shared positive fixture, synthetic close and post-NAV ordered scalar cases",
                  "crust_checkout_pin_verified": not a.allow_unpinned_local_tree,
                  "fixture_sha256": digest(raw), "source_sha256": digest(SOURCE.read_bytes()),
                  "generated_python_sha256": py, "case": fixture_check(f, json.loads(raw)),
                  "checks": arithmetic_checks(f), "close_checks": close_checks(f),
                  "post_nav_order": ordered_post_nav_checks(f), "sbf_executed": False, "kernel_checked": False,
                  "deployed": False}
    print(json.dumps(record, indent=2))


if __name__ == "__main__":
    main()
