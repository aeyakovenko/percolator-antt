#!/usr/bin/env python3
"""Replay the Crust Vault Op 9 paying tail against a local mock of Core Op 7.

The Crust model (vault_op9_tail.crust) decides whether to invoke Core, and how
the instruction ends after the CPI and the exit gate. The adapter builds the
Core Op 7 instruction, runs a local mock callee, and checks the callee's account
changes. A literal Python transcription of settlePay, settleTail, invoke,
okAll/okChange/restrict and exitGate is the oracle. Both must agree on the
outcome, the error code, and the full post-state of every account.

No Core program, token program or runtime is executed. The starting state is
the shared fixture after its recorded post-NAV effects.
"""
import argparse
import copy
import hashlib
import json
from pathlib import Path
import random
import subprocess
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
MAX = (1 << 64) - 1
SOURCE = HERE / "vault_op9_tail.crust"
PIN = "d435a917441abc7323a6ace64787cc5f73b56006"
REFERENCE = "1c1f9414541822e4005f729cf5f044ca0394d94e"
SVM_ANTT_READ = "0257302fc7e4acd4704ca69f3fd8af4973deaf75"

# Reference constants, traced to their AnTT definitions by trace_constants().
MAX_LEGS, OP_WITHDRAW_COLLATERAL = 8, 7
F_LOCKED, F_CAPITAL, F_TOTAL_IM = 16, 88, 104
E_PARAMS, E_OVERFLOW, E_IMCAP = 103, 0x1800000000, 510
TRACED = {"MAX_LEGS": MAX_LEGS, "OP_WITHDRAW_COLLATERAL": OP_WITHDRAW_COLLATERAL,
          "F_totalLockedMm": F_LOCKED, "F_capital": F_CAPITAL, "F_totalIm": F_TOTAL_IM,
          "invalidParams": E_PARAMS, "arithmeticOverflow": E_OVERFLOW, "imCapExceeded": E_IMCAP}
TRACE_SOURCES = ("src/Vault/Layout.antt", "src/Errors.antt", "src/Core.antt")
# svm-antt, not vendored here: src/Cpi.antt:61 and src/Spl.antt:25.
CPI_VIOLATION, T_AMOUNT = 0x1f00000000, 64


def check(condition, message):
    if not condition:
        raise ValueError(message)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def trace_constants():
    import re
    where = {}
    for rel in TRACE_SOURCES:
        for no, line in enumerate((HERE.parent / rel).read_text(encoding="utf-8").splitlines(), 1):
            m = re.fullmatch(r"([A-Za-z_][A-Za-z0-9_]*) = (0x[0-9a-fA-F]+|[0-9]+)", line.strip())
            if m and m.group(1) in TRACED:
                check(m.group(1) not in where, "constant defined twice: " + m.group(1))
                check(int(m.group(2), 0) == TRACED[m.group(1)], "constant differs from the AnTT source: " + m.group(1))
                where[m.group(1)] = f"{rel}:{no}"
    check(set(where) == set(TRACED), "untraced constants: " + repr(sorted(set(TRACED) - set(where))))
    return dict(sorted(where.items()))


def compiled(home, out, source=None):
    source_path = source or SOURCE
    text = source_path.read_text(encoding="utf-8")
    output = out / "vault_op9_tail_compiled.py"
    subprocess.run([sys.executable, "-m", "compiler", "compile", str(source_path),
                    "--target", "python", "--out", str(output)], cwd=home, check=True, stdout=sys.stderr)
    sys.path.insert(0, str(home))
    from compiler import interp
    model = interp.load_module(text)
    generated = output.read_bytes().replace(b"\r\n", b"\n")  # Windows writes CRLF
    namespace = {}
    exec(compile(generated, str(output), "exec"), namespace)

    def evaluate(name, *values):
        a = interp.call(model, name, *values)
        b = namespace[name](*values)
        check(type(a) is type(b) and a == b, "backend divergence: " + name)
        return a
    return evaluate, digest(generated)


# ---- state ------------------------------------------------------------------------

EMPTY = {"lamports": 0, "owner": 0, "executable": False, "data": b""}


def get(db, key):
    return db.get(key, EMPTY)


