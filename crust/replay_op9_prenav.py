#!/usr/bin/env python3
"""Replay the Crust Vault Op 9 pre-NAV guard model (AnTT `settleChecks1`).

The oracle below is a literal, unbounded-integer transcription of the forty guards in
the pinned reference. It reads raw account bytes. The adapter reduces the same
accounts to scalars for the Crust model. The two must agree on the first failed
guard and its numeric error. This is model agreement, not a run of the AnTT checker.
"""
import argparse
import copy
import hashlib
import itertools
import json
from pathlib import Path
import random
import subprocess
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
MAX = (1 << 64) - 1
SOURCE = HERE / "vault_op9_prenav.crust"
PIN = "d435a917441abc7323a6ace64787cc5f73b56006"
REFERENCE = "1c1f9414541822e4005f729cf5f044ca0394d94e"

# Constants from the reference: Layout.antt, Errors.antt, Core.antt and svm.Spl offsets.
MAGIC_PVAULT, MAGIC_PVREC = 0x544C5650, 0x524C5650
VAULT_SIZE, VREC_SIZE = 304, 152
V_PERC, V_DEX, V_LOCKUP, V_TOTAL_PENDING = 8, 40, 136, 296
VR_VAULT, VR_OWNER, VR_LAST_DEPOSIT, VR_PENDING, VR_UNLOCK = 8, 40, 80, 88, 96
T_MINT, T_OWNER, T_STATE = 0, 32, 108
D_QUOTE_MINT, F_TOTAL_IM = 8, 104
TOKEN = 0xa900ff7e85f58c3a91375b5fed85b41cac79ebce46e1cbd993a165d7e1f6dd06
TOKEN_2022 = 0xfc8ba1d828f9bdfe270db9834dfc1ab6dacd6ce4bc5d4218de8f75eee1f6dd06
E_INVALID_IX, E_INVALID_ACCT = 0x300000000, 0x400000000
E_ILLEGAL_OWNER, E_OVERFLOW, E_TOO_SMALL = 0x1200000000, 0x1800000000, 0x500000000
E_MAGIC, E_ALIASED, E_OWNER, E_MINT, E_TOKPROG, E_DEX = 100, 109, 111, 112, 120, 127
E_PROG, E_VAULT, E_FEETOK, E_LOCKUP, E_NOTREQ, E_TIMER = 503, 506, 505, 501, 512, 514
GUARDS = 40

# Each constant above, by its name in the AnTT sources of this repository
# (identical to the reference commit). svm-antt offsets are not in this repository.
TRACED = {"MAGIC_PVAULT": MAGIC_PVAULT, "MAGIC_PVREC": MAGIC_PVREC, "VAULT_SIZE": VAULT_SIZE,
          "VREC_SIZE": VREC_SIZE, "V_percProg": V_PERC, "V_dex": V_DEX, "V_lockupSlots": V_LOCKUP,
          "V_totalPendingShares": V_TOTAL_PENDING, "VR_vault": VR_VAULT, "VR_owner": VR_OWNER,
          "VR_lastDepositSlot": VR_LAST_DEPOSIT, "VR_pending": VR_PENDING, "VR_unlock": VR_UNLOCK,
          "D_quoteMint": D_QUOTE_MINT, "F_totalIm": F_TOTAL_IM,
          "invalidInstructionData": E_INVALID_IX, "invalidAccountData": E_INVALID_ACCT,
          "illegalOwner": E_ILLEGAL_OWNER, "arithmeticOverflow": E_OVERFLOW,
          "invalidMagic": E_MAGIC, "aliasedAccounts": E_ALIASED, "ownerMismatch": E_OWNER,
          "mintMismatch": E_MINT, "invalidTokenProg": E_TOKPROG, "dexMismatch": E_DEX,
          "progMismatchV": E_PROG, "vaultMismatch": E_VAULT, "feeTokBad": E_FEETOK,
          "lockupActive": E_LOCKUP, "withdrawNotRequestedV": E_NOTREQ,
          "withdrawTimerActiveV": E_TIMER}
TRACE_SOURCES = ("src/Vault/Layout.antt", "src/Errors.antt", "src/Core.antt")


