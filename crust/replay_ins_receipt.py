#!/usr/bin/env python3
"""Replay the InsuranceModule's CPI-free receipt lifecycle in Crust.

Covers Op 3 CloseReceipt, Op 4 RequestWithdraw, Op 5 CancelWithdraw and the
entrypoint dispatch, from src/Prog/Ins.antt (closeL, cancelL, requestL, insL).
`perc.Ins.Module` takes that Prog program as the model for Ops 4 and 5.

Inputs and expected results are the recorded literals in src/Abi.antt:
fx-ins-close, fx-ins-close-rent, fx-ins-close-nonempty, fx-ins-cancel,
fx-ins-request and fx-ins-request-busy. The Crust model is ins_receipt.crust,
run through both the interpreter and the generated Python. The oracle is a
literal Python transcription of the Prog lists over account maps. Model and
oracle must agree on every outcome, error code and account, including through
request -> cancel -> request -> close sequences.

This is model agreement. No AnTT checker, Core program or runtime is run.
Deposit, Withdraw and InitPool need CPI and are not in this slice.
"""
import argparse
import copy
import hashlib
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
SOURCE = HERE / "ins_receipt.crust"
PIN = "d435a917441abc7323a6ace64787cc5f73b56006"
REFERENCE = "1c1f9414541822e4005f729cf5f044ca0394d94e"
MAX = (1 << 64) - 1