def u64_at(data, offset):
    check(offset + 8 <= len(data), "read past an account")  # length-checked view
    return int.from_bytes(data[offset:offset + 8], "little")


def with_u64(account, offset, value):
    data = bytearray(account["data"])
    data[offset:offset + 8] = value.to_bytes(8, "little")
    return dict(account, data=bytes(data))


def fixture_state(fixture):
    """Instruction, pre-instruction accounts, and the accounts after the recorded post-NAV effects."""
    metas = sorted(fixture["instruction"]["accounts"], key=lambda a: a["idx"])
    ix = {"prog": int(fixture["instruction"]["prog"]), "accs": [int(a["key"]) for a in metas],
          "slot": fixture["scenario"]["slot"]}
    pre = {int(k): {"lamports": a["lamports"], "owner": int(a["owner"]), "executable": False,
                    "data": bytes.fromhex(a["bytes_hex"])} for k, a in fixture["accounts_pre"].items()}
    db1 = copy.deepcopy(pre)
    for k, a in fixture["expected"]["accounts_post"].items():
        db1[int(k)] = dict(db1[int(k)], data=bytes.fromhex(a["bytes_hex"]))
    return ix, pre, db1


# ---- model side: Crust decisions, adapter-built instruction, mock Core --------------

def build_core_op7(ix, pay, trail):
    """Core Op 7 WithdrawCollateral by account role, as the vault would send it."""
    dex, portfolio, authority, dest = ix["accs"][4], ix["accs"][5], ix["accs"][6], ix["accs"][3]
    mint, dex_vault, token_program, core = ix["accs"][7], ix["accs"][8], ix["accs"][9], ix["accs"][10]
    return {"prog": core,
            "accs": [dex, portfolio, authority, dest, mint, dex_vault, token_program] + list(trail),
            "signers": [authority],
            "writable": [dex, portfolio, dest, dex_vault],
            "ixd": [OP_WITHDRAW_COLLATERAL] + list(pay.to_bytes(8, "little"))}


def callee_kept_rules(cix, caller, before, after):
    """Agave's CPI account rules, per passed account (adapter fact for the model)."""
    for key in cix["accs"]:
        a, b = get(before, key), get(after, key)
        if a == b:
            continue
        if key not in cix["writable"]:
            return False  # read-only accounts must come back identical
        if a["owner"] == caller and cix["prog"] != caller:
            # a caller-owned account keeps data and owner and loses no lamports
            if not (a["owner"] == b["owner"] and a["data"] == b["data"] and a["lamports"] <= b["lamports"]):
                return False
    return True


def model_tail(f, ix, db1, pay, trail, core):
    """The paying tail through the Crust model. Returns (status, code, accounts) and the calls made."""
    calls = []
    plan = f("settle_cpi_plan", pay, len(trail))
    if plan == 2:
        return ("err", f("settle_tail_error", 2, 0), None), calls
    db3, failed, kept, callee_error = db1, False, True, 0
    if plan == 1:
        cix = build_core_op7(ix, pay, trail)
        calls.append(cix)
        result = core(copy.deepcopy(cix), copy.deepcopy(db1))
        if result[0] == "err":
            failed, callee_error = True, result[1]
        else:
            kept = callee_kept_rules(cix, ix["prog"], db1, result[1])
            db3 = {k: v for k, v in db1.items()}
            for key in cix["accs"]:  # only passed accounts carry the callee's changes
                if key in result[1]:
                    db3[key] = result[1][key]
    portfolio = get(db3, ix["accs"][5])["data"]
    stage = f("settle_tail_stage", plan == 1, failed, kept, pay,
              u64_at(portfolio, F_CAPITAL), u64_at(portfolio, F_LOCKED), u64_at(portfolio, F_TOTAL_IM))
    if stage:
        return ("err", f("settle_tail_error", stage, callee_error), None), calls
    return ("ok", 0, db3), calls


def settle_instruction(f, ix, pre, db1, pay, trail, core):
    """Whole-instruction atomicity: on any error the caller keeps its pre-instruction accounts."""
    (status, code, post), calls = model_tail(f, ix, db1, pay, trail, core)
    return (status, code, post if status == "ok" else pre), calls


# ---- oracle: literal transcription of the AnTT tail and svm-antt invoke ------------