def trace_constants():
    """Every traced constant equals its single `NAME = literal` definition; returns file:line."""
    import re
    where = {}
    for rel in TRACE_SOURCES:
        lines = (HERE.parent / rel).read_text(encoding="utf-8").splitlines()
        for no, line in enumerate(lines, 1):
            m = re.fullmatch(r"([A-Za-z_][A-Za-z0-9_]*) = (0x[0-9a-fA-F]+|[0-9]+)", line.strip())
            if m and m.group(1) in TRACED:
                check(m.group(1) not in where, "constant defined twice: " + m.group(1))
                check(int(m.group(2), 0) == TRACED[m.group(1)], "constant differs from the AnTT source: " + m.group(1))
                where[m.group(1)] = f"{rel}:{no}"
    check(set(where) == set(TRACED), "untraced constants: " + repr(sorted(set(TRACED) - set(where))))
    return dict(sorted(where.items()))


def check(condition, message):
    if not condition:
        raise ValueError(message)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def compiled(home, out):
    source = SOURCE.read_text(encoding="utf-8")
    output = out / "vault_op9_prenav_compiled.py"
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


# ---- synthetic instruction and accounts -------------------------------------------

def le(data, offset, size):
    """Little-endian read; bytes past the end of a short account read as zero."""
    return int.from_bytes(bytes(data[offset:offset + size]), "little")


def put(data, offset, size, value):
    if offset + size <= len(data):
        data[offset:offset + size] = value.to_bytes(size, "little")


def base_case(fixture):
    accounts = {int(k): {"owner": v["owner"], "bytes": bytearray.fromhex(v["bytes_hex"])}
                for k, v in fixture["accounts_pre"].items()}
    spec = sorted(fixture["instruction"]["accounts"], key=lambda x: x["idx"])
    return {"keys": [int(x["key"]) for x in spec],
            "writable": [bool(x["writable"]) for x in spec],
            "data": list(fixture["instruction"]["data"]),
            "prog": fixture["instruction"]["prog"],
            "slot": fixture["scenario"]["slot"],
            "dup": None, "accounts": accounts}


def account(case, key):
    return case["accounts"].get(key, {"owner": 0, "bytes": bytearray()})


def oracle(case):
    """First failed guard (1..40) and its error, from raw bytes. (0, 0) means accepted."""
    keys, slot, prog = case["keys"], case["slot"], case["prog"]
    n = len(keys)
    k = lambda i: keys[i] if i < n else 0
    dup = (lambda i: case["dup"][i]) if case["dup"] is not None else (lambda i: k(i) in keys[:i])
    wr = lambda i: i < len(case["writable"]) and case["writable"][i]
    v, r, d = account(case, k(0)), account(case, k(1)), account(case, k(3))
    dex, pfl = account(case, k(4)), account(case, k(5))
    vb, rb, db_, xb, pb = v["bytes"], r["bytes"], d["bytes"], dex["bytes"], pfl["bytes"]
    last_dep, lockup = le(rb, VR_LAST_DEPOSIT, 8), le(vb, V_LOCKUP, 8)
    burn = le(rb, VR_PENDING, 8)
    tok_ok = lambda x: x in (TOKEN, TOKEN_2022)
    guards = [(n >= 11 and len(case["data"]) >= 1, E_INVALID_IX)]
    guards += [(not dup(i), E_ALIASED) for i in range(11)]
    guards += [(wr(0), E_INVALID_ACCT), (wr(1), E_INVALID_ACCT), (wr(2), E_INVALID_ACCT),
               (k(1) != k(2), E_ALIASED),
               (v["owner"] == prog, E_ILLEGAL_OWNER), (len(vb) == VAULT_SIZE, E_INVALID_ACCT),
               (le(vb, 0, 4) == MAGIC_PVAULT, E_MAGIC),
               (k(10) == le(vb, V_PERC, 32), E_PROG), (k(4) == le(vb, V_DEX, 32), E_DEX),
               (tok_ok(k(9)), E_TOKPROG),
               (r["owner"] == prog, E_ILLEGAL_OWNER), (len(rb) == VREC_SIZE, E_INVALID_ACCT),
               (le(rb, 0, 4) == MAGIC_PVREC, E_MAGIC), (le(rb, VR_VAULT, 32) == k(0), E_VAULT),
               (le(rb, VR_OWNER, 32) == k(2), E_OWNER),
               (tok_ok(d["owner"]), E_FEETOK), (len(db_) >= 165, E_FEETOK),
               (le(db_, T_STATE, 1) == 1, E_FEETOK),
               (le(db_, T_OWNER, 32) == le(rb, VR_OWNER, 32), E_OWNER),
               (len(xb) >= D_QUOTE_MINT + 32, E_TOO_SMALL),
               (le(db_, T_MINT, 32) == le(xb, D_QUOTE_MINT, 32), E_MINT),
               (last_dep + lockup <= MAX, E_OVERFLOW), (last_dep + lockup <= slot, E_LOCKUP),
               (len(pb) >= F_TOTAL_IM + 8, E_TOO_SMALL),
               (le(pb, F_TOTAL_IM, 8) == 0 or last_dep < slot, E_LOCKUP),
               (burn > 0, E_NOTREQ), (le(rb, VR_UNLOCK, 8) <= slot, E_TIMER),
               (burn <= le(vb, V_TOTAL_PENDING, 8), E_OVERFLOW)]
    check(len(guards) == GUARDS, "oracle must list forty guards")
    return next(((i, err) for i, (ok, err) in enumerate(guards, 1) if not ok), (0, 0))