def _load(name):
    spec = importlib.util.spec_from_file_location(name, HERE / (name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# Shared fixture parsers and helpers from the Ops 5/6 lane.
_op56 = _load("replay_op56")
check, digest, nums = _op56.check, _op56.digest, _op56.nums
abi_ix, abi_db, abi_bytes, abi_code = _op56.abi_ix, _op56.abi_db, _op56.abi_bytes, _op56.abi_code
get, rd, apply, compiled, View = _op56.get, _op56.rd, _op56.apply, _op56.compiled, _op56.View

# Layout, errors and market offsets, traced to the AnTT sources by trace_constants().
C = {"MAGIC_INS_POOL": 0x50534E49, "MAGIC_INS_RECPT": 0x52534E49, "MAGIC_CLOSED": 0x44454144,
     "MAGIC_MARKET": 0x50544B4D, "POOL_SIZE": 168, "REC_SIZE": 136, "MKT_SIZE": 464,
     "P_poolKind": 5, "P_totalShares": 16, "P_percolatorProg": 24, "P_market": 88,
     "P_withdrawDelaySlots": 152, "P_marketId": 160,
     "R_magic": 0, "R_shares": 8, "R_pool": 16, "R_owner": 48, "R_pending": 88, "R_unlock": 96,
     "R_startSlot": 104, "R_requestSlot": 112, "R_exitCap": 120,
     "M_magic": 0, "M_marketId": 8, "M_insurance": 184, "M_insFronted": 360, "M_buffer": 400,
     "E_IXDATA": 0x300000000, "E_ACCDATA": 0x400000000, "E_SIG": 0x800000000, "E_KEYS": 0xb00000000,
     "E_OWNER": 0x1200000000, "E_OVERFLOW": 0x1800000000, "E_MAGIC": 100, "E_PARAMS": 103,
     "E_FUNDS": 108, "E_ALIAS": 109, "E_OWNERMM": 111, "E_NONZERO": 119, "E_INSTR": 123,
     "E_MKTMM": 502, "E_POOLMM": 504, "E_SHARES": 509, "E_PENDING": 514}
TRACE_SOURCES = ("src/Ins/Layout.antt", "src/Core.antt", "src/Prog/Ins.antt")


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


def abi_lam(text, name):
    m = re.search(r"^" + re.escape(name) + r" : lamOf \(([^)]*)\) (\d+) ≡ (\d+)", text, re.M)
    check(m is not None, name + " not found in src/Abi.antt")
    return m.group(1), int(m.group(2)), int(m.group(3))


# ---- oracle: literal transcription of the Prog lists over account maps ------------

class Ctx:
    def __init__(self, ix, db):
        self.ix, self.db = ix, db

    def key(self, i):
        return self.ix["accs"][i] if i < len(self.ix["accs"]) else 0

    def acc(self, i):
        return get(self.db, self.key(i))

    def dat(self, i, w, o):
        return rd(w, self.acc(i)["data"], o)

    def dlen(self, i):
        return len(self.acc(i)["data"])

    def signer(self, i):
        return self.key(i) in self.ix["signers"]

    def writable(self, i):
        return self.key(i) in self.ix["writable"]


def run(checks):
    """Evaluate (thunk, code) pairs in order; the first false one is the error."""
    for ok, code in checks:
        if not ok():
            return code
    return None


def oracle_close(ix, db):
    c = Ctx(ix, db)
    err = run([
        (lambda: len(ix["accs"]) >= 2, C["E_KEYS"]),
        (lambda: c.key(1) != c.key(0), C["E_ALIAS"]),
        (lambda: c.writable(0), C["E_ACCDATA"]),
        (lambda: c.writable(1), C["E_ACCDATA"]),
        (lambda: c.signer(1), C["E_SIG"]),
        (lambda: c.acc(0)["owner"] == ix["prog"], C["E_OWNER"]),
        (lambda: c.dlen(0) == C["REC_SIZE"], C["E_ACCDATA"]),
        (lambda: c.dat(0, 4, 0) == C["MAGIC_INS_RECPT"], C["E_MAGIC"]),
        (lambda: c.dat(0, 32, C["R_owner"]) == c.key(1), C["E_OWNERMM"]),
        (lambda: c.dat(0, 8, C["R_shares"]) == 0, C["E_SHARES"]),
        (lambda: c.acc(1)["lamports"] + c.acc(0)["lamports"] <= MAX, C["E_OVERFLOW"])])
    if err is not None:
        return ("err", err)
    r, o = c.key(0), c.key(1)
    total = c.acc(1)["lamports"] + c.acc(0)["lamports"]
    return ("ok", apply([("zero", r), ("w", 4, r, 0, C["MAGIC_CLOSED"]), ("lam", o, total), ("lam", r, 0)], db))


def oracle_cancel(ix, db):
    c = Ctx(ix, db)
    err = run([
        (lambda: len(ix["accs"]) >= 2, C["E_KEYS"]),
        (lambda: c.key(1) != c.key(0), C["E_ALIAS"]),
        (lambda: c.writable(0), C["E_ACCDATA"]),
        (lambda: c.signer(1), C["E_SIG"]),
        (lambda: c.acc(0)["owner"] == ix["prog"], C["E_OWNER"]),
        (lambda: c.dlen(0) == C["REC_SIZE"], C["E_ACCDATA"]),
        (lambda: c.dat(0, 4, 0) == C["MAGIC_INS_RECPT"], C["E_MAGIC"]),
        (lambda: c.dat(0, 32, C["R_owner"]) == c.key(1), C["E_OWNERMM"])])
    if err is not None:
        return ("err", err)
    r = c.key(0)
    return ("ok", apply([("w", 8, r, C["R_pending"], 0), ("w", 8, r, C["R_requestSlot"], 0),
                         ("w", 8, r, C["R_unlock"], 0), ("w", 8, r, C["R_exitCap"], 0),
                         ("w", 8, r, C["R_startSlot"], ix["slot"])], db))


def oracle_nav(c):
    """navB / navIn / navK, with the kind byte peeked as the first step of requestL."""
    kind = c.dat(0, 1, C["P_poolKind"]) if len(c.ix["accs"]) >= 1 and c.dlen(0) > C["P_poolKind"] else 0
    if not (c.acc(3)["owner"] == c.dat(0, 32, C["P_percolatorProg"]) and c.dlen(3) >= C["MKT_SIZE"]):
        return 0
    if not (c.dat(3, 4, C["M_magic"]) == C["MAGIC_MARKET"] and c.dat(3, 8, C["M_marketId"]) == c.dat(0, 8, C["P_marketId"])):
        return 0
    if kind == 0:
        return min(c.dat(3, 8, C["M_insurance"]) + c.dat(3, 8, C["M_insFronted"]), MAX)
    return c.dat(3, 8, C["M_buffer"])


def oracle_request(ix, db):
    c = Ctx(ix, db)
    req = rd(8, ix["ixd"], 1)
    delay = lambda: c.dat(0, 8, C["P_withdrawDelaySlots"])
    total = lambda: c.dat(0, 8, C["P_totalShares"])
    err = run([
        (lambda: len(ix["accs"]) >= 4, C["E_KEYS"]),
        (lambda: c.key(1) != c.key(0), C["E_ALIAS"]),
        (lambda: c.key(2) not in (c.key(0), c.key(1)), C["E_ALIAS"]),
        (lambda: c.key(3) not in (c.key(0), c.key(1), c.key(2)), C["E_ALIAS"]),
        (lambda: len(ix["ixd"]) >= 9, C["E_IXDATA"]),
        (lambda: c.writable(1), C["E_ACCDATA"]),
        (lambda: c.signer(2), C["E_SIG"]),
        (lambda: c.acc(0)["owner"] == ix["prog"], C["E_OWNER"]),
        (lambda: c.dlen(0) >= C["POOL_SIZE"], C["E_ACCDATA"]),
        (lambda: c.dat(0, 4, 0) == C["MAGIC_INS_POOL"], C["E_MAGIC"]),
        (lambda: c.acc(1)["owner"] == ix["prog"], C["E_OWNER"]),
        (lambda: c.dlen(1) == C["REC_SIZE"], C["E_ACCDATA"]),
        (lambda: c.dat(1, 4, 0) == C["MAGIC_INS_RECPT"], C["E_MAGIC"]),
        (lambda: c.dat(1, 32, C["R_pool"]) == c.key(0), C["E_POOLMM"]),
        (lambda: c.dat(1, 32, C["R_owner"]) == c.key(2), C["E_OWNERMM"]),
        (lambda: req != 0, C["E_PARAMS"]),
        (lambda: delay() != 0, C["E_PARAMS"]),
        (lambda: c.key(3) == c.dat(0, 32, C["P_market"]), C["E_MKTMM"]),
        (lambda: total() != 0, C["E_NONZERO"]),
        (lambda: req <= c.dat(1, 8, C["R_shares"]), C["E_FUNDS"]),
        (lambda: c.dat(1, 8, C["R_pending"]) == 0, C["E_PENDING"]),
        (lambda: req * oracle_nav(c) // total() <= MAX, C["E_OVERFLOW"]),
        (lambda: ix["slot"] + delay() <= MAX, C["E_OVERFLOW"])])
    if err is not None:
        return ("err", err)
    r, slot = c.key(1), ix["slot"]
    return ("ok", apply([("w", 8, r, C["R_pending"], req), ("w", 8, r, C["R_requestSlot"], slot),
                         ("w", 8, r, C["R_unlock"], slot + delay()),
                         ("w", 8, r, C["R_exitCap"], req * oracle_nav(c) // total())], db))


def oracle(ix, db):
    """insL: dispatch on the first data byte."""
    if len(ix["ixd"]) < 1:
        return ("err", C["E_IXDATA"])
    handler = {3: oracle_close, 4: oracle_request, 5: oracle_cancel}.get(ix["ixd"][0])
    return handler(ix, db) if handler else ("err", C["E_INSTR"])


# ---- the Crust model: scalar facts in, guard position and field values out --------

def write(db, k, o, w, v):
    a = db[k]
    data = bytearray(a["data"])
    check(o + w <= len(data), "model write past an account")
    data[o:o + w] = v.to_bytes(w, "little")
    db[k] = dict(a, data=bytes(data))


def facts(ix, db):
    accs = ix["accs"]
    key = lambda i: accs[i] if i < len(accs) else 0
    ids = {}
    ident = lambda v: ids.setdefault(v, len(ids) + 1)  # keys and owners as equality-preserving ids
    return key, ident


def model_close(f, ix, db):
    key, ident = facts(ix, db)
    r, o = View(get(db, key(0))), View(get(db, key(1)))
    ok = len(r.data) == C["REC_SIZE"]
    guard = f("close_check", len(ix["accs"]), key(1) == key(0), key(0) in ix["writable"],
              key(1) in ix["writable"], key(1) in ix["signers"], ident(r.owner), ident(ix["prog"]),
              len(r.data), r.u(0, 4) if ok else 0, ident(r.u(C["R_owner"], 32) if ok else -1), ident(key(1)),
              r.u(C["R_shares"], 8) if ok else 0, o.lamports, r.lamports)
    if guard:
        return ("err", f("close_error", guard))
    db = copy.deepcopy(db)
    db[key(0)] = dict(db[key(0)], data=bytes(C["REC_SIZE"]), lamports=0)
    write(db, key(0), 0, 4, f("close_magic"))
    db[key(1)] = dict(get(db, key(1)), lamports=f("close_owner_lamports", o.lamports, r.lamports))
    return ("ok", db)


def model_cancel(f, ix, db):
    key, ident = facts(ix, db)
    r = View(get(db, key(0)))
    ok = len(r.data) == C["REC_SIZE"]
    guard = f("cancel_check", len(ix["accs"]), key(1) == key(0), key(0) in ix["writable"],
              key(1) in ix["signers"], ident(r.owner), ident(ix["prog"]), len(r.data),
              r.u(0, 4) if ok else 0, ident(r.u(C["R_owner"], 32) if ok else -1), ident(key(1)))
    if guard:
        return ("err", f("cancel_error", guard))
    db = copy.deepcopy(db)
    for field in ("R_pending", "R_requestSlot", "R_unlock", "R_exitCap"):
        write(db, key(0), C[field], 8, 0)
    write(db, key(0), C["R_startSlot"], 8, ix["slot"])
    return ("ok", db)


def model_request(f, ix, db):
    key, ident = facts(ix, db)
    accs = ix["accs"]
    first_dup = next((i for i in range(1, 4) if key(i) in [key(j) for j in range(i)]), 4)
    p, r, m = View(get(db, key(0))), View(get(db, key(1))), View(get(db, key(3)))
    p_ok, r_ok = len(p.data) >= C["POOL_SIZE"], len(r.data) == C["REC_SIZE"]
    kind = p.u(C["P_poolKind"], 1) if len(accs) >= 1 and len(p.data) > C["P_poolKind"] else 0
    nav = 0
    if p_ok:
        m_ok = len(m.data) >= C["MKT_SIZE"]
        live = f("request_live", ident(m.owner), ident(p.u(C["P_percolatorProg"], 32)), len(m.data),
                 m.u(C["M_magic"], 4) if m_ok else 0, m.u(C["M_marketId"], 8) if m_ok else 0,
                 p.u(C["P_marketId"], 8))
        nav = f("request_nav", live, kind, m.u(C["M_insurance"], 8) if live else 0,
                m.u(C["M_insFronted"], 8) if live else 0, m.u(C["M_buffer"], 8) if live else 0)
    req = rd(8, ix["ixd"], 1)
    delay = p.u(C["P_withdrawDelaySlots"], 8) if p_ok else 0
    total = p.u(C["P_totalShares"], 8) if p_ok else 0
    guard = f("request_check", len(accs), first_dup, len(ix["ixd"]), key(1) in ix["writable"],
              key(2) in ix["signers"], ident(p.owner), ident(ix["prog"]), len(p.data),
              p.u(0, 4) if p_ok else 0, ident(r.owner), len(r.data), r.u(0, 4) if r_ok else 0,
              ident(r.u(C["R_pool"], 32) if r_ok else -1), ident(key(0)),
              ident(r.u(C["R_owner"], 32) if r_ok else -2), ident(key(2)), req, delay,
              ident(key(3)), ident(p.u(C["P_market"], 32) if p_ok else -3), total,
              r.u(C["R_shares"], 8) if r_ok else 0, r.u(C["R_pending"], 8) if r_ok else 0, nav, ix["slot"])
    if guard:
        return ("err", f("request_error", guard))
    db = copy.deepcopy(db)
    rk = key(1)
    write(db, rk, C["R_pending"], 8, req)
    write(db, rk, C["R_requestSlot"], 8, ix["slot"])
    write(db, rk, C["R_unlock"], 8, f("request_unlock", ix["slot"], delay))
    write(db, rk, C["R_exitCap"], 8, f("request_exit_cap", req, nav, total))
    return ("ok", db)


def model(f, ix, db):
    e = f("dispatch_error", len(ix["ixd"]), ix["ixd"][0] if ix["ixd"] else 0)
    if e:
        return ("err", e)
    handlers = {3: model_close, 4: model_request, 5: model_cancel}
    check(ix["ixd"][0] in handlers, f"model routed op {ix['ixd'][0]}, which has no CPI-free handler")
    return handlers[ix["ixd"][0]](f, ix, db)


# ---- checks ---------------------------------------------------------------------------

def same(a, b):
    if a[0] != b[0]:
        return False
    if a[0] == "err":
        return a[1] == b[1]
    keys = set(a[1]) | set(b[1])
    return all(get(a[1], k) == get(b[1], k) for k in keys)


def both(f, ix, db):
    m, o = model(f, ix, db), oracle(ix, db)
    check(same(m, o), f"op {ix['ixd'][:1]}: model {m[0]} {m[1] if m[0] == 'err' else ''} "
                      f"oracle {o[0]} {o[1] if o[0] == 'err' else ''}")
    return m


def run_checks(f):
    text = ABI.read_text(encoding="utf-8")
    ixs = {n: abi_ix(text, n) for n in ("ixClose", "ixCancel", "ixRequest")}
    dbs = {n: abi_db(text, n) for n in ("dbClose", "dbCancel", "dbRequest", "dbRequestBusy")}
    handler = {"closeReceipt": "ixClose", "cancel": "ixCancel", "requestWithdraw": "ixRequest"}

    def call(expr):
        op, ixn, dbn = expr.split()
        check(handler[op] == ixn or op == "closeReceipt", "unexpected fixture expression: " + expr)
        return both(f, ixs[ixn], dbs[dbn])

    # 1. Recorded fixtures.
    recorded = {}
    for name in ("fx-ins-close", "fx-ins-cancel", "fx-ins-request"):
        expr, k, want = abi_bytes(text, name)
        out = call(expr)
        check(out[0] == "ok" and get(out[1], k)["data"] == want, name + ": bytes differ")
        recorded[name] = {"account": k, "bytes_sha256": digest(want), "matched": True}
    expr, k, want = abi_lam(text, "fx-ins-close-rent")
    out = call(expr)
    check(out[0] == "ok" and get(out[1], k)["lamports"] == want, "fx-ins-close-rent: lamports differ")
    recorded["fx-ins-close-rent"] = {"account": k, "lamports": want, "matched": True}
    for name in ("fx-ins-close-nonempty", "fx-ins-request-busy"):
        expr, want = abi_code(text, name)
        out = call(expr)
        check(out == ("err", want), name + ": code differs")
        recorded[name] = {"code": want, "matched": True}

    ix_req, ix_can, ix_clo = ixs["ixRequest"], ixs["ixCancel"], ixs["ixClose"]
    db_req = dbs["dbRequest"]
    P, R, O, M = ix_req["accs"]
    check(ix_can["accs"] == [R, O] and ix_clo["accs"] == [R, O], "fixtures disagree on receipt and owner keys")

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

    def lam(k, v):
        return lambda ix, db: db.__setitem__(k, dict(get(db, k), lamports=v))

    def ixm(field, fn):
        return lambda ix, db: ix.__setitem__(field, fn(ix[field]))

    def setkey(i, v):
        return lambda ix, db: ix["accs"].__setitem__(i, v) if i < len(ix["accs"]) else None

    receipt = [("receipt owner", owner(R, 999)), ("receipt size", resize(R, 135)),
               ("receipt grown", resize(R, 137)), ("receipt magic", mut(R, 0, 4, 0)),
               ("receipt owner key", mut(R, C["R_owner"], 32, 77)),
               ("owner not signer", ixm("signers", lambda s: [])),
               ("receipt read-only", ixm("writable", lambda w: [x for x in w if x != R])),
               ("one account", ixm("accs", lambda a: a[:1])), ("empty data", ixm("ixd", lambda d: [])),
               ("unknown op", ixm("ixd", lambda d: [6] + d[1:])), ("cpi op", ixm("ixd", lambda d: [1] + d[1:]))]
    rows = {
        "close": (ix_clo, dbs["dbClose"], receipt + [
            ("duplicate owner", setkey(1, R)), ("owner read-only", ixm("writable", lambda w: [x for x in w if x != O])),
            ("shares held", mut(R, C["R_shares"], 8, 1)), ("rent overflows", lam(O, MAX))]),
        "cancel": (ix_can, dbs["dbCancel"], receipt + [("duplicate owner", setkey(1, R))]),
        "request": (ix_req, db_req, receipt + [
            ("three accounts", ixm("accs", lambda a: a[:3])), ("short data", ixm("ixd", lambda d: d[:8])),
            ("duplicate 1", setkey(1, P)), ("duplicate 2", setkey(2, R)), ("duplicate 3", setkey(3, O)),
            ("pool owner", owner(P, 999)), ("pool short", resize(P, 167)), ("pool long", resize(P, 200)),
            ("pool magic", mut(P, 0, 4, 0)), ("receipt pool", mut(R, C["R_pool"], 32, 77)),
            ("zero request", ixm("ixd", lambda d: [4] + [0] * 8)), ("no delay", mut(P, C["P_withdrawDelaySlots"], 8, 0)),
            ("other market", setkey(3, 777)), ("no shares", mut(P, C["P_totalShares"], 8, 0)),
            ("request above shares", ixm("ixd", lambda d: [4] + list((3001).to_bytes(8, "little")))),
            ("pending", mut(R, C["R_pending"], 8, 1)), ("delay overflows", mut(P, C["P_withdrawDelaySlots"], 8, MAX)),
            ("exit cap overflows", lambda ix, db: (mut(M, C["M_insurance"], 8, MAX)(ix, db),
                                                    mut(P, C["P_totalShares"], 8, 1)(ix, db))),
            ("buffer pool", mut(P, C["P_poolKind"], 1, 1)), ("buffer nav", mut(M, C["M_buffer"], 8, 12345)),
            ("fronted saturates", lambda ix, db: (mut(M, C["M_insurance"], 8, MAX)(ix, db),
                                                  mut(M, C["M_insFronted"], 8, 5)(ix, db))),
            ("fronted counts", mut(M, C["M_insFronted"], 8, 20000)),
            ("market dead", mut(M, C["M_marketId"], 8, 78)), ("market magic", mut(M, C["M_magic"], 4, 0)),
            ("market short", resize(M, 463)), ("market other owner", owner(M, 999)),
            ("pool program key", mut(P, C["P_percolatorProg"], 32, 999))])}
    counts, outcomes = {}, {}
    for op, (ix0, db0, cases) in rows.items():
        n = 0
        for (_, f1) in cases:
            for (_, f2) in [(None, lambda ix, db: None)] + cases:
                ix, db = copy.deepcopy(ix0), copy.deepcopy(db0)
                f1(ix, db)
                f2(ix, db)
                out = both(f, ix, db)
                label = op + ":" + ("ok" if out[0] == "ok" else str(out[1]))
                outcomes[label] = outcomes.get(label, 0) + 1
                n += 1
        counts[op] = n

    # 3. Random lifecycles over the request fixture: request, cancel and close at random slots.
    rng = random.Random(0x1A5)
    steps, lives = 0, {}
    for _ in range(400):
        db, slot = copy.deepcopy(db_req), 123
        for _ in range(rng.randrange(2, 8)):
            slot = min(slot + rng.choice((0, 1, 9, 10, 11, 500)), MAX)
            op = rng.choice((4, 4, 5, 3))
            if op == 4:
                amt = rng.choice((1, 600, 2999, 3000, 3001, 0, rng.randrange(1, 4000)))
                ix = dict(copy.deepcopy(ix_req), ixd=[4] + list(amt.to_bytes(8, "little")), slot=slot)
            elif op == 5:
                ix = dict(copy.deepcopy(ix_can), slot=slot)
            else:
                ix = dict(copy.deepcopy(ix_clo), slot=slot)
                if rng.random() < 0.5:  # a burned-out receipt, as a withdraw would leave it
                    mut(R, C["R_shares"], 8, 0)(ix, db)
            if rng.random() < 0.2:
                mut(M, C["M_insurance"], 8, rng.choice((0, 1, MAX, 40000)))(ix, db)
            out = both(f, ix, db)
            label = {3: "close", 4: "request", 5: "cancel"}[op] + ":" + ("ok" if out[0] == "ok" else str(out[1]))
            lives[label] = lives.get(label, 0) + 1
            steps += 1
            if out[0] == "ok":
                db = out[1]

    # 4. mulDiv fit boundary against exact integer arithmetic.
    edges = 0
    for a, b, d in [(MAX, MAX, MAX), (MAX, 2, 1), (1 << 63, 2, 1), ((1 << 63) - 1, 2, 1), (MAX, MAX, MAX - 1),
                    (3, MAX, 3), (4, MAX, 3), (1, 0, 5)] + [(rng.randrange(MAX + 1), rng.randrange(MAX + 1),
                                                           rng.randrange(1, MAX + 1)) for _ in range(2000)]:
        check(f("muldiv_fits", a, b, d) == (a * b // d <= MAX), f"muldiv_fits({a}, {b}, {d})")
        edges += 1
    return {"recorded_fixtures": recorded, "ordered_failure_cases": counts,
            "ordered_outcomes": dict(sorted(outcomes.items())), "random_lifecycles": 400,
            "random_steps": steps, "random_outcomes": dict(sorted(lives.items())), "muldiv_fit_cases": edges}


MUTANTS = [
    ("close shares guard dropped", "else if shares != 0 { 10 }", "else if shares != shares { 10 }"),
    ("close writable after signer", "else if !w_owner { 4 }\n    else if !owner_signs { 5 }",
     "else if !owner_signs { 5 }\n    else if !w_owner { 4 }"),
    ("cancel owner-key check dropped", "else if receipt_owner_key != key_owner { 8 }",
     "else if receipt_owner_key != receipt_owner_key { 8 }"),
    ("request busy code", "else if guard == 21 { 514 }", "else if guard == 21 { 515 }"),
    ("request delay check after market", "else if delay == 0 { 17 }\n    else if key_mkt != pool_mkt { 18 }",
     "else if key_mkt != pool_mkt { 18 }\n    else if delay == 0 { 17 }"),
    ("request NAV ignores fronted", "else if kind == 0 { sat_add(insurance, fronted) }", "else if kind == 0 { insurance }"),
    ("request NAV ignores market id", "&& mkt_id == pool_mkt_id", "&& mkt_id == mkt_id"),
    ("request exit cap rounds up", "fn request_exit_cap(req: u64, nav: u64, total: u64) -> u64 { muldiv(req, nav, total) }",
     "fn request_exit_cap(req: u64, nav: u64, total: u64) -> u64 { ceildiv(req, nav, total) }"),
    ("muldiv fit off by one", "else { whole * b <= U64_MAX - part }", "else { whole * b < U64_MAX - part }"),
    ("dispatch accepts deposit", "else if op == 3 || op == 4 || op == 5 { 0 }",
     "else if op == 1 || op == 3 || op == 4 || op == 5 { 0 }"),
]


def compile_one(home, tmp, path):
    return compiled(home, Path(tmp), path)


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
        with TemporaryDirectory(prefix="percolator-crust-ins-mutants-") as tmp:
            path = Path(tmp) / "ins_receipt.crust"
            for name, old, new in [("unmodified", "", "")] + MUTANTS:
                check(name == "unmodified" or original.count(old) == 1, "mutation site not unique: " + name)
                path.write_text(original.replace(old, new) if old else original, encoding="utf-8")
                try:
                    f, _ = compile_one(home, tmp, path)
                    run_checks(f)
                    results[name] = "accepted"
                except Exception as e:  # a trap in the mutant also counts as refused
                    results[name] = "refused: " + str(e)[:120]
        ok = results["unmodified"] == "accepted" and all(
            v.startswith("refused") for k, v in results.items() if k != "unmodified")
        print(json.dumps({"mutants": len(MUTANTS), "all_refused_and_original_accepted": ok, "results": results}, indent=2))
        sys.exit(0 if ok else 1)
    with TemporaryDirectory(prefix="percolator-crust-ins-") as tmp:
        f, generated = compile_one(home, tmp, SOURCE)
        record = {"schema": "percolator/crust-ins-receipt-model/v1",
                  "scope": "InsuranceModule Ops 3, 4 and 5 and the dispatch byte over recorded Abi.antt literals",
                  "crust_checkout_pin_verified": not a.allow_unpinned_local_tree, "crust_pin": PIN,
                  "reference_commit": REFERENCE,
                  "reference_functions": ["closeL", "cancelL", "requestL", "insL"],
                  "abi_sha256": digest(ABI.read_bytes()),
                  "source_sha256": {"ins_receipt.crust": digest(SOURCE.read_bytes())},
                  "generated_python_sha256": generated, "constants_traced": trace_constants(),
                  "oracle": "literal transcription of closeL, cancelL, requestL and insL over account maps",
                  "not_covered": ["Op 0 InitPool", "Op 1 Deposit", "Op 2 Withdraw", "executable receipts",
                                  "account ownership beyond the program-owner checks", "PDA derivation"],
                  "checks": run_checks(f),
                  "upstream_executable_replayed": False, "core_program_executed": False,
                  "sbf_executed": False, "deployed": False}
    print(json.dumps(record, indent=2))


if __name__ == "__main__":
    main()
