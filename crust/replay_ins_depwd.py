#!/usr/bin/env python3
"""Replay the InsuranceModule's paying ops, Op 1 Deposit and Op 2 Withdraw, in Crust.

Covers depositChecks, depositEffects, depositCpi and deposit, and withdrawChecks,
wLocal, wQueue, payChecks, withdrawCpi and withdraw, from src/Ins/Module.antt, with
svm-antt `invoke` (read at 0257302) around the Core CPI.

Inputs and expected results are the recorded literals in src/Abi.antt:
fx-ins-deposit-receipt, fx-ins-deposit-pool, fx-ins-deposit-fresh,
fx-ins-deposit-fresh-unsigned, fx-cpi-deposit(-meta), fx-ins-withdraw-receipt,
fx-ins-withdraw-pool, fx-ins-withdraw-min, fx-ins-withdraw-paid(-receipt) and
fx-cpi-withdraw(-meta), with the fixture Core programs coreNop, coreFail and coreRef.
The Crust model is ins_depwd.crust, run through both the interpreter and the generated
Python. The oracle is a literal Python transcription of the AnTT lists and of
svm-antt invoke over account maps. Model and oracle must agree on every outcome,
error code, account and Core instruction.

This is model agreement. No AnTT checker, Core program, token program or runtime is
run; the Core programs here are the fixture mocks and synthetic ones written to
exercise the CPI rules. The fx-linked-* fixtures (coreProgram over the token program)
are not covered.
"""
import argparse
import copy
import importlib.util
import json
from pathlib import Path
import random
import re
import subprocess
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
ABI = ROOT / "src/Abi.antt"
SOURCE = HERE / "ins_depwd.crust"
PIN = "d435a917441abc7323a6ace64787cc5f73b56006"
REFERENCE = "1c1f9414541822e4005f729cf5f044ca0394d94e"
SVM_ANTT_READ = "0257302fc7e4acd4704ca69f3fd8af4973deaf75"
MAX = (1 << 64) - 1
U64 = 1 << 64


