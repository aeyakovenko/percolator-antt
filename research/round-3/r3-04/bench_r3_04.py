#!/usr/bin/env python3
"""R3-04 handler migration performance: separate instructions vs one dispatch.

Compares two Crust forms of the same harmless checked counter:
  form A  counter_separate.crust  increment / decrement as separate instructions
  form B  counter_dispatch.crust  one handle(kind, amount) instruction

Order of evidence, per the brief:
  1. Equal semantics first. Both forms run the same fixed corpus in local
     LiteSVM. Every case must match an independent Python oracle (accept or
     reject, and the final value) and the final account bytes of the two forms
     must be identical. If any case diverges the bench exits 2 and the timing
     and CU numbers are not presented as a comparison.
  2. Build and proof-check time from repeated clean `crustcli program` runs,
     alternating which form builds first. That command compiles to sBPF and
     proves the written rules with Z3; the receipt's own proof seconds are
     recorded next to the wall time. No proof check is skipped for either form.
  3. ELF size and SHA-256 per build (must be stable across repeats).
  4. Local LiteSVM compute units per corpus case, repeated, accepted and
     rejected reported separately. These are local runtime numbers on
     synthetic fixtures, not on-chain results.

Offline only: no network, no keys with value, no deployed program. The payer
and counter keypairs are generated inside the local VM per case.
"""
import argparse
import hashlib
import json
import platform
import statistics
import struct
import subprocess
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
FORMS = {
    "separate": HERE / "counter_separate.crust",
    "dispatch": HERE / "counter_dispatch.crust",
}
DEFAULT_PIN = "c8009ac2f029bca4f25b2b2aa874b8e5f329ecc9"  # Solizardking/Crust, 2026-12-24
U64_MAX = (1 << 64) - 1
ACCOUNT_SPACE = 24  # 8-byte discriminator + value u64 + capacity u64


class Failure(Exception):
    pass