def model_scalars(case, fill=None):
    """Reduce the same accounts to the scalar inputs of `pre_nav_guard`.

    With `fill`, a field that does not fit inside its account reads as all-ones
    bytes instead of zero. Every such field sits behind a size guard that has
    already failed, so the outcome must not change.
    """
    ids = {}

    def le(data, offset, size):
        if fill and offset + size > len(data):
            return (1 << (8 * size)) - 1
        return globals()["le"](data, offset, size)

    def ident(value):
        return ids.setdefault(value, len(ids) + 1)

    keys, n = case["keys"], len(case["keys"])
    k = lambda i: keys[i] if i < n else 0
    dup = (lambda i: case["dup"][i]) if case["dup"] is not None else (lambda i: k(i) in keys[:i])
    first_dup = next((i for i in range(11) if dup(i)), 11)
    wr = lambda i: i < len(case["writable"]) and case["writable"][i]
    v, r, d = account(case, k(0)), account(case, k(1)), account(case, k(3))
    dex, pfl = account(case, k(4)), account(case, k(5))
    vb, rb, db_, xb, pb = v["bytes"], r["bytes"], d["bytes"], dex["bytes"], pfl["bytes"]
    return (n, len(case["data"]), first_dup, wr(0), wr(1), wr(2),
            ident(k(1)), ident(k(2)), ident(k(0)), ident(k(4)), ident(k(9)), ident(k(10)),
            ident(case["prog"]), ident(TOKEN), ident(TOKEN_2022),
            ident(v["owner"]), len(vb), le(vb, 0, 4), ident(le(vb, V_PERC, 32)), ident(le(vb, V_DEX, 32)),
            le(vb, V_LOCKUP, 8), le(vb, V_TOTAL_PENDING, 8),
            ident(r["owner"]), len(rb), le(rb, 0, 4), ident(le(rb, VR_VAULT, 32)), ident(le(rb, VR_OWNER, 32)),
            le(rb, VR_LAST_DEPOSIT, 8), le(rb, VR_UNLOCK, 8), le(rb, VR_PENDING, 8),
            ident(d["owner"]), len(db_), le(db_, T_STATE, 1), ident(le(db_, T_OWNER, 32)), ident(le(db_, T_MINT, 32)),
            len(xb), ident(le(xb, D_QUOTE_MINT, 32)), len(pb), le(pb, F_TOTAL_IM, 8),
            case["slot"])


def model_outcome(f, case):
    guard = f("pre_nav_guard", *model_scalars(case))
    filled = f("pre_nav_guard", *model_scalars(case, fill=True))
    check(filled == guard, f"a field read past an account changed the outcome: {guard} vs {filled}")
    return guard, f("pre_nav_error", guard)


def settle_pre_nav(f, case, nav_provider):
    """Model of the call order: no NAV step runs unless every pre-NAV guard passes."""
    guard, error = model_outcome(f, case)
    if guard != 0:
        return ("refused", guard, error)
    return ("nav", nav_provider(case))


# ---- mutations: one per guard ------------------------------------------------------