def oracle_tail(ix, db1, pay, trail, core):
    def key(i):
        return ix["accs"][i] if i < len(ix["accs"]) else 0

    def fld8(db, k, o):
        data = get(db, k)["data"]
        return sum((data[o + j] if o + j < len(data) else 0) << (8 * j) for j in range(8))

    def mem(k, ks):
        return k in ks

    def ok_change(cid, me, w, a, b):
        same = (a["lamports"] == b["lamports"] and a["owner"] == b["owner"] and a["data"] == b["data"]
                and a["executable"] == b["executable"])
        return same or (w and (a["owner"] != me or cid == me or
                               (a["owner"] == b["owner"] and a["data"] == b["data"] and a["lamports"] <= b["lamports"])))

    def ok_all(cid, me, ks, w, pre, post):
        return all(ok_change(cid, me, mem(k, w), get(pre, k), get(post, k)) for k in ks)

    def restrict(ks, pre, post):
        # restrict ks pre post k = cond (mem k ks) (post k) (pre k), over the accounts that exist
        present = set(pre) | {k for k in post if mem(k, ks)}
        return {k: (get(post, k) if mem(k, ks) else get(pre, k)) for k in present}

    def invoke(callee, me, cix, db):
        r = callee(copy.deepcopy(cix), copy.deepcopy(db))
        if r[0] == "err":
            return r
        return ("ok", restrict(cix["accs"], db, r[1])) if ok_all(cix["prog"], me, cix["accs"], cix["writable"], db, r[1]) \
            else ("err", CPI_VIOLATION)

    def settle_cpi(amt):
        ixd = [0] * 9
        ixd[1:9] = list(amt.to_bytes(8, "little"))
        ixd[0] = OP_WITHDRAW_COLLATERAL
        return {"prog": key(10), "accs": [key(4), key(5), key(6), key(3), key(7), key(8), key(9)] + list(trail),
                "signers": [key(6)], "writable": [key(4), key(5), key(3), key(8)], "ixd": ixd}

    def exit_gate(db, p):
        fk = key(5)
        return [(fld8(db, fk, F_CAPITAL) + fld8(db, fk, F_LOCKED) < 1 << 64, E_OVERFLOW),
                (p == 0 or fld8(db, fk, F_TOTAL_IM) == 0 or
                 fld8(db, fk, F_TOTAL_IM) <= (fld8(db, fk, F_CAPITAL) + fld8(db, fk, F_LOCKED)) // 5, E_IMCAP)]

    def settle_pay(p, db):
        if not 0 < p:
            return ("ok", db)
        if not len(trail) <= MAX_LEGS:
            return ("err", E_PARAMS)
        return invoke(core, ix["prog"], settle_cpi(p), db)

    r = settle_pay(pay, db1)
    if r[0] == "err":
        return ("err", r[1], None), settle_cpi(pay)
    failed = next((e for ok, e in exit_gate(r[1], pay) if not ok), None)
    return (("err", failed, None) if failed is not None else ("ok", 0, r[1])), settle_cpi(pay)


# ---- mock Core Op 7 ------------------------------------------------------------------

def core_nop(cix, db):
    """coreNop of the fixture family: accepts and changes nothing."""
    return ("ok", db)


def core_withdraw(cix, db):
    """Synthetic Op 7: credits the destination token amount, debits portfolio capital."""
    check(cix["ixd"][0] == OP_WITHDRAW_COLLATERAL and len(cix["ixd"]) == 9, "mock got a non-Op 7 payload")
    amount = int.from_bytes(bytes(cix["ixd"][1:9]), "little")
    dex, portfolio, authority, dest = cix["accs"][:4]
    capital = u64_at(db[portfolio]["data"], F_CAPITAL)
    if capital < amount:
        return ("err", 108)
    db[portfolio] = with_u64(db[portfolio], F_CAPITAL, capital - amount)
    db[dest] = with_u64(db[dest], T_AMOUNT, u64_at(db[dest]["data"], T_AMOUNT) + amount)
    return ("ok", db)


def core_fails(code):
    return lambda cix, db: ("err", code)


def core_touches(key, change):
    """Mock that also applies `change` to one account (to exercise the CPI rules)."""
    def go(cix, db):
        ok, db = core_withdraw(cix, db)
        if ok == "err":
            return (ok, db)
        db[key] = change(dict(get(db, key)))
        return ("ok", db)
    return go


def refuse_call(cix, db):
    raise ValueError("Core invoked when no CPI was planned")


# ---- checks ---------------------------------------------------------------------------

def run_checks(f, fixture):
    ix, pre, db1 = fixture_state(fixture)
    keys = ix["accs"]
    vault, dest, portfolio, authority, dex_vault = keys[0], keys[3], keys[5], keys[6], keys[8]
    want = fixture["expected"]
    pay = want["payout"]

    # 1. Instruction shape: the model's builder, the literal oracle, and the fixture's record.
    cix = build_core_op7(ix, pay, [])
    _, literal = oracle_tail(ix, db1, pay, [], core_nop)
    rec = want["cpi"]
    check(cix == literal, "builder differs from settleCpi")
    check([str(k) for k in cix["accs"]] == rec["accs"] and [str(k) for k in cix["signers"]] == rec["signers"]
          and [str(k) for k in cix["writable"]] == rec["writable"] and cix["ixd"] == rec["data"]
          and str(cix["prog"]) == rec["prog"], "Core Op 7 instruction differs from the fixture record")
    for n in range(MAX_LEGS + 1):
        trail = [9000 + i for i in range(n)]
        check(build_core_op7(ix, pay, trail) == oracle_tail(ix, db1, pay, trail, core_nop)[1],
              f"account metas differ with {n} trailing markets")

    def pfl(account_changes):
        db = copy.deepcopy(db1)
        a = db[portfolio]
        for off, value in account_changes:
            a = with_u64(a, off, value)
        db[portfolio] = a
        return db

    rich = [(F_CAPITAL, 10000), (F_LOCKED, 0), (F_TOTAL_IM, 100)]  # 8,200 / 5 >= 100 after the payout

    def lamports(delta):
        return lambda a: dict(a, lamports=a["lamports"] + delta)

    def owned_by_vault(db, key):
        db = copy.deepcopy(db)
        db[key] = dict(get(db, key), owner=ix["prog"], lamports=10)
        return db

    scenarios = [
        # name, start state, pay, trail, core, expected (status, code), expect a call
        ("fixture with coreNop", db1, pay, [], core_nop, ("ok", 0), True),
        ("mock withdraw succeeds", pfl(rich), pay, [], core_withdraw, ("ok", 0), True),
        ("zero payout skips Core", db1, 0, [], refuse_call, ("ok", 0), False),
        ("zero payout skips the IM cap", pfl([(F_CAPITAL, 0), (F_TOTAL_IM, 100)]), 0, [], refuse_call, ("ok", 0), False),
        ("eight trailing markets", db1, pay, [9000 + i for i in range(8)], core_nop, ("ok", 0), True),
        ("nine trailing markets", db1, pay, [9000 + i for i in range(9)], refuse_call, ("err", E_PARAMS), False),
        ("Core fails insufficientFunds", db1, pay, [], core_fails(108), ("err", 108), True),
        ("Core fails custom code", db1, pay, [], core_fails(0x1771), ("err", 0x1771), True),
        ("Core changes read-only authority", pfl(rich), pay, [], core_touches(authority, lamports(5)),
         ("err", CPI_VIOLATION), True),
        ("Core changes unpassed vault: discarded", pfl(rich), pay, [],
         core_touches(vault, lambda a: dict(a, data=bytes(len(a["data"])))), ("ok", 0), True),
        ("Core drains caller-owned writable account", owned_by_vault(pfl(rich), dex_vault), pay, [],
         core_touches(dex_vault, lamports(-1)), ("err", CPI_VIOLATION), True),
        ("Core credits caller-owned writable account", owned_by_vault(pfl(rich), dex_vault), pay, [],
         core_touches(dex_vault, lamports(+1)), ("ok", 0), True),
        ("exit gate: IM cap after payout", pfl([(F_CAPITAL, 2000), (F_TOTAL_IM, 100)]), 1800, [], core_withdraw,
         ("err", E_IMCAP), True),
        ("exit gate: same portfolio without the debit", pfl([(F_CAPITAL, 2000), (F_TOTAL_IM, 100)]), 1800, [],
         core_nop, ("ok", 0), True),
        ("exit gate: IM exactly at the cap", pfl([(F_CAPITAL, 300), (F_LOCKED, 200), (F_TOTAL_IM, 100)]), pay, [],
         core_nop, ("ok", 0), True),
        ("exit gate: IM one unit of capital under the cap", pfl([(F_CAPITAL, 299), (F_LOCKED, 200), (F_TOTAL_IM, 100)]),
         pay, [], core_nop, ("err", E_IMCAP), True),
        ("exit gate: capital plus locked overflows", pfl([(F_CAPITAL, 1), (F_LOCKED, MAX)]), pay, [], core_nop,
         ("err", E_OVERFLOW), True),
        ("exit gate: capital plus locked is exactly u64 max", pfl([(F_CAPITAL, 1), (F_LOCKED, MAX - 1)]), pay, [],
         core_nop, ("ok", 0), True),
        ("exit gate overflow also guards a zero payout", pfl([(F_CAPITAL, 1), (F_LOCKED, MAX)]), 0, [], refuse_call,
         ("err", E_OVERFLOW), False),
    ]
    results = {}
    for name, start, p, trail, core, expected, call in scenarios:
        model, calls = settle_instruction(f, ix, pre, start, p, trail, core)
        oracle, _ = oracle_tail(ix, start, p, trail, core)
        check(model[:2] == expected, f"{name}: model {model[:2]}, expected {expected}")
        check(oracle[:2] == expected, f"{name}: oracle {oracle[:2]}, expected {expected}")
        check(bool(calls) == call, f"{name}: Core called {len(calls)} times")
        if model[0] == "ok":
            check(model[2] == oracle[2], f"{name}: post-state differs from the oracle")
        else:
            check(model[2] == pre, f"{name}: an error kept partial state")
        results[name] = model[0] if model[0] == "ok" else hex(model[1])

    # The fixture's own outcome: vault, receipt and destTok bytes as recorded.
    (status, _, post), _ = settle_instruction(f, ix, pre, db1, pay, [], core_nop)
    for k, a in want["accounts_post"].items():
        check(post[int(k)]["data"].hex() == a["bytes_hex"], "fixture post-state bytes differ")

    # The mock withdraw moves exactly the payout and nothing unpassed.
    (status, _, post), _ = settle_instruction(f, ix, pre, pfl(rich), pay, [], core_withdraw)
    check(u64_at(post[dest]["data"], T_AMOUNT) == u64_at(db1[dest]["data"], T_AMOUNT) + pay, "destination credit")
    check(u64_at(post[portfolio]["data"], F_CAPITAL) == 10000 - pay, "portfolio debit")
    check(post[vault] == db1[vault] and post[keys[1]] == db1[keys[1]], "vault or receipt changed by the CPI")

    # Random agreement: payouts, trails, portfolios and callees mixed.
    rng = random.Random(0x0907)
    cores = [core_nop, core_withdraw, core_fails(108), core_fails(rng.getrandbits(32) + 1),
             core_touches(authority, lamports(1)), core_touches(vault, lambda a: dict(a, lamports=0))]
    histogram = {}
    for _ in range(3000):
        start = pfl([(F_CAPITAL, rng.choice((0, 1, 1800, 2000, rng.getrandbits(64)))),
                     (F_LOCKED, rng.choice((0, 1, MAX - 1, MAX, rng.getrandbits(64)))),
                     (F_TOTAL_IM, rng.choice((0, 100, 400, rng.getrandbits(64))))])
        p = rng.choice((0, 1, pay, rng.getrandbits(64)))
        trail = [9000 + i for i in range(rng.choice((0, 1, 8, 9, 12)))]
        core = rng.choice(cores)
        model, calls = settle_instruction(f, ix, pre, start, p, trail, core)
        oracle, _ = oracle_tail(ix, start, p, trail, core)
        check(model[:2] == oracle[:2], f"random tail: model {model[:2]} oracle {oracle[:2]}")
        check(model[2] == (oracle[2] if model[0] == "ok" else pre), "random tail: post-state differs")
        label = "ok" if model[0] == "ok" else hex(model[1])
        histogram[label] = histogram.get(label, 0) + 1
    return {"scenarios": results, "account_meta_trails_checked": MAX_LEGS + 1,
            "random_cases": 3000, "random_outcomes": dict(sorted(histogram.items()))}


MUTANTS = [
    ("trail bound 8 -> 9", "if trail_len > 8 { 2 }", "if trail_len > 9 { 2 }"),
    ("zero payout invokes Core", "if pay == 0 { 0 } else {", "if pay == 1 { 0 } else {"),
    ("IM cap divisor 5 -> 4", "(capital + locked_mm) / 5", "(capital + locked_mm) / 4"),
    ("overflow boundary off by one", "if capital > U64_MAX - locked_mm { 5 }", "if capital >= U64_MAX - locked_mm { 5 }"),
    ("IM cap error code", "if stage == 6 { 510 }", "if stage == 6 { 511 }"),
    ("CPI violation ignored", "if invoked && !accounts_ok { 4 }", "if false && !accounts_ok { 4 }"),
    ("callee error code dropped", "if stage == 3 { callee_error }", "if stage == 3 { 1 }"),
]


def run_mutants(home, fixture):
    original = SOURCE.read_text(encoding="utf-8")
    results = {}
    with TemporaryDirectory(prefix="percolator-crust-tail-mutants-") as tmp:
        path = Path(tmp) / "vault_op9_tail.crust"
        for name, old, new in [("unmodified", "", "")] + MUTANTS:
            check(name == "unmodified" or original.count(old) == 1, "mutation site not unique: " + name)
            path.write_text(original.replace(old, new) if old else original, encoding="utf-8")
            try:
                f, _ = compiled(home, Path(tmp), path)
                run_checks(f, fixture)
                results[name] = "accepted"
            except ValueError as e:
                results[name] = "refused: " + str(e)[:120]
    ok = results["unmodified"] == "accepted" and all(v.startswith("refused") for k, v in results.items() if k != "unmodified")
    return ok, results


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--crust-home", type=Path, required=True)
    p.add_argument("--fixture", type=Path, default=HERE.parent / "tools/fixtures/op9/settle-positive.json")
    p.add_argument("--allow-unpinned-local-tree", action="store_true",
                   help="developer-only; labels the receipt as unpinned")
    p.add_argument("--mutants", action="store_true", help="require the replay to refuse edited models")
    a = p.parse_args()
    home = a.crust_home.resolve()
    if not a.allow_unpinned_local_tree:
        rev = subprocess.check_output(["git", "-C", str(home), "rev-parse", "HEAD"], text=True).strip()
        check(rev == PIN and not subprocess.check_output(["git", "-C", str(home), "status", "--porcelain"]),
              "use the pinned, clean Crust checkout")
    raw = a.fixture.read_bytes()
    fixture = json.loads(raw)
    if a.mutants:
        ok, results = run_mutants(home, fixture)
        print(json.dumps({"mutants": len(MUTANTS), "all_refused_and_original_accepted": ok, "results": results}, indent=2))
        sys.exit(0 if ok else 1)
    with TemporaryDirectory(prefix="percolator-crust-tail-") as tmp:
        f, py = compiled(home, Path(tmp))
        record = {"schema": "percolator/crust-op9-tail-model/v1",
                  "scope": "Vault Op 9 paying tail: Core Op 7 instruction, local mock CPI, account rules, exit gate, rollback",
                  "crust_checkout_pin_verified": not a.allow_unpinned_local_tree,
                  "crust_pin": PIN, "reference_commit": REFERENCE,
                  "reference_functions": ["settleCpi", "settlePay", "settleTail", "exitGate"],
                  "svm_antt_commit_read": SVM_ANTT_READ, "svm_antt_functions": ["invoke", "okAll", "okChange", "restrict"],
                  "fixture_sha256": digest(raw), "source_sha256": digest(SOURCE.read_bytes()),
                  "generated_python_sha256": py, "constants_traced": trace_constants(),
                  "oracle": "literal transcription of the AnTT tail and svm-antt invoke over account maps",
                  "checks": run_checks(f, fixture),
                  "core_program_executed": False, "token_program_executed": False, "runtime_executed": False,
                  "upstream_executable_replayed": False, "sbf_executed": False, "deployed": False}
    print(json.dumps(record, indent=2))


if __name__ == "__main__":
    main()