def _load(name):
    spec = importlib.util.spec_from_file_location(name, HERE / (name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_op56 = _load("replay_op56")
check, digest, nums = _op56.check, _op56.digest, _op56.nums
abi_ix, abi_db, abi_bytes, abi_code = _op56.abi_ix, _op56.abi_db, _op56.abi_bytes, _op56.abi_code
get, rd, apply, compiled = _op56.get, _op56.rd, _op56.apply, _op56.compiled

C = {"MAGIC_INS_POOL": 0x50534E49, "MAGIC_INS_RECPT": 0x52534E49, "MAGIC_MARKET": 0x50544B4D,
     "DEAD_INS_SHARES": 1000, "POOL_SIZE": 168, "REC_SIZE": 136, "MKT_SIZE": 464,
     "STATUS_ACTIVE": 0, "BPS_DEN": 10000,
     "P_magic": 0, "P_poolKind": 5, "P_cooldownSlots": 8, "P_totalShares": 16, "P_percolatorProg": 24,
     "P_dex": 56, "P_market": 88, "P_quoteMint": 120, "P_withdrawDelaySlots": 152, "P_marketId": 160,
     "R_magic": 0, "R_lastDepositBucket": 4, "R_shares": 8, "R_pool": 16, "R_owner": 48,
     "R_lastDepositSlot": 80, "R_pending": 88, "R_unlock": 96, "R_startSlot": 104,
     "R_requestSlot": 112, "R_exitCap": 120, "R_minShares": 128,
     "M_magic": 0, "M_status": 4, "M_maxFrontBps": 6, "M_marketId": 8, "M_insurance": 184,
     "M_insFronted": 360, "M_buffer": 400,
     "OP_DEPOSIT_INSURANCE": 8, "OP_WITHDRAW_INSURANCE": 9, "OP_DEPOSIT_BUFFER": 24, "OP_WITHDRAW_BUFFER": 25,
     "invalidInstructionData": 0x300000000, "invalidAccountData": 0x400000000,
     "missingRequiredSignature": 0x800000000, "illegalOwner": 0x1200000000,
     "arithmeticOverflow": 0x1800000000, "invalidMagic": 100, "invalidStatus": 101, "invalidParams": 103,
     "insufficientFunds": 108, "aliasedAccounts": 109, "marketMismatch": 110, "ownerMismatch": 111,
     "nonzeroState": 119, "invalidTokenProg": 120,
     "progMismatch": 500, "dexMismatchI": 501, "mktMismatch": 502, "mintMismatchI": 503, "poolMismatch": 504,
     "cooldownActive": 505, "poolWipedOut": 508, "minSharesNotMet": 510, "withdrawNotRequested": 511,
     "withdrawExceedsRequest": 512, "withdrawTimerActive": 513, "minPayoutNotMet": 515}
TRACE_SOURCES = ("src/Ins/Layout.antt", "src/Core.antt", "src/Errors.antt")
# svm-antt, not vendored here: src/Cpi.antt (CPI_VIOLATION) and src/Spl.antt (token program ids).
CPI_VIOLATION = 0x1f00000000
TOKEN_PROGRAM = 0xa900ff7e85f58c3a91375b5fed85b41cac79ebce46e1cbd993a165d7e1f6dd06
TOKEN_2022_PROGRAM = 0xfc8ba1d828f9bdfe270db9834dfc1ab6dacd6ce4bc5d4218de8f75eee1f6dd06


def trace_constants():
    """Every constant must appear as `NAME = literal` with this value; repeats must agree."""
    where = {}
    for rel in TRACE_SOURCES:
        for no, line in enumerate((ROOT / rel).read_text(encoding="utf-8").splitlines(), 1):
            m = re.fullmatch(r"([A-Za-z_][A-Za-z0-9_]*) = (0x[0-9a-fA-F]+|[0-9]+)", line.strip())
            if m and m.group(1) in C:
                check(int(m.group(2), 0) == C[m.group(1)], "constant differs from the AnTT source: " + m.group(1))
                where.setdefault(m.group(1), []).append(f"{rel}:{no}")
    check(set(where) == set(C), "untraced constants: " + repr(sorted(set(C) - set(where))))
    return {k: ", ".join(v) for k, v in sorted(where.items())}


# ---- oracle: literal transcription of the AnTT lists and svm-antt invoke -----------

class Ctx:
    def __init__(self, ix, db):
        self.ix, self.db = ix, db

    def key(self, i):
        return self.ix["accs"][i] if i < len(self.ix["accs"]) else 0

    def fld(self, w, k, o):
        return rd(w, get(self.db, k)["data"], o)

    def len(self, k):
        return len(get(self.db, k)["data"])

    def owner(self, k):
        return get(self.db, k)["owner"]

    def signer(self, i):
        return self.key(i) in self.ix["signers"]

    def writable(self, i):
        return self.key(i) in self.ix["writable"]

    def is_dup(self, i):
        return self.key(i) in self.ix["accs"][:i]


def muldiv_ok(a, b, d):
    return 0 < d and a * b // d < U64


def tok_prog_ok(k):
    return k in (TOKEN_PROGRAM, TOKEN_2022_PROGRAM)


def sat_add(a, b):
    return U64 - 1 if U64 - 1 - b < a else a + b


def kind_of(c):
    return c.fld(1, c.key(0), C["P_poolKind"]) if len(c.ix["accs"]) >= 1 and C["P_poolKind"] < c.len(c.key(0)) else 0


def pool_checks(c, p):
    return [(c.owner(p) == c.ix["prog"], C["illegalOwner"]),
            (C["POOL_SIZE"] <= c.len(p), C["invalidAccountData"]),
            (c.fld(4, p, C["P_magic"]) == C["MAGIC_INS_POOL"], C["invalidMagic"])]


def receipt_checks(c, r, p, o):
    return [(c.owner(r) == c.ix["prog"], C["illegalOwner"]),
            (c.len(r) == C["REC_SIZE"], C["invalidAccountData"]),
            (c.fld(4, r, C["R_magic"]) == C["MAGIC_INS_RECPT"], C["invalidMagic"]),
            (c.fld(32, r, C["R_pool"]) == p, C["poolMismatch"]),
            (c.fld(32, r, C["R_owner"]) == o, C["ownerMismatch"])]


def non_dup(c, n):
    return [(not c.is_dup(i), C["aliasedAccounts"]) for i in range(n)]


def step(checks, effects, db):
    for ok, code in checks:
        if not ok:
            return ("err", code)
    return ("ok", apply(effects, db))


def core_ix(ix, prog, accs, w, s, op, amt):
    return {"prog": prog, "accs": accs, "signers": s, "writable": w,
            "ixd": [op] + list(amt.to_bytes(8, "little")), "slot": ix["slot"]}


def ok_change(cid, me, w, a, b):
    same = a["lamports"] == b["lamports"] and a["owner"] == b["owner"] and a["data"] == b["data"]
    return same or (w and (a["owner"] != me or cid == me or
                           (a["owner"] == b["owner"] and a["data"] == b["data"] and a["lamports"] <= b["lamports"])))


def invoke(callee, me, cix, db):
    res = callee(copy.deepcopy(cix), copy.deepcopy(db))
    if res[0] == "err":
        return res
    post = res[1]
    if all(ok_change(cix["prog"], me, k in cix["writable"], get(db, k), get(post, k)) for k in cix["accs"]):
        out = copy.deepcopy(db)
        for k in cix["accs"]:
            if k in post:
                out[k] = post[k]
        return ("ok", out)
    return ("err", CPI_VIOLATION)


def oracle_deposit_parts(ix, db):
    c = Ctx(ix, db)
    k = kind_of(c)
    p, r, o, m = c.key(0), c.key(1), c.key(2), c.key(4)
    amt = rd(8, ix["ixd"], 1)
    min_sh = rd(8, ix["ixd"], 9) if 17 <= len(ix["ixd"]) else 0
    ins, fro, buf = c.fld(8, m, C["M_insurance"]), c.fld(8, m, C["M_insFronted"]), c.fld(8, m, C["M_buffer"])
    nav = sat_add(ins, fro) if k == 0 else buf
    tn = ins + fro if k == 0 else buf
    S = c.fld(8, p, C["P_totalShares"])
    fresh = c.fld(4, r, C["R_magic"]) == 0
    old_sh = 0 if fresh else c.fld(8, r, C["R_shares"])
    old_min = 0 if fresh else c.fld(8, r, C["R_minShares"])
    front = c.fld(2, m, C["M_maxFrontBps"])

    def minted():
        if S == 0:
            return max(amt - C["DEAD_INS_SHARES"], 0)
        return amt * S // tn if tn < U64 else amt // 2 * S // ((tn + 1) // 2)

    def mint_ok():
        return muldiv_ok(amt, S, tn) if tn < U64 else muldiv_ok(amt // 2, S, (tn + 1) // 2)

    checks = [(lambda: 10 <= len(ix["accs"]) and (len(ix["ixd"]) == 9 or 17 <= len(ix["ixd"])), C["invalidInstructionData"])]
    checks += [((lambda i=i: not c.is_dup(i)), C["aliasedAccounts"]) for i in range(10)]
    checks += [(lambda: c.writable(0), C["invalidAccountData"]), (lambda: c.writable(1), C["invalidAccountData"]),
               (lambda: c.signer(2), C["missingRequiredSignature"]), (lambda: c.writable(3), C["invalidAccountData"]),
               (lambda: c.writable(4), C["invalidAccountData"]), (lambda: c.writable(5), C["invalidAccountData"]),
               (lambda: c.writable(7), C["invalidAccountData"])]
    checks += [((lambda ok=ok: ok), e) for ok, e in pool_checks(c, p)]
    checks += [
        (lambda: tok_prog_ok(c.key(8)), C["invalidTokenProg"]),
        (lambda: 0 < amt, C["invalidParams"]),
        (lambda: c.key(9) == c.fld(32, p, C["P_percolatorProg"]), C["progMismatch"]),
        (lambda: c.key(3) == c.fld(32, p, C["P_dex"]), C["dexMismatchI"]),
        (lambda: m == c.fld(32, p, C["P_market"]), C["mktMismatch"]),
        (lambda: c.key(6) == c.fld(32, p, C["P_quoteMint"]), C["mintMismatchI"]),
        (lambda: c.owner(m) == c.key(9), C["illegalOwner"]),
        (lambda: C["MKT_SIZE"] <= c.len(m), C["invalidAccountData"]),
        (lambda: c.fld(4, m, C["M_magic"]) == C["MAGIC_MARKET"], C["invalidMagic"]),
        (lambda: c.fld(8, p, C["P_marketId"]) == c.fld(8, m, C["M_marketId"]), C["marketMismatch"]),
        (lambda: c.fld(1, m, C["M_status"]) == C["STATUS_ACTIVE"], C["invalidStatus"]),
        (lambda: k != 0 or muldiv_ok(nav, front, C["BPS_DEN"]), C["arithmeticOverflow"]),
        (lambda: k != 0 or fro <= nav * front // C["BPS_DEN"], C["invalidParams"]),
        (lambda: c.owner(r) == ix["prog"], C["illegalOwner"]),
        (lambda: c.len(r) == C["REC_SIZE"], C["invalidAccountData"]),
        (lambda: S != 0 or C["DEAD_INS_SHARES"] < amt, C["invalidParams"]),
        (lambda: S != 0 or nav + amt < U64, C["arithmeticOverflow"]),
        (lambda: S == 0 or 0 < nav, C["poolWipedOut"]),
        (lambda: S == 0 or mint_ok(), C["arithmeticOverflow"]),
        (lambda: S == 0 or 0 < minted(), C["invalidParams"]),
        (lambda: S == 0 or S + minted() < U64, C["arithmeticOverflow"]),
        (lambda: min_sh <= minted(), C["minSharesNotMet"]),
        (lambda: not fresh or c.signer(1), C["missingRequiredSignature"]),
        (lambda: fresh or c.fld(4, r, C["R_magic"]) == C["MAGIC_INS_RECPT"], C["invalidMagic"]),
        (lambda: fresh or c.fld(32, r, C["R_pool"]) == p, C["poolMismatch"]),
        (lambda: fresh or c.fld(32, r, C["R_owner"]) == o, C["ownerMismatch"]),
        (lambda: old_sh + minted() < U64, C["arithmeticOverflow"])]

    def effects():
        new_sh = old_sh + minted()
        total = nav + amt if S == 0 else S + minted()
        head = [("zero", r), ("w", 4, r, C["R_magic"], C["MAGIC_INS_RECPT"]), ("w", 32, r, C["R_pool"], p),
                ("w", 32, r, C["R_owner"], o)] if fresh else []
        return head + [("w", 8, p, C["P_totalShares"], total), ("w", 8, r, C["R_shares"], new_sh),
                       ("w", 4, r, C["R_lastDepositBucket"], ix["slot"] // 16 % (1 << 32)),
                       ("w", 8, r, C["R_lastDepositSlot"], ix["slot"]), ("w", 8, r, C["R_startSlot"], ix["slot"]),
                       ("w", 8, r, C["R_minShares"], new_sh if old_sh == 0 else min(old_min, new_sh))]

    cix = core_ix(ix, c.key(9), [c.key(3), c.key(4), c.key(2), c.key(5), c.key(6), c.key(7), c.key(8)],
                  [c.key(3), c.key(4), c.key(5), c.key(7)], [c.key(2)],
                  C["OP_DEPOSIT_INSURANCE"] if k == 0 else C["OP_DEPOSIT_BUFFER"], amt)
    return checks, effects, cix


def lazy_step(checks, effects, db):
    for ok, code in checks:
        if not ok():
            return ("err", code)
    return ("ok", apply(effects(), db))


def oracle_deposit(core, ix, db):
    checks, effects, cix = oracle_deposit_parts(ix, db)
    out = lazy_step(checks, effects, db)
    if out[0] == "err":
        return out, None
    return invoke(core, ix["prog"], cix, out[1]), cix


def oracle_withdraw(core, ix, db):
    c = Ctx(ix, db)
    k = kind_of(c)
    p, r, m = c.key(0), c.key(1), c.key(4)
    burn = rd(8, ix["ixd"], 1)
    min_pay = rd(8, ix["ixd"], 9) if len(ix["ixd"]) == 17 else 0
    cur, S = c.fld(8, r, C["R_shares"]), c.fld(8, p, C["P_totalShares"])
    cd, delay = c.fld(8, p, C["P_cooldownSlots"]), c.fld(8, p, C["P_withdrawDelaySlots"])
    q = {"pending": c.fld(8, r, C["R_pending"]), "unlock": c.fld(8, r, C["R_unlock"]),
         "reqSlot": c.fld(8, r, C["R_requestSlot"]), "cap": c.fld(8, r, C["R_exitCap"])}
    live = (c.owner(m) == c.key(9) and C["MKT_SIZE"] <= c.len(m) and c.fld(4, m, C["M_magic"]) == C["MAGIC_MARKET"]
            and c.fld(8, m, C["M_marketId"]) == c.fld(8, p, C["P_marketId"]))
    cash = c.fld(8, m, C["M_insurance"] if k == 0 else C["M_buffer"]) if live else 0
    cap_limit = (lambda: burn * q["cap"] // q["pending"]) if 0 < delay else (lambda: U64 - 1)
    live_pay = lambda: burn * cash // S
    payout = lambda: live_pay() if live_pay() <= cap_limit() else cap_limit()
    last_dep = c.fld(8, r, C["R_lastDepositSlot"])
    mkt_loads = ([(lambda: C["M_magic"] + 4 <= c.len(m), 0x0), (lambda: C["M_marketId"] + 8 <= c.len(m), 0x0)]
                 if c.owner(m) == c.key(9) and C["MKT_SIZE"] <= c.len(m) else [])
    checks = [(lambda: 10 <= len(ix["accs"]), C["invalidInstructionData"])]
    checks += [((lambda i=i: not c.is_dup(i)), C["aliasedAccounts"]) for i in range(10)]
    checks += [(lambda: 9 <= len(ix["ixd"]), C["invalidInstructionData"]),
               (lambda: c.writable(0), C["invalidAccountData"]), (lambda: c.writable(1), C["invalidAccountData"]),
               (lambda: c.signer(2), C["missingRequiredSignature"])]
    checks += [((lambda ok=ok: ok), e) for ok, e in pool_checks(c, p)]
    checks += [(lambda: c.key(9) == c.fld(32, p, C["P_percolatorProg"]), C["progMismatch"]),
               (lambda: c.key(3) == c.fld(32, p, C["P_dex"]), C["dexMismatchI"]),
               (lambda: c.key(4) == c.fld(32, p, C["P_market"]), C["mktMismatch"]),
               (lambda: c.key(6) == c.fld(32, p, C["P_quoteMint"]), C["mintMismatchI"])]
    checks += [((lambda ok=ok: ok), e) for ok, e in receipt_checks(c, r, p, c.key(2))]
    checks += [(lambda: 0 < burn, C["invalidParams"]), (lambda: cur <= S, C["nonzeroState"]),
               (lambda: burn <= cur, C["insufficientFunds"]), (lambda: 0 < S, C["nonzeroState"]),
               (lambda: cd == 0 or last_dep + cd < U64, C["arithmeticOverflow"]),
               (lambda: cd == 0 or last_dep + cd <= ix["slot"], C["cooldownActive"]),
               (lambda: delay == 0 or 0 < q["pending"], C["withdrawNotRequested"]),
               (lambda: delay == 0 or burn <= q["pending"], C["withdrawExceedsRequest"]),
               (lambda: delay == 0 or q["unlock"] <= ix["slot"], C["withdrawTimerActive"]),
               (lambda: delay == 0 or muldiv_ok(burn, q["cap"], q["pending"]), C["arithmeticOverflow"])]
    checks += mkt_loads
    checks += [(lambda: muldiv_ok(burn, cash, S), C["arithmeticOverflow"]),
               (lambda: min_pay <= payout(), C["minPayoutNotMet"])]

    def effects():
        new_sh = cur - burn
        old_min = c.fld(8, r, C["R_minShares"])
        eff = [("w", 8, r, C["R_shares"], new_sh),
               ("w", 8, r, C["R_minShares"], 0 if new_sh == 0 else min(old_min, new_sh)),
               ("w", 8, p, C["P_totalShares"], S - burn)]
        if delay != 0:
            pend = max(q["pending"] - burn, 0)
            if pend == 0:
                eff += [("w", 8, r, C["R_pending"], 0), ("w", 8, r, C["R_requestSlot"], 0),
                        ("w", 8, r, C["R_unlock"], 0), ("w", 8, r, C["R_exitCap"], 0)]
            else:
                eff += [("w", 8, r, C["R_pending"], pend),
                        ("w", 8, r, C["R_exitCap"], max(q["cap"] - burn * q["cap"] // q["pending"], 0))]
        return eff

    out = lazy_step(checks, effects, db)
    if out[0] == "err":
        return out, None
    pay = payout()
    if not 0 < pay:
        return out, None
    pay_checks = [(c.writable(3), C["invalidAccountData"]), (c.writable(4), C["invalidAccountData"]),
                  (c.writable(5), C["invalidAccountData"]), (c.writable(7), C["invalidAccountData"]),
                  (tok_prog_ok(c.key(8)), C["invalidTokenProg"])]
    out2 = step(pay_checks, [], out[1])
    if out2[0] == "err":
        return out2, None
    cix = core_ix(ix, c.key(9), [c.key(3), c.key(4), c.key(0), c.key(5), c.key(6), c.key(7), c.key(8)],
                  [c.key(3), c.key(4), c.key(5), c.key(7)], [c.key(0)],
                  C["OP_WITHDRAW_INSURANCE"] if k == 0 else C["OP_WITHDRAW_BUFFER"], pay)
    return invoke(core, ix["prog"], cix, out2[1]), cix


# ---- the Crust model through the adapter -------------------------------------------

class Ids:
    """32-byte keys and owners as identifiers equal exactly when the keys are."""

    def __init__(self):
        self.ids = {}

    def __call__(self, v):
        return self.ids.setdefault(v, len(self.ids) + 1)


def first_dup(ix, n):
    accs = ix["accs"]
    return next((i for i in range(1, n) if i < len(accs) and accs[i] in accs[:i]), n)


def kept_rules(cix, me, before, after):
    """Agave's CPI account rules over the passed accounts (adapter fact, as in replay_op9_tail)."""
    for k in cix["accs"]:
        a, b = get(before, k), get(after, k)
        if a == b:
            continue
        if k not in cix["writable"]:
            return False
        if a["owner"] == me and cix["prog"] != me:
            if not (a["owner"] == b["owner"] and a["data"] == b["data"] and a["lamports"] <= b["lamports"]):
                return False
    return True


def model_cpi(f, core, ix, db1, account_fn, signer_slot, op, amt):
    """Build the Core instruction from the model's roles, run the callee, let the model end it."""
    slots = range(7)
    accs = [ix["accs"][f(account_fn, s)] for s in slots]
    cix = {"prog": ix["accs"][f("cpi_callee")], "accs": accs,
           "signers": [accs[signer_slot]], "writable": [accs[s] for s in slots if f("cpi_slot_writable", s)],
           "ixd": [op] + list(amt.to_bytes(8, "little")), "slot": ix["slot"]}
    res = core(copy.deepcopy(cix), copy.deepcopy(db1))
    failed, code, kept, post = res[0] == "err", res[1] if res[0] == "err" else 0, True, None
    if not failed:
        kept = kept_rules(cix, ix["prog"], db1, res[1])
        post = copy.deepcopy(db1)
        for k in accs:
            if k in res[1]:
                post[k] = res[1][k]
    e = f("cpi_outcome", failed, code, kept)
    return (("err", e) if e else ("ok", post)), cix


def writes(db, effects):
    return apply(effects, db)


def model_deposit(f, core, ix, db):
    ident = Ids()
    key = lambda i: ix["accs"][i] if i < len(ix["accs"]) else 0
    acc = lambda i: get(db, key(i))
    fld = lambda i, w, o: rd(w, acc(i)["data"], o)
    n, ln = len(ix["accs"]), len(ix["ixd"])
    kind = f("pool_kind", n, len(acc(0)["data"]), fld(0, 1, C["P_poolKind"]))
    w = lambda i: key(i) in ix["writable"]
    s = lambda i: key(i) in ix["signers"]
    guard = f("deposit_shape", n, ln, first_dup(ix, 10), w(0), w(1), s(2), w(3), w(4), w(5), w(7))
    amt = rd(8, ix["ixd"], 1)
    if not guard:
        guard = f("deposit_bind", ident(acc(0)["owner"]), ident(ix["prog"]), len(acc(0)["data"]),
                  fld(0, 4, C["P_magic"]), tok_prog_ok(key(8)), amt,
                  ident(key(9)), ident(fld(0, 32, C["P_percolatorProg"])), ident(key(3)), ident(fld(0, 32, C["P_dex"])),
                  ident(key(4)), ident(fld(0, 32, C["P_market"])), ident(key(6)), ident(fld(0, 32, C["P_quoteMint"])),
                  ident(acc(4)["owner"]), len(acc(4)["data"]), fld(4, 4, C["M_magic"]),
                  fld(0, 8, C["P_marketId"]), fld(4, 8, C["M_marketId"]), fld(4, 1, C["M_status"]))
    ins, fro, buf = fld(4, 8, C["M_insurance"]), fld(4, 8, C["M_insFronted"]), fld(4, 8, C["M_buffer"])
    total = fld(0, 8, C["P_totalShares"])
    fresh = fld(1, 4, C["R_magic"]) == 0
    old_sh = f("dep_old", fresh, fld(1, 8, C["R_shares"]))
    min_sh = f("deposit_min_shares", ln, rd(8, ix["ixd"], 9))
    if not guard:
        guard = f("deposit_math", kind, ins, fro, buf, fld(4, 2, C["M_maxFrontBps"]), ident(acc(1)["owner"]),
                  ident(ix["prog"]), len(acc(1)["data"]), total, amt, min_sh, fresh, s(1), fld(1, 4, C["R_magic"]),
                  ident(fld(1, 32, C["R_pool"])), ident(key(0)), ident(fld(1, 32, C["R_owner"])), ident(key(2)), old_sh)
    if guard:
        return ("err", f("deposit_error", guard)), None
    nav = f("dep_nav", kind, ins, fro, buf)
    minted = f("minted", total, kind, ins, fro, buf, amt)
    new_sh = f("dep_new_shares", old_sh, minted)
    head = [("zero", key(1)), ("w", 4, key(1), C["R_magic"], f("dep_magic")), ("w", 32, key(1), C["R_pool"], key(0)),
            ("w", 32, key(1), C["R_owner"], key(2))] if fresh else []
    db1 = writes(db, head + [
        ("w", 8, key(0), C["P_totalShares"], f("dep_new_total", total, nav, minted, amt)),
        ("w", 8, key(1), C["R_shares"], new_sh),
        ("w", 4, key(1), C["R_lastDepositBucket"], f("dep_bucket", ix["slot"])),
        ("w", 8, key(1), C["R_lastDepositSlot"], ix["slot"]), ("w", 8, key(1), C["R_startSlot"], ix["slot"]),
        ("w", 8, key(1), C["R_minShares"], f("dep_new_min", old_sh, f("dep_old", fresh, fld(1, 8, C["R_minShares"])), new_sh))])
    return model_cpi(f, core, ix, db1, "deposit_cpi_account", 2, f("deposit_core_op", kind), amt)


def model_withdraw(f, core, ix, db):
    ident = Ids()
    key = lambda i: ix["accs"][i] if i < len(ix["accs"]) else 0
    acc = lambda i: get(db, key(i))
    fld = lambda i, w, o: rd(w, acc(i)["data"], o)
    n, ln = len(ix["accs"]), len(ix["ixd"])
    kind = f("pool_kind", n, len(acc(0)["data"]), fld(0, 1, C["P_poolKind"]))
    w = lambda i: key(i) in ix["writable"]
    guard = f("withdraw_shape", n, first_dup(ix, 10), ln, w(0), w(1), key(2) in ix["signers"])
    if not guard:
        guard = f("withdraw_bind", ident(acc(0)["owner"]), ident(ix["prog"]), len(acc(0)["data"]), fld(0, 4, C["P_magic"]),
                  ident(key(9)), ident(fld(0, 32, C["P_percolatorProg"])), ident(key(3)), ident(fld(0, 32, C["P_dex"])),
                  ident(key(4)), ident(fld(0, 32, C["P_market"])), ident(key(6)), ident(fld(0, 32, C["P_quoteMint"])),
                  ident(acc(1)["owner"]), len(acc(1)["data"]), fld(1, 4, C["R_magic"]),
                  ident(fld(1, 32, C["R_pool"])), ident(key(0)), ident(fld(1, 32, C["R_owner"])), ident(key(2)))
    burn = rd(8, ix["ixd"], 1)
    total, delay = fld(0, 8, C["P_totalShares"]), fld(0, 8, C["P_withdrawDelaySlots"])
    cur, pending, cap = fld(1, 8, C["R_shares"]), fld(1, 8, C["R_pending"]), fld(1, 8, C["R_exitCap"])
    live = f("withdraw_live", ident(acc(4)["owner"]), ident(key(9)), len(acc(4)["data"]), fld(4, 4, C["M_magic"]),
             fld(4, 8, C["M_marketId"]), fld(0, 8, C["P_marketId"]))
    cash = f("withdraw_cash", live, kind, fld(4, 8, C["M_insurance"]), fld(4, 8, C["M_buffer"]))
    if not guard:
        guard = f("withdraw_math", burn, cur, total, fld(0, 8, C["P_cooldownSlots"]), fld(1, 8, C["R_lastDepositSlot"]),
                  ix["slot"], delay, pending, fld(1, 8, C["R_unlock"]), cap, cash,
                  f("withdraw_min_payout", ln, rd(8, ix["ixd"], 9)))
    if guard:
        return ("err", f("withdraw_error", guard)), None
    new_sh = f("wd_new_shares", cur, burn)
    eff = [("w", 8, key(1), C["R_shares"], new_sh),
           ("w", 8, key(1), C["R_minShares"], f("wd_new_min", fld(1, 8, C["R_minShares"]), new_sh)),
           ("w", 8, key(0), C["P_totalShares"], f("wd_new_total", total, burn))]
    if delay:
        left = f("wd_queue_pending", pending, burn)
        eff += ([("w", 8, key(1), C[x], 0) for x in ("R_pending", "R_requestSlot", "R_unlock", "R_exitCap")] if left == 0
                else [("w", 8, key(1), C["R_pending"], left), ("w", 8, key(1), C["R_exitCap"], f("wd_queue_cap", pending, cap, burn))])
    db1 = writes(db, eff)
    pay = f("withdraw_payout", burn, cash, total, delay, pending, cap)
    if pay == 0:
        return ("ok", db1), None
    g = f("pay_check", w(3), w(4), w(5), w(7), tok_prog_ok(key(8)))
    if g:
        return ("err", f("pay_error", g)), None
    return model_cpi(f, core, ix, db1, "withdraw_cpi_account", 2, f("withdraw_core_op", kind), pay)


# ---- Core programs -------------------------------------------------------------------

def core_nop(cix, db):
    return ("ok", db)


def core_fail(cix, db):
    return ("err", 1)


def core_ref(cix, db):
    """coreRef (src/Ins/Promises.antt): credits the destination token amount at offset 64."""
    dst = cix["accs"][3] if len(cix["accs"]) > 3 else 0
    v = rd(8, get(db, dst)["data"], 64) + rd(8, cix["ixd"], 1)
    if 72 <= len(get(db, dst)["data"]) and v < U64:
        return ("ok", apply([("w", 8, dst, 64, v)], db))
    return ("err", 1)


def core_then(change_key, change):
    """coreRef, then a change to one account: exercises the CPI account rules."""
    def go(cix, db):
        out = core_ref(cix, db)
        if out[0] == "err":
            return out
        db = out[1]
        db[change_key] = change(dict(get(db, change_key)))
        return ("ok", db)
    return go


# ---- checks ---------------------------------------------------------------------------

def same(a, b):
    if a[0] != b[0]:
        return False
    if a[0] == "err":
        return a[1] == b[1]
    keys = set(a[1]) | set(b[1])
    return all(get(a[1], k) == get(b[1], k) for k in keys)


def both(f, op, core, ix, db):
    o, ocix = (oracle_deposit if op == 1 else oracle_withdraw)(core, ix, db)
    m, mcix = (model_deposit if op == 1 else model_withdraw)(f, core, ix, db)
    check(same(m, o), f"op {op}: model {m[0]} {m[1] if m[0] == 'err' else ''} oracle {o[0]} {o[1] if o[0] == 'err' else ''}")
    check(ocix == mcix, f"op {op}: Core instructions differ: {mcix} vs {ocix}")
    return m, mcix


def run_checks(f):
    text = ABI.read_text(encoding="utf-8")
    ixs = {n: abi_ix(text, n) for n in ("ixDeposit", "ixDepositFresh", "ixWithdraw", "ixWithdrawMin")}
    dbs = {n: abi_db(text, n) for n in ("dbDeposit", "dbDepositFresh", "dbWithdrawDead", "dbWithdrawLive")}
    cores = {"coreNop": core_nop, "coreFail": core_fail, "coreRef": core_ref}

    def call(expr):
        m = re.fullmatch(r"(deposit|withdraw) (\w+) (\w+) (\w+)", expr)
        check(m is not None, "unexpected fixture expression: " + expr)
        return both(f, 1 if m.group(1) == "deposit" else 2, cores[m.group(2)], ixs[m.group(3)], dbs[m.group(4)])

    # 1. Recorded fixtures.
    recorded = {}
    for name in ("fx-ins-deposit-receipt", "fx-ins-deposit-pool", "fx-ins-deposit-fresh", "fx-ins-withdraw-receipt",
                 "fx-ins-withdraw-pool", "fx-ins-withdraw-paid", "fx-ins-withdraw-paid-receipt"):
        expr, k, want = abi_bytes(text, name)
        out, _ = call(expr)
        check(out[0] == "ok" and get(out[1], k)["data"] == want, name + ": bytes differ")
        recorded[name] = {"account": k if k < 1 << 64 else "pool", "bytes_sha256": digest(want), "matched": True}
    for name in ("fx-ins-deposit-fresh-unsigned", "fx-ins-withdraw-min"):
        expr, want = abi_code(text, name)
        out, _ = call(expr)
        check(out == ("err", want), name + ": code differs")
        recorded[name] = {"code": want, "matched": True}
    # The CPI shape fixtures: depositCpi 0 ixDeposit, withdrawCpi 0/1 ixWithdraw 658.
    want_dep = nums(re.search(r"^fx-cpi-deposit : \(depositCpi 0 ixDeposit\)\.accs ≡ \[([^\]]*)\]", text, re.M).group(1))
    want_wd = nums(re.search(r"^fx-cpi-withdraw : \(withdrawCpi 0 ixWithdraw 658\)\.accs ≡ \[([^\]]*)\]", text, re.M).group(1))
    meta_d = re.search(r"^fx-cpi-deposit-meta : .*", text, re.M).group(0)
    meta_w = re.search(r"^fx-cpi-withdraw-meta : .*", text, re.M).group(0)
    lists = lambda s: [nums(x) for x in re.findall(r"≡ \[([^\]]*)\]", s)]
    prog_d = int(re.search(r"\.prog ≡ (\d+)\)", meta_d).group(1))
    wd_, sd_, xd_ = lists(meta_d)
    ww_, sw_, xw0, xw1 = lists(meta_w)
    _, cix_d = both(f, 1, core_nop, ixs["ixDeposit"], dbs["dbDeposit"])
    check(cix_d["accs"] == want_dep and cix_d["prog"] == prog_d and cix_d["writable"] == wd_
          and cix_d["signers"] == sd_ and cix_d["ixd"] == xd_, "fx-cpi-deposit(-meta): Core instruction differs")
    ix_w = ixs["ixWithdraw"]
    for kind, want_x in ((0, xw0), (1, xw1)):
        accs = [ix_w["accs"][f("withdraw_cpi_account", s)] for s in range(7)]
        x = [f("withdraw_core_op", kind)] + list((658).to_bytes(8, "little"))
        check(accs == want_wd and [a for s, a in enumerate(accs) if f("cpi_slot_writable", s)] == ww_
              and [accs[2]] == sw_ and x == want_x, "fx-cpi-withdraw(-meta): Core instruction differs")
    recorded["fx-cpi-deposit"] = recorded["fx-cpi-deposit-meta"] = {"matched": True}
    recorded["fx-cpi-withdraw"] = recorded["fx-cpi-withdraw-meta"] = {"matched": True}

    P, R, O, D, M, T, MINT, V, TOK, CORE = ixs["ixDeposit"]["accs"]

    # 2. Ordered failures: every single mutation and every ordered pair of them.
    def mut(k, o, w, v):
        def go(ix, db):
            if k in db:
                d = bytearray(db[k]["data"])
                d[o:o + w] = v.to_bytes(w, "little")
                db[k] = dict(db[k], data=bytes(d[:len(db[k]["data"])]))
        return go

    def resize(k, n):
        return lambda ix, db: db.__setitem__(k, dict(db[k], data=(db[k]["data"] + bytes(n))[:n])) if k in db else None

    def owner(k, v):
        return lambda ix, db: db.__setitem__(k, dict(db[k], owner=v)) if k in db else None

    def ixm(field, fn):
        return lambda ix, db: ix.__setitem__(field, fn(ix[field]))

    def setkey(i, v):
        return lambda ix, db: ix["accs"].__setitem__(i, v) if i < len(ix["accs"]) else None

    def data(op, *parts):
        return lambda ix, db: ix.__setitem__("ixd", [op] + [b for p in parts for b in p.to_bytes(8, "little")])

    ro = lambda k: ixm("writable", lambda w: [x for x in w if x != k])
    shared = [("nine accounts", ixm("accs", lambda a: a[:9])), ("duplicate 1", setkey(1, P)),
              ("duplicate 9", setkey(9, O)), ("pool read-only", ro(P)), ("receipt read-only", ro(R)),
              ("owner unsigned", ixm("signers", lambda s: [x for x in s if x != O])),
              ("pool owner", owner(P, 999)), ("pool short", resize(P, 167)), ("pool magic", mut(P, 0, 4, 0)),
              ("other core", setkey(9, 555)), ("other dex", setkey(3, 556)), ("other market", setkey(4, 557)),
              ("other mint", setkey(6, 558)), ("receipt owner", owner(R, 999)), ("receipt short", resize(R, 135)),
              ("receipt pool", mut(R, C["R_pool"], 32, 77)), ("receipt owner key", mut(R, C["R_owner"], 32, 78)),
              ("buffer pool", mut(P, C["P_poolKind"], 1, 1)), ("pool kind gone", resize(P, 5)),
              ("market dead", mut(M, C["M_marketId"], 8, 78)), ("market short", resize(M, 463)),
              ("market other owner", owner(M, 999)), ("token-2022", setkey(8, TOKEN_2022_PROGRAM)),
              ("bad token program", setkey(8, 12345)), ("dex read-only", ro(D)), ("vault read-only", ro(V)),
              ("token read-only", ro(T)), ("market read-only", ro(M))]
    dep_rows = shared + [
        ("pool dex", mut(P, C["P_dex"], 32, 556)), ("pool market", mut(P, C["P_market"], 32, 557)),
        ("ten bytes", ixm("ixd", lambda d: d[:10])), ("sixteen bytes", ixm("ixd", lambda d: d[:16])),
        ("nine bytes", ixm("ixd", lambda d: d[:9])), ("long data", ixm("ixd", lambda d: d + [1, 2])),
        ("zero amount", data(1, 0, 0)), ("min shares high", data(1, 5000000, 1250001)),
        ("min shares exact", data(1, 5000000, 1250000)), ("market inactive", mut(M, C["M_status"], 1, 1)),
        ("front bps", mut(M, C["M_maxFrontBps"], 2, 100)), ("fronted over", mut(M, C["M_insFronted"], 8, 30000)),
        ("fronted saturates", mut(M, C["M_insurance"], 8, MAX)), ("nav huge", mut(M, C["M_insFronted"], 8, MAX)),
        ("pool empty", mut(P, C["P_totalShares"], 8, 0)), ("wiped out", mut(M, C["M_insurance"], 8, 0)),
        ("tiny amount", data(1, 1, 0)), ("dust first", lambda ix, db: (mut(P, C["P_totalShares"], 8, 0)(ix, db), data(1, 1000, 0)(ix, db))),
        ("supply huge", mut(P, C["P_totalShares"], 8, MAX - 5)), ("shares huge", mut(R, C["R_shares"], 8, MAX - 5)),
        ("fresh receipt", resize(R, 0)), ("fresh zeroed", mut(R, 0, 4, 0)), ("receipt signs", ixm("signers", lambda s: s + [R])),
        ("receipt magic", mut(R, 0, 4, 7)), ("buffer cash", mut(M, C["M_buffer"], 8, 99999)),
        ("cpi touches pool", None), ("cpi credits owner", None), ("core fails", None)]
    wd_rows = shared + [
        ("short data", ixm("ixd", lambda d: d[:8])), ("min payout", data(2, 1234, 7)),
        ("min payout long", lambda ix, db: ix.__setitem__("ixd", [2] + list((1234).to_bytes(8, "little")) + [255] * 9)),
        ("zero burn", data(2, 0)), ("burn all", data(2, 3000)), ("burn over", data(2, 3001)),
        ("shares over supply", mut(P, C["P_totalShares"], 8, 2999)), ("pool empty", mut(P, C["P_totalShares"], 8, 0)),
        ("cooldown", mut(P, C["P_cooldownSlots"], 8, 100)), ("cooldown huge", mut(P, C["P_cooldownSlots"], 8, MAX)),
        ("no delay", mut(P, C["P_withdrawDelaySlots"], 8, 0)), ("not requested", mut(R, C["R_pending"], 8, 0)),
        ("request small", mut(R, C["R_pending"], 8, 1000)), ("timer", mut(R, C["R_unlock"], 8, 124)),
        ("cap huge", mut(R, C["R_exitCap"], 8, MAX)), ("cash huge", mut(M, C["M_insurance"], 8, MAX)),
        ("cash zero", mut(M, C["M_insurance"], 8, 0)), ("full request", data(2, 1500)),
        ("cpi touches pool", None), ("cpi touches unpassed", None), ("core fails", None), ("dest too short", resize(T, 71))]
    hostile = {
        "cpi touches pool": core_then(P, lambda a: dict(a, lamports=a["lamports"] - 1)),
        "cpi credits owner": core_then(O, lambda a: dict(a, lamports=a["lamports"] + 5)),
        "cpi touches unpassed": core_then(R, lambda a: dict(a, data=bytes(len(a["data"])))),
        "core fails": core_fail}
    base = {1: (ixs["ixDeposit"], dbs["dbDeposit"]), 2: (ix_w, dbs["dbWithdrawLive"])}
    # the deposit fixture has no token or vault accounts; give the live variant a token account
    dep_db = copy.deepcopy(base[1][1])
    dep_db[T] = copy.deepcopy(dbs["dbWithdrawLive"][T])
    base[1] = (base[1][0], dep_db)
    counts, outcomes = {}, {}
    for op, rows in ((1, dep_rows), (2, wd_rows)):
        n = 0
        for name1, f1 in rows:
            for name2, f2 in [("", None)] + rows:
                ix, db = copy.deepcopy(base[op][0]), copy.deepcopy(base[op][1])
                core = core_ref
                for name, fn in ((name1, f1), (name2, f2)):
                    if fn is not None:
                        fn(ix, db)
                    elif name in hostile:
                        core = hostile[name]
                out, _ = both(f, op, core, ix, db)
                label = ("deposit" if op == 1 else "withdraw") + ":" + ("ok" if out[0] == "ok" else str(out[1]))
                outcomes[label] = outcomes.get(label, 0) + 1
                n += 1
        counts["deposit" if op == 1 else "withdraw"] = n

    # 3. Random sequences: deposits and withdrawals against one pool, the outputs chained.
    rng = random.Random(0x1D2)
    steps, lives = 0, {}
    for _ in range(300):
        db, slot = copy.deepcopy(dbs["dbWithdrawLive"]), 123
        if rng.random() < 0.3:
            mut(P, C["P_withdrawDelaySlots"], 8, 0)(None, db)
        if rng.random() < 0.3:
            mut(P, C["P_cooldownSlots"], 8, rng.choice((1, 10, 50)))(None, db)
        for _ in range(rng.randrange(2, 8)):
            slot = min(slot + rng.choice((0, 1, 9, 50, 500)), MAX)
            if rng.random() < 0.5:
                amt = rng.choice((1, 1001, 5000, 5000000, rng.randrange(1, 1 << 40), MAX))
                ix = dict(copy.deepcopy(ixs["ixDeposit"]), slot=slot,
                          ixd=[1] + list(amt.to_bytes(8, "little")) + ([] if rng.random() < 0.5 else list(rng.choice((0, 1, 10 ** 6)).to_bytes(8, "little"))))
                op = 1
            else:
                burn = rng.choice((1, 100, 1500, 3000, rng.randrange(1, 1 << 20)))
                ix = dict(copy.deepcopy(ix_w), slot=slot, ixd=[2] + list(burn.to_bytes(8, "little")))
                op = 2
            if rng.random() < 0.2:
                mut(M, C["M_insurance"], 8, rng.choice((0, 1, MAX, 40000, 1 << 40)))(None, db)
            if rng.random() < 0.15:
                mut(M, C["M_insFronted"], 8, rng.choice((0, 5, MAX)))(None, db)
            core = rng.choice((core_ref, core_ref, core_nop, core_fail))
            out, _ = both(f, op, core, ix, db)
            label = ("deposit" if op == 1 else "withdraw") + ":" + ("ok" if out[0] == "ok" else str(out[1]))
            lives[label] = lives.get(label, 0) + 1
            steps += 1
            if out[0] == "ok":
                db = out[1]

    # 4. Pricing above 2^64 and the mulDiv fit boundary against exact arithmetic.
    edges = 0
    for ins, fro in [(MAX, 1), (MAX, MAX), (1 << 63, 1 << 63), (MAX - 1, 1), (3, MAX), (0, 0), (5, 7)]:
        check(f("tnav_big", 0, ins, fro) == (ins + fro >= U64), "tnav_big")
        if ins + fro >= U64:
            check(f("tnav_half_up", ins, fro) == (ins + fro + 1) // 2, "tnav_half_up")
        edges += 1
    for a, b, d in [(MAX, MAX, MAX), (MAX, 2, 1), (1 << 63, 2, 1), ((1 << 63) - 1, 2, 1), (3, MAX, 3), (4, MAX, 3)] + [
            (rng.randrange(MAX + 1), rng.randrange(MAX + 1), rng.randrange(1, MAX + 1)) for _ in range(2000)]:
        check(f("muldiv_fits", a, b, d) == (a * b // d <= MAX), f"muldiv_fits({a}, {b}, {d})")
        edges += 1
    return {"recorded_fixtures": recorded, "ordered_failure_cases": counts,
            "ordered_outcomes": dict(sorted(outcomes.items())), "random_sequences": 300,
            "random_steps": steps, "random_outcomes": dict(sorted(lives.items())), "arithmetic_edge_cases": edges}


MUTANTS = [
    ("deposit fresh-signer check dropped", "else if fresh && !rec_signs { 44 }", "else if fresh && rec_signs { 44 }"),
    ("deposit min-shares before mint check", "else if total != 0 && minted(total, kind, insurance, fronted, buffer, amt) == 0 { 41 }",
     "else if min_sh > minted(total, kind, insurance, fronted, buffer, amt) { 41 }"),
    ("deposit dead shares off by one", "if total == 0 && amt <= 1000 { 37 }", "if total == 0 && amt < 1000 { 37 }"),
    ("deposit status code", "else if guard == 32 { 101 }", "else if guard == 32 { 103 }"),
    ("deposit NAV unsaturated", "if kind == 0 { sat_add(insurance, fronted) } else { buffer }",
     "if kind == 0 { insurance + fronted } else { buffer }"),
    ("deposit large NAV priced in full", "else { muldiv(amt / 2, total, tnav_half_up(insurance, fronted)) }",
     "else { muldiv(amt, total, tnav_half_up(insurance, fronted)) }"),
    ("deposit min ignores old min", "if old_sh == 0 { new_sh } else { min_u64(old_min, new_sh) }", "new_sh"),
    ("deposit min shares from 18 bytes", "if ix_len >= 17 { raw } else { 0 }", "if ix_len >= 18 { raw } else { 0 }"),
    ("withdraw min payout from longer data", "if ix_len == 17 { raw } else { 0 }", "if ix_len >= 17 { raw } else { 0 }"),
    ("withdraw cooldown inclusive", "else if cooldown != 0 && last_dep + cooldown > slot { 33 }",
     "else if cooldown != 0 && last_dep + cooldown >= slot { 33 }"),
    ("withdraw payout ignores queue cap", "else { min_u64(live, muldiv(burn, cap, pending)) }", "else { live }"),
    ("withdraw cash ignores market id", "&& mkt_id == pool_mkt_id", "&& mkt_id == mkt_id"),
    ("withdraw queue cap not consumed", "fn wd_queue_cap(pending: u64, cap: u64, burn: u64) -> u64 { cap - muldiv(burn, cap, pending) }",
     "fn wd_queue_cap(pending: u64, cap: u64, burn: u64) -> u64 { cap }"),
    ("withdraw token-program check dropped", "else if !tok_ok { 5 }", "else if tok_ok && !tok_ok { 5 }"),
    ("withdraw signs as owner", "if slot == 0 { 3 } else if slot == 1 { 4 } else if slot == 2 { 0 }",
     "if slot == 0 { 3 } else if slot == 1 { 4 } else if slot == 2 { 2 }"),
    ("deposit buffer op", "fn deposit_core_op(kind: u64) -> u64 { if kind == 0 { 8 } else { 24 } }",
     "fn deposit_core_op(kind: u64) -> u64 { 8 }"),
    ("CPI vault read-only", "slot == 0 || slot == 1 || slot == 3 || slot == 5", "slot == 0 || slot == 1 || slot == 3"),
    ("CPI violation ignored", "else if !kept_rules { 133143986176 }", "else if !kept_rules { 0 }"),
    ("muldiv fit off by one", "else { whole * b <= U64_MAX - part }", "else { whole * b < U64_MAX - part }"),
]


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--crust-home", type=Path, required=True)
    p.add_argument("--allow-unpinned-local-tree", action="store_true",
                   help="developer-only; labels the receipt as unpinned")
    p.add_argument("--mutants", action="store_true", help="require the replay to refuse edited models")
    a = p.parse_args()
    home = a.crust_home.resolve()
    if not a.allow_unpinned_local_tree:
        rev = subprocess.check_output(["git", "-C", str(home), "rev-parse", "HEAD"], text=True).strip()
        check(rev == PIN and not subprocess.check_output(["git", "-C", str(home), "status", "--porcelain"]),
              "use the pinned, clean Crust checkout")
    if a.mutants:
        original = SOURCE.read_text(encoding="utf-8")
        results = {}
        with TemporaryDirectory(prefix="percolator-crust-depwd-mutants-") as tmp:
            path = Path(tmp) / "ins_depwd.crust"
            for name, old, new in [("unmodified", "", "")] + MUTANTS:
                check(name == "unmodified" or original.count(old) == 1, "mutation site not unique: " + name)
                path.write_text(original.replace(old, new) if old else original, encoding="utf-8")
                try:
                    f, _ = compiled(home, Path(tmp), path)
                    run_checks(f)
                    results[name] = "accepted"
                except Exception as e:  # a trap in the mutant also counts as refused
                    results[name] = "refused: " + str(e)[:120]
        ok = results["unmodified"] == "accepted" and all(
            v.startswith("refused") for k, v in results.items() if k != "unmodified")
        print(json.dumps({"mutants": len(MUTANTS), "all_refused_and_original_accepted": ok, "results": results}, indent=2))
        sys.exit(0 if ok else 1)
    with TemporaryDirectory(prefix="percolator-crust-depwd-") as tmp:
        f, generated = compiled(home, Path(tmp), SOURCE)
        record = {"schema": "percolator/crust-ins-depwd-model/v1",
                  "scope": "InsuranceModule Op 1 Deposit and Op 2 Withdraw, with the Core CPI under svm-antt invoke, "
                           "over recorded Abi.antt literals and mock Core programs",
                  "crust_checkout_pin_verified": not a.allow_unpinned_local_tree, "crust_pin": PIN,
                  "reference_commit": REFERENCE, "svm_antt_commit_read": SVM_ANTT_READ,
                  "reference_functions": ["depositChecks", "depositEffects", "depositCpi", "deposit", "withdrawChecks",
                                          "wLocal", "wQueue", "payChecks", "withdrawCpi", "withdraw"],
                  "svm_antt_functions": ["invoke", "okAll", "okChange", "restrict", "capLimit", "consume"],
                  "abi_sha256": digest(ABI.read_bytes()),
                  "source_sha256": {"ins_depwd.crust": digest(SOURCE.read_bytes())},
                  "generated_python_sha256": generated, "constants_traced": trace_constants(),
                  "oracle": "literal transcription of the AnTT lists and svm-antt invoke over account maps",
                  "core_programs": ["coreNop", "coreFail", "coreRef (src/Ins/Promises.antt)",
                                    "synthetic coreRef variants that break the CPI account rules"],
                  "not_covered": ["Op 0 InitPool", "fx-linked-* (coreProgram over the token program)",
                                  "executable flags", "PDA derivation and signer seeds", "the real Core program"],
                  "checks": run_checks(f),
                  "upstream_executable_replayed": False, "core_program_executed": False,
                  "sbf_executed": False, "deployed": False}
    print(json.dumps(record, indent=2))


if __name__ == "__main__":
    main()