def mutators(original_keys):
    m = {}

    def acct(case, index):
        # Mutate the account by its original key, even after another mutation changed the key list.
        return case["accounts"].setdefault(original_keys[index], {"owner": 0, "bytes": bytearray()})

    m[1] = lambda c: c.update(keys=c["keys"][:10], writable=c["writable"][:10])

    def dup_at(i):
        def go(c):
            if i == 0:
                c["dup"] = [True] + [False] * 10
            elif i < len(c["keys"]):
                c["keys"][i] = c["keys"][i - 1]
        return go
    for i in range(11):
        m[2 + i] = dup_at(i)
    for i in range(3):
        m[13 + i] = (lambda i: lambda c: c["writable"].__setitem__(i, False) if i < len(c["writable"]) else None)(i)

    def same_owner(c):
        if len(c["keys"]) > 2:
            c["keys"][2] = c["keys"][1]
        c["dup"] = [False] * 11
    m[16] = same_owner
    m[17] = lambda c: acct(c, 0).update(owner=999)
    m[18] = lambda c: acct(c, 0).update(bytes=acct(c, 0)["bytes"][:303])
    m[19] = lambda c: put(acct(c, 0)["bytes"], 0, 4, 0)
    def set_key(i, value):
        return lambda c: c["keys"].__setitem__(i, value) if i < len(c["keys"]) else None
    m[20], m[21], m[22] = set_key(10, 7777), set_key(4, 7778), set_key(9, 7779)
    m[23] = lambda c: acct(c, 1).update(owner=999)
    m[24] = lambda c: acct(c, 1).update(bytes=acct(c, 1)["bytes"][:151])
    m[25] = lambda c: put(acct(c, 1)["bytes"], 0, 4, 0)
    m[26] = lambda c: put(acct(c, 1)["bytes"], VR_VAULT, 32, 999)
    m[27] = lambda c: put(acct(c, 1)["bytes"], VR_OWNER, 32, 999)
    m[28] = lambda c: acct(c, 3).update(owner=999)
    m[29] = lambda c: acct(c, 3).update(bytes=acct(c, 3)["bytes"][:164])
    m[30] = lambda c: put(acct(c, 3)["bytes"], T_STATE, 1, 0)
    m[31] = lambda c: put(acct(c, 3)["bytes"], T_OWNER, 32, 999)
    m[32] = lambda c: acct(c, 4).update(bytes=acct(c, 4)["bytes"][:39])
    m[33] = lambda c: put(acct(c, 3)["bytes"], T_MINT, 32, 999)
    m[34] = lambda c: put(acct(c, 0)["bytes"], V_LOCKUP, 8, MAX)
    m[35] = lambda c: put(acct(c, 0)["bytes"], V_LOCKUP, 8, 1000)
    m[36] = lambda c: acct(c, 5).update(bytes=acct(c, 5)["bytes"][:111])

    def active_im(c):
        put(acct(c, 1)["bytes"], VR_LAST_DEPOSIT, 8, c["slot"])
        put(acct(c, 5)["bytes"], F_TOTAL_IM, 8, 5)
    m[37] = active_im
    m[38] = lambda c: put(acct(c, 1)["bytes"], VR_PENDING, 8, 0)
    m[39] = lambda c: put(acct(c, 1)["bytes"], VR_UNLOCK, 8, c["slot"] + 1)
    m[40] = lambda c: put(acct(c, 0)["bytes"], V_TOTAL_PENDING, 8, 2499)
    check(sorted(m) == list(range(1, GUARDS + 1)), "one mutation per guard")
    return m


def mutated(base, picks, mutate):
    case = copy.deepcopy(base)
    for g in picks:
        mutate[g](case)
    return case


# ---- checks --------------------------------------------------------------------------

def compare(f, case, label):
    expected, actual = oracle(case), model_outcome(f, case)
    check(expected == actual, f"pre-NAV mismatch {label}: oracle {expected} model {actual}")
    return actual