def check(ok, message):
    if not ok:
        raise Failure(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def git(path, *args):
    return subprocess.check_output(
        ["git", "-C", str(path), *args], text=True, stderr=subprocess.DEVNULL
    ).strip()


# ---- fixed corpus -------------------------------------------------------------
# Each case: create(capacity), increment up to `value` (setup, not measured),
# then one measured operation. kind 1 = increment, kind 2 = decrement.
# The corpus covers exact capacity, one over capacity, exact drain, one over
# drain, zero amount, zero capacity, and u64 boundary values.

def corpus():
    cases = []
    for capacity, value in [(0, 0), (1, 0), (1, 1), (100, 0), (100, 40),
                            (100, 99), (100, 100), (U64_MAX, 0)]:
        remaining = capacity - value
        amounts = {0, 1, remaining, remaining + 1 if remaining < U64_MAX else U64_MAX,
                   value, value + 1, U64_MAX}
        for kind in (1, 2):
            for amount in sorted(amounts):
                cases.append({"capacity": capacity, "value": value,
                              "kind": kind, "amount": amount})
    return cases


def oracle(case):
    """Expected (accepted, final_value) from the written guards, in plain Python."""
    capacity, value, kind, amount = (case["capacity"], case["value"],
                                     case["kind"], case["amount"])
    if amount == 0:
        return False, value
    if kind == 1:
        if amount > capacity - value:
            return False, value
        return True, value + amount
    if amount > value:
        return False, value
    return True, value - amount


# ---- build + proof ------------------------------------------------------------

def build_once(home, form, out_dir):
    start = time.perf_counter()
    proc = subprocess.run(
        [sys.executable, "-m", "crustcli", "program", str(FORMS[form]),
         "--out-dir", str(out_dir), "--json"],
        cwd=home, capture_output=True, text=True)
    wall = time.perf_counter() - start
    check(proc.returncode == 0, f"{form}: crustcli program failed: {proc.stderr[-400:]}")
    receipts = sorted(out_dir.glob("*.proof.json"))
    check(len(receipts) == 1, f"{form}: expected one proof receipt")
    receipt = json.loads(receipts[0].read_text())
    elfs = sorted(out_dir.glob("*.so"))
    check(len(elfs) == 1, f"{form}: expected one ELF")
    elf = elfs[0].read_bytes()
    idl = json.loads(sorted(out_dir.glob("*.idl.json"))[0].read_text())
    rules = [{"instruction": r["instruction"], "rule": r["rule"], "status": r["status"]}
             for r in receipt["rules"]]
    check(receipt["status"] == "proved" and all(r["status"] == "proved" for r in rules),
          f"{form}: not every written rule is proved")
    check(receipt["source_sha256"] == sha(FORMS[form].read_bytes()),
          f"{form}: proof receipt source hash mismatch")
    check(receipt["elf_sha256"] == sha(elf), f"{form}: proof receipt ELF hash mismatch")
    return {
        "wall_seconds": round(wall, 4),
        "proof_seconds": receipt["seconds"],
        "elf_bytes": len(elf),
        "elf_sha256": sha(elf),
        "bytes_status": receipt["bytes"]["status"],
        "bytes_paths": receipt["bytes"]["paths"],
        "bytes_queries": receipt["bytes"]["queries"],
        "rules": rules,
        "toolchain": receipt["toolchain"],
        "_elf": elf,
        "_idl": idl,
    }


def build_repeated(home, repeat, tmp):
    """Alternate build order each round so neither form always runs first."""
    runs = {form: [] for form in FORMS}
    artifacts = {}
    for round_no in range(repeat):
        order = ["separate", "dispatch"] if round_no % 2 == 0 else ["dispatch", "separate"]
        for form in order:
            out_dir = tmp / f"build-{round_no}-{form}"
            result = build_once(home, form, out_dir)
            artifacts[form] = (result.pop("_elf"), result.pop("_idl"))
            result["round"] = round_no
            result["built_first"] = order[0] == form
            runs[form].append(result)
    for form, form_runs in runs.items():
        hashes = {r["elf_sha256"] for r in form_runs}
        check(len(hashes) == 1, f"{form}: ELF hash not stable across repeats: {hashes}")
    return runs, artifacts


# ---- local LiteSVM replay -----------------------------------------------------

def run_case(elf, idl, case):
    from solders.hash import Hash  # noqa: F401  (kept for parity with solders examples)
    from solders.instruction import AccountMeta, Instruction
    from solders.keypair import Keypair
    from solders.litesvm import LiteSVM
    from solders.message import Message
    from solders.pubkey import Pubkey
    from solders.system_program import CreateAccountParams, create_account
    from solders.transaction import Transaction

    disc = {i["name"]: bytes(i["discriminator"]) for i in idl["instructions"]}
    svm = LiteSVM()
    program = Pubkey.new_unique()
    svm.add_program(program, elf)
    payer = Keypair()
    svm.airdrop(payer.pubkey(), 10_000_000_000)
    counter = Keypair()
    rent = svm.minimum_balance_for_rent_exemption(ACCOUNT_SPACE)

    def send(signers, instructions):
        tx = Transaction(signers, Message(instructions, payer.pubkey()),
                         svm.latest_blockhash())
        result = svm.send_transaction(tx)
        ok = type(result).__name__ == "TransactionMetadata"
        cu = result.compute_units_consumed() if ok else None
        if not ok:
            meta = getattr(result, "meta", None)
            if callable(meta):
                meta = meta()
            cu = meta.compute_units_consumed() if meta is not None else None
        return ok, cu

    def op_data(kind, amount):
        if "handle" in disc:
            return disc["handle"] + struct.pack("<QQ", kind, amount)
        name = "increment" if kind == 1 else "decrement"
        return disc[name] + struct.pack("<Q", amount)

    ok, _ = send([payer, counter], [
        create_account(CreateAccountParams(
            from_pubkey=payer.pubkey(), to_pubkey=counter.pubkey(),
            lamports=rent, space=ACCOUNT_SPACE, owner=program)),
        Instruction(program, disc["create"] + struct.pack("<Q", case["capacity"]),
                    [AccountMeta(counter.pubkey(), True, True)]),
    ])
    check(ok, "create failed")
    if case["value"]:
        ok, _ = send([payer], [Instruction(
            program, op_data(1, case["value"]),
            [AccountMeta(counter.pubkey(), False, True)])])
        check(ok, "setup increment failed")
    # Advance the slot so the measured transaction cannot collide with an
    # identical setup transaction (same payer, instruction and blockhash).
    svm.warp_to_slot(svm.get_clock().slot + 1)
    svm.expire_blockhash()
    ok, cu = send([payer], [Instruction(
        program, op_data(case["kind"], case["amount"]),
        [AccountMeta(counter.pubkey(), False, True)])])
    account = svm.get_account(counter.pubkey())
    check(account is not None, "counter account missing after operation")
    data = bytes(account.data)
    final_value = struct.unpack("<Q", data[8:16])[0]
    return {"accepted": ok, "compute_units": cu, "final_value": final_value,
            "account_bytes_sha256": sha(data)}


def replay(artifacts, cases, cu_repeat):
    per_form = {}
    for form, (elf, idl) in artifacts.items():
        rows = []
        for case in cases:
            expected_accepted, expected_value = oracle(case)
            cus = []
            first = None
            for _ in range(cu_repeat):
                result = run_case(elf, idl, case)
                if first is None:
                    first = result
                check(result["accepted"] == first["accepted"]
                      and result["final_value"] == first["final_value"]
                      and result["account_bytes_sha256"] == first["account_bytes_sha256"],
                      f"{form}: nondeterministic replay for {case}")
                cus.append(result["compute_units"])
            check(first["accepted"] == expected_accepted,
                  f"{form}: oracle divergence (accepted) for {case}: {first}")
            check(first["final_value"] == expected_value,
                  f"{form}: oracle divergence (final value) for {case}: {first}")
            rows.append({**case, "accepted": first["accepted"],
                         "final_value": first["final_value"],
                         "account_bytes_sha256": first["account_bytes_sha256"],
                         "compute_units_runs": cus,
                         "compute_units_median": statistics.median(cus),
                         "compute_units_worst": max(cus)})
        per_form[form] = rows
    for a, b in zip(per_form["separate"], per_form["dispatch"]):
        check(a["accepted"] == b["accepted"]
              and a["final_value"] == b["final_value"]
              and a["account_bytes_sha256"] == b["account_bytes_sha256"],
              f"form divergence on case {a} vs {b}")
    return per_form


# ---- summary ------------------------------------------------------------------

def stats(values):
    return {"median": statistics.median(values), "worst": max(values),
            "min": min(values), "runs": values}


def summarize(build_runs, replay_rows):
    summary = {}
    for form in FORMS:
        runs = build_runs[form]
        rows = replay_rows[form]
        accepted = [r for r in rows if r["accepted"]]
        rejected = [r for r in rows if not r["accepted"]]
        summary[form] = {
            "build_wall_seconds": stats([r["wall_seconds"] for r in runs]),
            "proof_seconds": stats([r["proof_seconds"] for r in runs]),
            "elf_bytes": runs[0]["elf_bytes"],
            "elf_sha256": runs[0]["elf_sha256"],
            "rules_proved": f"{len(runs[0]['rules'])}/{len(runs[0]['rules'])}",
            "bytes_proof": {"status": runs[0]["bytes_status"],
                            "paths": runs[0]["bytes_paths"],
                            "queries": runs[0]["bytes_queries"]},
            "cu_accepted_median_of_medians": statistics.median(
                [r["compute_units_median"] for r in accepted]),
            "cu_accepted_worst": max(r["compute_units_worst"] for r in accepted),
            "cu_rejected_median_of_medians": statistics.median(
                [r["compute_units_median"] for r in rejected]),
            "cu_rejected_worst": max(r["compute_units_worst"] for r in rejected),
            "cases_accepted": len(accepted),
            "cases_rejected": len(rejected),
            "cu_by_operation": {
                f"{'increment' if kind == 1 else 'decrement'}_{'accepted' if acc else 'rejected'}": {
                    "cases": len(values),
                    "median": statistics.median(values),
                    "worst": max(values),
                }
                for kind in (1, 2) for acc in (True, False)
                for values in [[r["compute_units_median"] for r in rows
                                if r["kind"] == kind and r["accepted"] is acc]]
                if values
            },
        }
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--crust-home", type=Path, required=True,
                        help="clean Solizardking/Crust checkout at the pin")
    parser.add_argument("--crust-pin", default=DEFAULT_PIN)
    parser.add_argument("--allow-unpinned-local-tree", action="store_true",
                        help="developer-only; the receipt is labeled unpinned")
    parser.add_argument("--repeat", type=int, default=10,
                        help="build/proof repeats per form (default 10)")
    parser.add_argument("--cu-repeat", type=int, default=3,
                        help="LiteSVM repeats per corpus case (default 3)")
    parser.add_argument("--out", type=Path, default=None,
                        help="write the receipt JSON here instead of stdout")
    args = parser.parse_args()
    home = args.crust_home.resolve()
    try:
        revision = git(home, "rev-parse", "HEAD")
        clean = not git(home, "status", "--porcelain")
    except subprocess.CalledProcessError:
        revision, clean = None, False
    pinned = revision == args.crust_pin and clean
    check(pinned or args.allow_unpinned_local_tree,
          "use the pinned, clean Crust checkout (or --allow-unpinned-local-tree)")

    import solders
    import z3

    cases = corpus()
    with TemporaryDirectory() as tmp_name:
        build_runs, artifacts = build_repeated(home, args.repeat, Path(tmp_name))
    replay_rows = replay(artifacts, cases, args.cu_repeat)
    receipt = {
        "schema": "crust-r3/handler-migration-performance-receipt/v1",
        "slot": "R3-04",
        "status": "forms_agree",
        "crust_pin": args.crust_pin,
        "crust_checkout_revision": revision,
        "crust_checkout_clean": clean,
        "crust_checkout_pin_verified": pinned,
        "host": {"platform": platform.platform(), "machine": platform.machine(),
                 "python": platform.python_version(),
                 "z3": z3.get_version_string(),
                 "solders": getattr(solders, "__version__", "0.29.0")},
        "sources": {form: {"path": path.name, "sha256": sha(path.read_bytes())}
                    for form, path in FORMS.items()},
        "corpus_cases": len(cases),
        "build_repeat": args.repeat,
        "cu_repeat": args.cu_repeat,
        "summary": summarize(build_runs, replay_rows),
        "build_runs": build_runs,
        "replay": replay_rows,
        "what_each_form_verifies": {
            "separate": "Z3 proves every written rule of create/increment/decrement "
                        "over the compiled sBPF, plus the always value <= capacity "
                        "invariant; the bytes proof covers the compiled instructions "
                        "against the source meaning.",
            "dispatch": "Z3 proves every written rule of create/handle over the "
                        "compiled sBPF, plus the always value <= capacity invariant; "
                        "the handle rules are stated per kind, so a skipped kind "
                        "branch is proved vacuous, not skipped.",
            "not_verified": "No proof check was skipped for either form. Neither form "
                            "proves anything about upstream Lean-SVM handlers, deployed "
                            "programs, signers beyond the account layout used here, "
                            "CPI, or on-chain compute units.",
        },
        "limitations": [
            "Local LiteSVM compute units on synthetic fixtures; not on-chain results.",
            "One harmless example (checked counter), one host, one Crust pin.",
            "Build wall time includes Python startup and Z3 proof; proof_seconds is "
            "the compiler receipt's own figure. Both are reported, neither is hidden.",
            "The corpus is a finite grid including boundary values; it is not a "
            "theorem. The theorems are the Z3 rule proofs listed per form.",
            "Create and setup transactions are not part of the measured operation CU.",
        ],
    }
    text = json.dumps(receipt, indent=1, sort_keys=True) + "\n"
    if args.out:
        args.out.write_text(text)
        print(f"wrote {args.out} sha256={sha(text.encode())}")
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Failure as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        raise SystemExit(2)
