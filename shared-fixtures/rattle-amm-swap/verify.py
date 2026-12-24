#!/usr/bin/env python3
"""Offline arithmetic reference for exactly one standard-pool swap and its refusal."""
import json
from pathlib import Path


def check(condition, detail):
    if not condition:
        raise SystemExit(f"FAIL: {detail}")


def main():
    f = json.loads(Path(__file__).with_name("swap-fixture.json").read_text(encoding="utf-8"))
    check(f["schema"] == "constant-product-swap-fixture-v1", "unsupported schema")
    p, s = f["pool"], f["swap"]
    a, b, fee, gross = p["reserve_a"], p["reserve_b"], p["fee_bps"], s["amount_in"]
    check(p["virtual_a"] == p["virtual_b"] == 0, "standard pool only")
    check(s["direction"] == "A_TO_B", "A_TO_B only")
    check(all(type(n) is int for n in (a, b, fee, gross)), "integer inputs only")
    check(0 < a < 2**64 and 0 < b < 2**64 and 0 < gross < 2**64 - a,
          "positive reserves and input; gross credit must fit u64")
    check(0 <= fee <= 1000, "fee outside pinned program cap")

    net = gross * (10_000 - fee) // 10_000
    out = net * b // (a + net)
    check(0 < out < b, "quote outside the standard swap fixture domain")
    cases = f["cases"]
    check(len(cases) == 2 and [c["min_out"] for c in cases] == [out, out + 1],
          "expected an exact-minimum acceptance and a one-unit-higher refusal")
    start_k = a * b
    for case in cases:
        label, minimum = case["id"], case["min_out"]
        ok = out >= minimum
        end_a, end_b = (a + gross, b - out) if ok else (a, b)
        actual = {
            "status": "accepted" if ok else "refused_minimum_output",
            "pricing_input": net,
            "quoted_out": out,
            "actual_out": out if ok else 0,
            "reserve_a_after": end_a,
            "reserve_b_after": end_b,
        }
        check(actual == case["expected"],
              f"{label}: computed {actual}, expected {case['expected']}")
        check(end_a * end_b >= start_k and end_b > 0, f"{label}: reserve invariants")
        print(f"PASS {label}: {actual['status']}; quote={out}; "
              f"paid={actual['actual_out']}; reserves=({end_a}, {end_b})")
    print(f"PASS {len(cases)}/{len(cases)} offline reference checks")


if __name__ == "__main__":
    main()