def run_checks(f, fixture):
    base = base_case(fixture)
    check(compare(f, base, "shared fixture") == (0, 0), "the shared fixture must pass every pre-NAV guard")
    mutate = mutators(base["keys"])
    outcomes = {}
    # One failure at a time: each control trips exactly its own guard.
    for g in range(1, GUARDS + 1):
        got = compare(f, mutated(base, [g], mutate), f"single {g}")
        check(got[0] == g, f"control {g} tripped guard {got[0]}")
        outcomes[g] = got[1]
    # Every pair, in both orders: competing failures keep the reference order.
    pairs = 0
    for a, b in itertools.product(range(1, GUARDS + 1), repeat=2):
        compare(f, mutated(base, [a, b], mutate), f"pair {a},{b}")
        pairs += 1
    # Random multi-failure subsets, mixed order.
    rng = random.Random(0x1C1F)
    subsets = 0
    for _ in range(6000):
        picks = [rng.randrange(1, GUARDS + 1) for _ in range(rng.randrange(3, 9))]
        got = compare(f, mutated(base, picks, mutate), f"subset {picks}")
        subsets += 1
    # Byte-level fuzz: flip fields and sizes directly.
    fuzz, histogram = 0, {}
    for _ in range(6000):
        case = copy.deepcopy(base)
        for _ in range(rng.randrange(1, 5)):
            key = rng.choice(list(case["accounts"]))
            acct = case["accounts"][key]
            kind = rng.randrange(4)
            if kind == 0 and acct["bytes"]:
                acct["bytes"][rng.randrange(len(acct["bytes"]))] = rng.choice((0, 1, 255, rng.getrandbits(8)))
            elif kind == 1:
                acct["bytes"] = acct["bytes"][:rng.randrange(len(acct["bytes"]) + 1)]
            elif kind == 2:
                acct["owner"] = rng.choice((0, 101, 102, 999, TOKEN, TOKEN_2022))
            else:
                case["slot"] = rng.choice((0, 50, 122, 123, 124, MAX))
        got = compare(f, case, "fuzz")
        histogram[got[0]] = histogram.get(got[0], 0) + 1
        fuzz += 1
    # Exact u64 boundary of the lockup sum: it fits, so the overflow guard passes
    # and the lockup guard refuses; one more slot overflows.
    boundary = 0
    for extra, want in ((0, 35), (1, 34)):
        case = copy.deepcopy(base)
        last = le(account(case, case["keys"][1])["bytes"], VR_LAST_DEPOSIT, 8)
        check(last > 0, "boundary case needs a nonzero deposit slot")
        put(account(case, case["keys"][0])["bytes"], V_LOCKUP, 8, MAX - last + extra)
        check(compare(f, case, f"lockup sum {extra} past u64 max")[0] == want, "lockup sum boundary")
        boundary += 1
    # Truncated and missing inputs refuse before reading anything else.
    for count in range(0, 11):
        case = copy.deepcopy(base)
        case["keys"], case["writable"] = case["keys"][:count], case["writable"][:count]
        check(compare(f, case, f"{count} accounts") == (1, E_INVALID_IX), "short account list admitted")
    empty = copy.deepcopy(base)
    empty["data"] = []
    check(compare(f, empty, "empty data") == (1, E_INVALID_IX), "empty instruction data admitted")
    bare = copy.deepcopy(base)
    bare["accounts"] = {}
    check(compare(f, bare, "no accounts")[0] != 0, "missing accounts admitted")
    # No NAV call on refusal; exactly one on acceptance.
    calls = []
    nav = lambda case: calls.append(1) or 40000
    refused = 0
    for g in range(1, GUARDS + 1):
        before = len(calls)
        result = settle_pre_nav(f, mutated(base, [g], mutate), nav)
        check(result[0] == "refused" and result[1] == g and len(calls) == before, f"NAV reached after guard {g}")
        refused += 1
    check(settle_pre_nav(f, base, nav) == ("nav", 40000) and len(calls) == 1, "NAV not reached on acceptance")
    return {"single_failure_controls": GUARDS,
            "errors_by_guard": {str(g): hex(e) if e > 1000 else e for g, e in outcomes.items()},
            "pair_cases": pairs, "multi_failure_cases": subsets,
            "byte_fuzz_cases": fuzz, "byte_fuzz_first_failed_guard": {str(k): v for k, v in sorted(histogram.items())},
            "truncated_input_cases": 13, "lockup_boundary_cases": boundary, "nav_calls_on_refusal": 0,
            "refusals_checked_for_nav": refused}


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
    with TemporaryDirectory(prefix="percolator-crust-prenav-") as tmp:
        f, py = compiled(home, Path(tmp))
        record = {"schema": "percolator/crust-op9-prenav-model/v1",
                  "scope": "Vault Op 9 pre-NAV guard order over synthetic accounts and the shared positive fixture",
                  "crust_checkout_pin_verified": not a.allow_unpinned_local_tree,
                  "crust_pin": PIN, "reference_commit": REFERENCE, "reference_function": "settleChecks1",
                  "fixture_sha256": digest(raw), "source_sha256": digest(SOURCE.read_bytes()),
                  "generated_python_sha256": py,
                  "oracle": "literal forty-guard Python transcription over raw account bytes, unbounded integers",
                  "checks": run_checks(f, json.loads(raw)),
                  "constants_traced": trace_constants(),
                  "reads_past_end_filled_with_ones_agree": True,
                  "unreachable_with_key_equality_duplicates": [2, 16],
                  "upstream_executable_replayed": False, "nav_modeled": False, "cpi_modeled": False,
                  "sbf_executed": False, "kernel_checked": False, "deployed": False}
    print(json.dumps(record, indent=2))


if __name__ == "__main__":
    main()
