#!/usr/bin/env python3
"""Run the shared Rattle AMM swap fixture through the Crust model.

Reads shared-fixtures/rattle-amm-swap/swap-fixture.json (the two-case shared
fixture) and crust/amm-swap-extended-cases.json (Crust-side extras). Each case
is computed by the Crust interpreter and by the generated Python for
amm_swap.crust; both must agree with each other, with a literal transcription
of upstream swapStep, and with the recorded expectation. This runs neither
the Rattle program nor a Solana runtime.
"""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
SHARED = ROOT / "shared-fixtures" / "rattle-amm-swap" / "swap-fixture.json"
EXTENDED = HERE / "amm-swap-extended-cases.json"
SOURCE = HERE / "amm_swap.crust"
PIN = "d435a917441abc7323a6ace64787cc5f73b56006"
U64 = 2**64 - 1
IA, INS, OVF = 0x200000000, 0x600000000, 0x1800000000
NAMES = {"InvalidArgument": IA, "InsufficientFunds": INS, "ArithmeticOverflow": OVF}


def check(cond, msg):
    if not cond:
        raise SystemExit("FAIL: " + msg)


def sha(b):
    return hashlib.sha256(b).hexdigest()


def oracle(res_in, res_out, amount_in, min_out, fee):
    """Literal transcription of swapStep and the handler's newIn (3527d4f)."""
    if not (res_in > 0 and res_out > 0):
        return INS, None
    if not fee <= 1000:
        return IA, None
    in_after_fee = amount_in * (10000 - fee) // 10000
    total = res_in + in_after_fee
    if total > U64:
        return OVF, None
    out = in_after_fee * res_out // total
    if not (out > 0 and out >= min_out and out < res_out):
        return IA, None
    if res_in + amount_in > U64:
        return OVF, None
    return 0, out


def build(home, tmp):
    out = Path(tmp) / "amm_swap_compiled.py"
    subprocess.run([sys.executable, "-m", "compiler", "compile", str(SOURCE), "--target", "python",
                    "--out", str(out)], cwd=home, check=True, stdout=sys.stderr)
    sys.path.insert(0, str(home))
    from compiler import interp
    model = interp.load_module(SOURCE.read_text(encoding="utf-8"))
    generated = out.read_bytes()
    ns = {}
    exec(compile(generated, str(out), "exec"), ns)

    def call(name, *args):
        a, b = interp.call(model, name, *args), ns[name](*args)
        check(type(a) is type(b) and a == b, f"backend divergence in {name}{args}")
        return a
    return call, sha(generated)


def run_case(call, res_in, res_out, amount_in, min_out, fee):
    err = call("swap_error", res_in, res_out, amount_in, min_out, fee)
    out = call("swap_out", res_in, res_out, amount_in, fee) if err == 0 else None
    check((err, out) == oracle(res_in, res_out, amount_in, min_out, fee),
          f"Crust {(err, out)} vs oracle {oracle(res_in, res_out, amount_in, min_out, fee)}")
    return err, out


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--crust-home", type=Path, required=True)
    p.add_argument("--allow-unpinned-local-tree", action="store_true")
    a = p.parse_args()
    home = a.crust_home.resolve()
    rev = subprocess.check_output(["git", "-C", str(home), "rev-parse", "HEAD"], text=True).strip()
    clean = not subprocess.check_output(["git", "-C", str(home), "status", "--porcelain"])
    pinned = rev == PIN and clean
    check(pinned or a.allow_unpinned_local_tree, "use the pinned, clean Crust checkout")
    shared_raw, ext_raw = SHARED.read_bytes(), EXTENDED.read_bytes()
    shared, ext = json.loads(shared_raw), json.loads(ext_raw)
    results = {}
    with TemporaryDirectory(prefix="crust-amm-swap-") as tmp:
        call, gen_hash = build(home, tmp)

        # Shared fixture: one pool, one A->B swap, two minimums.
        check(shared["schema"] == "constant-product-swap-fixture-v1", "shared schema")
        pool, swap = shared["pool"], shared["swap"]
        check(pool["virtual_a"] == pool["virtual_b"] == 0 and swap["direction"] == "A_TO_B", "shared domain")
        ra, rb, fee, gross = pool["reserve_a"], pool["reserve_b"], pool["fee_bps"], swap["amount_in"]
        for c in shared["cases"]:
            e = c["expected"]
            err, out = run_case(call, ra, rb, gross, c["min_out"], fee)
            ok = err == 0
            check(e["status"] == ("accepted" if ok else "refused_minimum_output"), c["id"] + " status")
            check(ok or err == IA, c["id"] + " refusal must be InvalidArgument")
            check(call("after_fee", gross, fee) == e["pricing_input"], c["id"] + " pricing input")
            check(call("swap_out", ra, rb, gross, fee) == e["quoted_out"], c["id"] + " quote")
            check((out if ok else 0) == e["actual_out"], c["id"] + " paid")
            end = (ra + gross, rb - out) if ok else (ra, rb)
            check(end == (e["reserve_a_after"], e["reserve_b_after"]), c["id"] + " reserves")
            results["shared/" + c["id"]] = {"error": hex(err), "out": out, "reserves": list(end)}

        # Crust-side extras: other direction, 128-bit path, fee bounds, zero output, overflow order.
        for c in ext["cases"]:
            pl, ix, e = c["pool"], c["instruction"], c["expect"]
            ra2, rb2, fee2 = int(pl["reserve_a"]), int(pl["reserve_b"]), pl["fee_bps"]
            d, amt, mn = ix["direction"], int(ix["amount_in"]), int(ix["min_out"])
            check(bytes.fromhex(ix["data_hex"]) == bytes([2, d]) + amt.to_bytes(8, "little") + mn.to_bytes(8, "little"),
                  c["id"] + " instruction bytes")
            ri, ro = (ra2, rb2) if d == 0 else (rb2, ra2)
            err, out = run_case(call, ri, ro, amt, mn, fee2)
            if e["result"] == "ok":
                check(err == 0 and out == int(e["amount_out"]), c["id"] + " output")
                na, nb = (ra2 + amt, rb2 - out) if d == 0 else (ra2 - out, rb2 + amt)
                check((ri + amt) * (ro - out) >= ri * ro, c["id"] + " product")
            else:
                check(err == NAMES[e["error"]] == int(e["error_code"], 16), c["id"] + " error")
                na, nb = ra2, rb2
            check((na, nb) == (int(e["reserve_a"]), int(e["reserve_b"])), c["id"] + " reserves")
            results["extended/" + c["id"]] = {"error": hex(err), "out": out, "reserves": [na, nb]}

    receipt = {
        "schema": "percolator/crust-rattle-amm-swap/v1",
        "crust_pin": PIN,
        "crust_checkout_pin_verified": pinned,
        "reference": "RattleSolana/Rattle-Solana-Client@3527d4f10bc48b5024f413d5d74911910d9c6e9a amm/RattleAMM/Program.rt swapStep, swap",
        "shared_fixture_sha256": sha(shared_raw),
        "extended_cases_sha256": sha(ext_raw),
        "source_sha256": sha(SOURCE.read_bytes()),
        "generated_python_sha256": gen_hash,
        "results": results,
        "rattle_program_executed": False,
        "solana_runtime_executed": False,
    }
    print(json.dumps(receipt, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
