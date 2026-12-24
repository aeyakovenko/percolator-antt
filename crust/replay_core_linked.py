#!/usr/bin/env python3
"""Replay Insurance Withdraw through Core Ops 9/25 and SPL TransferChecked, all in Crust.

Covers coreProgram, coreWithdraw, coreDebit, cwChecks, cwEffects and cwTransfer from
src/CoreOps.antt, and svm-antt (read at 0257302) tokenProgram, transferChecked, tcChecks,
tcEffects and invoke. The Insurance side is the slice-2 model (ins_depwd.crust); this lane
adds core_linked.crust for the two callees beneath it.

Inputs and expected results are the recorded literals in src/Abi.antt: fx-linked-dest,
fx-linked-vault, fx-linked-market and fx-linked-dex, which run
`withdraw (coreProgram tokenProgram) ixWithdraw dbWithdrawCore`. The oracle is a literal
Python transcription of the AnTT lists and of svm-antt invoke over account maps, nested
two CPIs deep. Model and oracle must agree on every outcome, error code, account and
instruction at each level.

This is model agreement. No AnTT checker, Core program, token program or runtime is run.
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
SOURCE = HERE / "core_linked.crust"
INS_SOURCE = HERE / "ins_depwd.crust"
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


dw = _load("replay_ins_depwd")
check, digest, nums, get, rd, apply, compiled = dw.check, dw.digest, dw.nums, dw.get, dw.rd, dw.apply, dw.compiled
abi_ix, abi_db, abi_bytes = dw.abi_ix, dw.abi_db, dw.abi_bytes

C = {"MAGIC_DEX": 0x58454450, "MAGIC_MARKET": 0x50544B4D, "DEX_SIZE": 136, "MKT_SIZE": 464,
     "M_magic": 0, "M_dex": 16, "M_insurance": 184, "M_insuranceAuth": 368, "M_buffer": 400, "M_bufferAuth": 408,
     "D_magic": 0, "D_quoteMint": 8, "D_decimals": 6, "D_vaultPda": 40, "D_vaultBalance": 88,
     "D_totalInsurance": 104, "D_totalBuffer": 128,
     "notEnoughAccountKeys": 0xb00000000, "invalidInstructionData": 0x300000000,
     "invalidAccountData": 0x400000000, "missingRequiredSignature": 0x800000000, "illegalOwner": 0x1200000000,
     "arithmeticOverflow": 0x1800000000, "invalidMagic": 100, "invalidParams": 103, "insufficientFunds": 108,
     "aliasedAccounts": 109, "mintMismatch": 112, "vaultMismatchP": 113, "invalidTokenProg": 120,
     "invalidInstruction": 123, "dexMismatch": 127}
TRACE_SOURCES = ("src/Core.antt", "src/Errors.antt")
UNAUTHORIZED = 102  # src/CoreOps.antt `unauthorized`, traced below
# svm-antt src/Spl.antt and src/Cpi.antt, not vendored here.
T = {"ACCOUNT_LEN": 165, "T_mint": 0, "T_owner": 32, "T_amount": 64, "T_state": 108, "MINT_LEN": 82,
     "M_decimals": 44, "M_isInitialized": 45, "E_insufficientFunds": 1, "E_mintMismatch": 3,
     "E_ownerMismatch": 4, "E_uninitialized": 9, "E_overflow": 14, "E_frozen": 17, "E_invalidInstruction": 12,
     "E_decimals": 18, "UNINITIALIZED_ACCOUNT": 0xA00000000, "NOT_ENOUGH_ACCOUNT_KEYS": 0xB00000000,
     "READONLY_DATA_MODIFIED": 0x4F00000000}
TOKEN_PROGRAM, TOKEN_2022_PROGRAM, CPI_VIOLATION = dw.TOKEN_PROGRAM, dw.TOKEN_2022_PROGRAM, dw.CPI_VIOLATION


def trace_constants():
    where = {}
    for rel in TRACE_SOURCES:
        for no, line in enumerate((ROOT / rel).read_text(encoding="utf-8").splitlines(), 1):
            m = re.fullmatch(r"([A-Za-z_][A-Za-z0-9_]*) = (0x[0-9a-fA-F]+|[0-9]+)", line.strip())
            if m and m.group(1) in C:
                check(int(m.group(2), 0) == C[m.group(1)], "constant differs from the AnTT source: " + m.group(1))
                where.setdefault(m.group(1), []).append(f"{rel}:{no}")
    check(set(where) == set(C), "untraced constants: " + repr(sorted(set(C) - set(where))))
    core_ops = (ROOT / "src/CoreOps.antt").read_text(encoding="utf-8")
    check(re.search(r"^unauthorized = %d$" % UNAUTHORIZED, core_ops, re.M) is not None, "unauthorized differs")
    where["unauthorized"] = ["src/CoreOps.antt"]
    return {k: ", ".join(v) for k, v in sorted(where.items())}


# ---- oracle: literal transcription ----------------------------------------------------

def oracle_token(ix, db):
    if rd(1, ix["ixd"], 0) != 12:
        return ("err", 0x300000000)
    c = dw.Ctx(ix, db)
    s, m, d, a = c.key(0), c.key(1), c.key(2), rd(8, ix["ixd"], 1)
    amount = lambda k: c.fld(8, k, T["T_amount"])
    checks = [
        (len(ix["ixd"]) >= 10, T["E_invalidInstruction"]), (len(ix["accs"]) >= 4, T["NOT_ENOUGH_ACCOUNT_KEYS"]),
        (c.owner(s) == ix["prog"] and c.owner(d) == ix["prog"] and c.owner(m) == ix["prog"], 0x700000000),
        (c.len(s) == T["ACCOUNT_LEN"] and c.fld(1, s, T["T_state"]) != 0, T["UNINITIALIZED_ACCOUNT"]),
        (c.len(d) == T["ACCOUNT_LEN"] and c.fld(1, d, T["T_state"]) != 0, T["UNINITIALIZED_ACCOUNT"]),
        (c.fld(1, s, T["T_state"]) == 1 and c.fld(1, d, T["T_state"]) == 1, T["E_frozen"]),
        (a <= amount(s), T["E_insufficientFunds"]),
        (c.fld(32, s, T["T_mint"]) == c.fld(32, d, T["T_mint"]) and m == c.fld(32, s, T["T_mint"]), T["E_mintMismatch"]),
        (c.len(m) == T["MINT_LEN"] and c.fld(1, m, T["M_isInitialized"]) == 1, T["E_uninitialized"]),
        (c.fld(1, m, T["M_decimals"]) == rd(1, ix["ixd"], 9), T["E_decimals"]),
        (c.fld(32, s, T["T_owner"]) == c.key(3), T["E_ownerMismatch"]),
        (c.signer(3), 0x800000000),
        (c.writable(0) and c.writable(2), T["READONLY_DATA_MODIFIED"]),
        (s == d or amount(d) + a < U64, T["E_overflow"])]
    effects = [] if s == d else [("w", 8, s, T["T_amount"], amount(s) - a), ("w", 8, d, T["T_amount"], amount(d) + a)]
    return dw.step(checks, effects, db)


def oracle_core(tok, ix, db):
    op = rd(1, ix["ixd"], 0)
    if op == 9:
        cO, aO, tO = C["M_insurance"], C["M_insuranceAuth"], C["D_totalInsurance"]
    elif op == 25:
        cO, aO, tO = C["M_buffer"], C["M_bufferAuth"], C["D_totalBuffer"]
    else:
        return ("err", C["invalidInstruction"])
    c = dw.Ctx(ix, db)
    dex, mkt, dst, mint, vp, tp = c.key(0), c.key(1), c.key(3), c.key(4), c.key(5), c.key(6)
    amt = rd(8, ix["ixd"], 1)
    checks = [(len(ix["accs"]) >= 7, C["notEnoughAccountKeys"])]
    checks += [(not c.is_dup(i), C["aliasedAccounts"]) for i in range(7)]
    checks += [
        (len(ix["ixd"]) >= 9, C["invalidInstructionData"]), (c.signer(2), C["missingRequiredSignature"]),
        (c.writable(0), C["invalidAccountData"]), (c.writable(1), C["invalidAccountData"]),
        (c.writable(3), C["invalidAccountData"]), (c.writable(5), C["invalidAccountData"]),
        (c.owner(dex) == ix["prog"], C["illegalOwner"]), (c.len(dex) == C["DEX_SIZE"], C["invalidAccountData"]),
        (c.fld(4, dex, C["D_magic"]) == C["MAGIC_DEX"], C["invalidMagic"]),
        (c.owner(mkt) == ix["prog"], C["illegalOwner"]), (c.len(mkt) == C["MKT_SIZE"], C["invalidAccountData"]),
        (c.fld(4, mkt, C["M_magic"]) == C["MAGIC_MARKET"], C["invalidMagic"]),
        (dex == c.fld(32, mkt, C["M_dex"]), C["dexMismatch"]),
        (c.fld(32, mkt, aO) != 0, UNAUTHORIZED), (c.key(2) == c.fld(32, mkt, aO), UNAUTHORIZED),
        (dw.tok_prog_ok(tp), C["invalidTokenProg"]),
        (mint == c.fld(32, dex, C["D_quoteMint"]), C["mintMismatch"]),
        (vp == c.fld(32, dex, C["D_vaultPda"]), C["vaultMismatchP"]),
        (c.owner(mint) == tp, C["invalidTokenProg"]), (c.owner(vp) == tp, C["invalidTokenProg"]),
        (dst != vp, C["aliasedAccounts"]), (0 < amt, C["invalidParams"]),
        (amt <= c.fld(8, mkt, cO), C["insufficientFunds"]), (amt <= c.fld(8, dex, tO), C["arithmeticOverflow"]),
        (amt <= c.fld(8, dex, C["D_vaultBalance"]), C["arithmeticOverflow"])]
    effects = [("w", 8, mkt, cO, c.fld(8, mkt, cO) - amt) if amt <= c.fld(8, mkt, cO) else None,
               ("w", 8, dex, tO, c.fld(8, dex, tO) - amt) if amt <= c.fld(8, dex, tO) else None,
               ("w", 8, dex, C["D_vaultBalance"], c.fld(8, dex, C["D_vaultBalance"]) - amt)
               if amt <= c.fld(8, dex, C["D_vaultBalance"]) else None]
    out = dw.step(checks, [e for e in effects if e], db)
    if out[0] == "err":
        return out
    tix = {"prog": tp, "accs": [vp, mint, dst, vp], "signers": [vp], "writable": [vp, dst],
           "ixd": [12] + list(amt.to_bytes(8, "little")) + [c.fld(1, dex, C["D_decimals"])], "slot": ix["slot"]}
    LOG.append(("oracle", tix))
    return dw.invoke(tok, ix["prog"], tix, out[1])


LOG = []


def oracle_linked(cix, db):
    return oracle_core(oracle_token, cix, db)


# ---- the Crust model through the adapter ------------------------------------------

def model_token(g, ix, db):
    e = g("token_route_error", rd(1, ix["ixd"], 0))
    if e:
        return ("err", e)
    key = lambda i: ix["accs"][i] if i < len(ix["accs"]) else 0
    acc = lambda i: get(db, key(i))
    fld = lambda i, w, o: rd(w, acc(i)["data"], o)
    ident = dw.Ids()
    same = key(0) == key(2)
    owners_ok = all(acc(i)["owner"] == ix["prog"] for i in (0, 2, 1))
    a = rd(8, ix["ixd"], 1)
    guard = g("tc_check", len(ix["ixd"]), len(ix["accs"]), owners_ok, len(acc(0)["data"]), fld(0, 1, T["T_state"]),
              len(acc(2)["data"]), fld(2, 1, T["T_state"]), a, fld(0, 8, T["T_amount"]),
              ident(fld(0, 32, T["T_mint"])), ident(fld(2, 32, T["T_mint"])), ident(key(1)), len(acc(1)["data"]),
              fld(1, 1, T["M_isInitialized"]), fld(1, 1, T["M_decimals"]), rd(1, ix["ixd"], 9),
              ident(fld(0, 32, T["T_owner"])), ident(key(3)), key(3) in ix["signers"],
              key(0) in ix["writable"], key(2) in ix["writable"], same, fld(2, 8, T["T_amount"]))
    if guard:
        return ("err", g("tc_error", guard))
    return ("ok", apply([("w", 8, key(0), T["T_amount"], g("tc_source", same, fld(0, 8, T["T_amount"]), a)),
                         ("w", 8, key(2), T["T_amount"], g("tc_dest", same, fld(2, 8, T["T_amount"]), a))], db))


def model_core(g, tok, ix, db):
    route = g("core_route", rd(1, ix["ixd"], 0))
    if not route:
        return ("err", g("core_route_error"))
    key = lambda i: ix["accs"][i] if i < len(ix["accs"]) else 0
    acc = lambda i: get(db, key(i))
    fld = lambda i, w, o: rd(w, acc(i)["data"], o)
    ident = dw.Ids()
    w = lambda i: key(i) in ix["writable"]
    cO, aO, tO = g("core_cash_off", route), g("core_auth_off", route), g("core_total_off", route)
    amt = rd(8, ix["ixd"], 1)
    guard = g("core_shape", len(ix["accs"]), dw.first_dup(ix, 7), len(ix["ixd"]), key(2) in ix["signers"],
              w(0), w(1), w(3), w(5))
    if not guard:
        guard = g("core_bind", ident(ix["prog"]), ident(acc(0)["owner"]), len(acc(0)["data"]), fld(0, 4, C["D_magic"]),
                  ident(acc(1)["owner"]), len(acc(1)["data"]), fld(1, 4, C["M_magic"]), ident(key(0)),
                  ident(fld(1, 32, C["M_dex"])), ident(fld(1, 32, aO)), fld(1, 32, aO) == 0, ident(key(2)),
                  dw.tok_prog_ok(key(6)), ident(key(4)), ident(fld(0, 32, C["D_quoteMint"])), ident(key(5)),
                  ident(fld(0, 32, C["D_vaultPda"])), ident(acc(4)["owner"]), ident(key(6)), ident(acc(5)["owner"]),
                  ident(key(3)))
    if not guard:
        guard = g("core_funds", amt, fld(1, 8, cO), fld(0, 8, tO), fld(0, 8, C["D_vaultBalance"]))
    if guard:
        return ("err", g("core_error", guard))
    db1 = apply([("w", 8, key(1), cO, g("core_debit", fld(1, 8, cO), amt)),
                 ("w", 8, key(0), tO, g("core_debit", fld(0, 8, tO), amt)),
                 ("w", 8, key(0), C["D_vaultBalance"], g("core_debit", fld(0, 8, C["D_vaultBalance"]), amt))], db)
    accs = [key(g("core_tx_account", s)) for s in range(4)]
    tix = {"prog": key(g("core_tx_program")), "accs": accs, "signers": [accs[g("core_tx_signer_slot")]],
           "writable": [accs[s] for s in range(4) if g("core_tx_writable", s)],
           "ixd": [g("core_tx_tag")] + list(amt.to_bytes(8, "little")) + [fld(0, 1, C["D_decimals"])], "slot": ix["slot"]}
    LOG.append(("model", tix))
    res = tok(copy.deepcopy(tix), copy.deepcopy(db1))
    failed, code, kept, post = res[0] == "err", res[1] if res[0] == "err" else 0, True, db1
    if not failed:
        kept = dw.kept_rules(tix, ix["prog"], db1, res[1])
        post = copy.deepcopy(db1)
        for k in accs:
            if k in res[1]:
                post[k] = res[1][k]
    e = g("cpi_outcome", failed, code, kept)
    return ("err", e) if e else ("ok", post)


# ---- checks ---------------------------------------------------------------------------

def agree(name, m, o):
    check(dw.same(m, o), f"{name}: model {m[0]} {m[1] if m[0] == 'err' else ''} oracle {o[0]} {o[1] if o[0] == 'err' else ''}")


def transfers_agree(name):
    om = [t for who, t in LOG if who == "oracle"]
    mm = [t for who, t in LOG if who == "model"]
    LOG.clear()
    check(om == mm, name + ": TransferChecked instructions differ")


def run_checks(f, g):
    text = ABI.read_text(encoding="utf-8")
    ix_w = abi_ix(text, "ixWithdraw")
    db_core = abi_db(text, "dbWithdrawCore")
    m_tok = lambda ix, db: model_token(g, ix, db)
    m_core = lambda ix, db: model_core(g, m_tok, ix, db)

    def end_to_end(ix, db, tok_o=oracle_token, tok_m=None):
        o, ocix = dw.oracle_withdraw(lambda c, d: oracle_core(tok_o, c, d), ix, db)
        m, mcix = dw.model_withdraw(f, lambda c, d: model_core(g, tok_m or m_tok, c, d), ix, db)
        agree("withdraw", m, o)
        check(ocix == mcix, "withdraw: Core instructions differ")
        transfers_agree("withdraw")
        return m

    # 1. Recorded fixtures: withdraw coreLinked ixWithdraw dbWithdrawCore.
    recorded = {}
    for name in ("fx-linked-dest", "fx-linked-vault", "fx-linked-market", "fx-linked-dex"):
        expr, k, want = abi_bytes(text, name)
        check(expr == "withdraw coreLinked ixWithdraw dbWithdrawCore", name + ": unexpected expression " + expr)
        out = end_to_end(ix_w, db_core)
        check(out[0] == "ok" and get(out[1], k)["data"] == want, name + ": bytes differ")
        recorded[name] = {"account": k, "bytes_sha256": digest(want), "matched": True}
    check(re.search(r"^coreLinked = coreProgram tokenProgram$", text, re.M) is not None, "coreLinked differs")

    # The Core instruction Insurance sends on that fixture, as the base for Core-level cases.
    _, cix0 = dw.oracle_withdraw(lambda c, d: ("ok", d), ix_w, db_core)
    LOG.clear()
    DEX, MKT, AUTH, DST, MINT, VP, TP = cix0["accs"]
    CORE = cix0["prog"]

    def mut(k, o, w, v):
        def go(ix, db):
            if k in db:
                d = bytearray(db[k]["data"])
                d[o:o + w] = v.to_bytes(w, "little")
                db[k] = dict(db[k], data=bytes(d[:len(db[k]["data"])]))
        return go

    resize = lambda k, n: (lambda ix, db: db.__setitem__(k, dict(db[k], data=(db[k]["data"] + bytes(n))[:n])) if k in db else None)
    owner = lambda k, v: (lambda ix, db: db.__setitem__(k, dict(db[k], owner=v)) if k in db else None)
    ixm = lambda field, fn: (lambda ix, db: ix.__setitem__(field, fn(ix[field])))
    setkey = lambda i, v: (lambda ix, db: ix["accs"].__setitem__(i, v) if i < len(ix["accs"]) else None)
    ro = lambda k: ixm("writable", lambda wl: [x for x in wl if x != k])
    amount = lambda v: ixm("ixd", lambda d: [d[0]] + list(v.to_bytes(8, "little")) + d[9:])

    def buffer(ix, db):
        ix["ixd"][0] = 25
        mut(MKT, C["M_bufferAuth"], 32, AUTH)(ix, db)
        mut(MKT, C["M_buffer"], 8, 5000)(ix, db)
        mut(DEX, C["D_totalBuffer"], 8, 5000)(ix, db)

    # 2. Core alone (Op 9 / 25 as a callee), every single mutation and ordered pair.
    core_rows = [
        ("six accounts", ixm("accs", lambda a: a[:6])), ("duplicate 1", setkey(1, DEX)), ("duplicate 6", setkey(6, DST)),
        ("short data", ixm("ixd", lambda d: d[:8])), ("unsigned", ixm("signers", lambda s: [])),
        ("dex read-only", ro(DEX)), ("market read-only", ro(MKT)), ("dest read-only", ro(DST)), ("vault read-only", ro(VP)),
        ("dex owner", owner(DEX, 999)), ("dex short", resize(DEX, 135)), ("dex magic", mut(DEX, 0, 4, 0)),
        ("market owner", owner(MKT, 999)), ("market long", resize(MKT, 465)), ("market magic", mut(MKT, 0, 4, 0)),
        ("market dex", mut(MKT, C["M_dex"], 32, 5)), ("no authority", mut(MKT, C["M_insuranceAuth"], 32, 0)),
        ("other authority", mut(MKT, C["M_insuranceAuth"], 32, 77)), ("bad token program", setkey(6, 4321)),
        ("token-2022", setkey(6, TOKEN_2022_PROGRAM)), ("dex mint", mut(DEX, C["D_quoteMint"], 32, 9)),
        ("dex vault", mut(DEX, C["D_vaultPda"], 32, 9)), ("mint owner", owner(MINT, 999)), ("vault owner", owner(VP, 999)),
        ("dest is vault", setkey(3, VP)), ("zero amount", amount(0)), ("cash short", mut(MKT, C["M_insurance"], 8, 657)),
        ("cash exact", mut(MKT, C["M_insurance"], 8, 658)), ("total short", mut(DEX, C["D_totalInsurance"], 8, 1)),
        ("vault balance short", mut(DEX, C["D_vaultBalance"], 8, 1)), ("op 7", ixm("ixd", lambda d: [7] + d[1:])),
        ("buffer route", buffer), ("buffer, no authority", lambda ix, db: (buffer(ix, db), mut(MKT, C["M_bufferAuth"], 32, 0)(ix, db))),
        ("dest frozen", mut(DST, T["T_state"], 1, 2)), ("dest uninitialized", mut(DST, T["T_state"], 1, 0)),
        ("vault tokens short", mut(VP, T["T_amount"], 8, 1)), ("vault other owner", mut(VP, T["T_owner"], 32, 3)),
        ("dest other mint", mut(DST, T["T_mint"], 32, 3)), ("mint decimals", mut(MINT, T["M_decimals"], 1, 9)),
        ("mint uninitialized", mut(MINT, T["M_isInitialized"], 1, 0)), ("mint short", resize(MINT, 81)),
        ("dest full", mut(DST, T["T_amount"], 8, MAX)), ("dest short", resize(DST, 164)),
        ("dex decimals", mut(DEX, C["D_decimals"], 1, 9)),
        ("zero authority signs", lambda ix, db: (setkey(2, 0)(ix, db), ix.__setitem__("signers", [0]),
                                                 mut(MKT, C["M_insuranceAuth"], 32, 0)(ix, db)))]
    counts, outcomes = {}, {}
    n = 0
    for _, f1 in core_rows:
        for f2 in [None] + [r[1] for r in core_rows]:
            ix, db = copy.deepcopy(cix0), copy.deepcopy(db_core)
            f1(ix, db)
            if f2:
                f2(ix, db)
            m, o = m_core(ix, db), oracle_linked(ix, db)
            agree("core", m, o)
            transfers_agree("core")
            label = "core:" + ("ok" if m[0] == "ok" else str(m[1]))
            outcomes[label] = outcomes.get(label, 0) + 1
            n += 1
    counts["core"] = n

    # 3. TransferChecked alone, against the instruction Core sends on the fixture.
    m_ok = m_core(copy.deepcopy(cix0), copy.deepcopy(db_core))
    tix0 = [t for who, t in LOG if who == "model"][0]
    LOG.clear()
    check(m_ok[0] == "ok", "core fixture refused")
    db_tok = apply([], db_core)
    tok_rows = [
        ("nine bytes", ixm("ixd", lambda d: d[:9])), ("three accounts", ixm("accs", lambda a: a[:3])),
        ("transfer tag", ixm("ixd", lambda d: [3] + d[1:])), ("other program", lambda ix, db: ix.__setitem__("prog", 55)),
        ("source short", resize(VP, 164)), ("source uninitialized", mut(VP, T["T_state"], 1, 0)),
        ("dest uninitialized", mut(DST, T["T_state"], 1, 0)), ("source frozen", mut(VP, T["T_state"], 1, 2)),
        ("amount high", amount(10 ** 7)), ("dest mint", mut(DST, T["T_mint"], 32, 3)), ("mint key", setkey(1, DST)),
        ("mint short", resize(MINT, 83)), ("mint uninitialized", mut(MINT, T["M_isInitialized"], 1, 0)),
        ("decimals", ixm("ixd", lambda d: d[:9] + [5])), ("authority", setkey(3, 7777)),
        ("unsigned", ixm("signers", lambda s: [])), ("source read-only", ro(VP)), ("dest read-only", ro(DST)),
        ("dest full", mut(DST, T["T_amount"], 8, MAX - 10)), ("dest at the limit", mut(DST, T["T_amount"], 8, MAX - 658)),
        ("self transfer", setkey(2, VP)),
        ("long data", ixm("ixd", lambda d: d + [1, 2]))]
    n = 0
    for _, f1 in tok_rows:
        for f2 in [None] + [r[1] for r in tok_rows]:
            ix, db = copy.deepcopy(tix0), copy.deepcopy(db_tok)
            f1(ix, db)
            if f2:
                f2(ix, db)
            m, o = m_tok(ix, db), oracle_token(ix, db)
            agree("token", m, o)
            label = "token:" + ("ok" if m[0] == "ok" else str(m[1]))
            outcomes[label] = outcomes.get(label, 0) + 1
            n += 1
    counts["token"] = n

    # 4. The whole chain: Core and token failures surface through Insurance; hostile tokens.
    def tok_then(change_key, change):
        def go(ix, db):
            out = oracle_token(ix, db)
            if out[0] == "err":
                return out
            db = out[1]
            db[change_key] = change(dict(get(db, change_key)))
            return ("ok", db)
        return go
    hostile = {"token drains dex": tok_then(DEX, lambda a: dict(a, lamports=a["lamports"] - 1)),
               "token edits mint": tok_then(MINT, lambda a: dict(a, data=bytes(len(a["data"])))),
               "token touches unpassed market": tok_then(MKT, lambda a: dict(a, data=bytes(len(a["data"])))),
               "token fails": lambda ix, db: ("err", 6)}
    for hname, htok in hostile.items():
        ix, db = copy.deepcopy(cix0), copy.deepcopy(db_core)
        m, o = model_core(g, htok, ix, db), oracle_core(htok, ix, db)
        agree("core with " + hname, m, o)
        transfers_agree("core with " + hname)
        label = "core-hostile:" + ("ok" if m[0] == "ok" else str(m[1]))
        outcomes[label] = outcomes.get(label, 0) + 1
    chain_rows = [r for r in core_rows if r[0] not in ("six accounts", "short data", "unsigned", "op 7", "duplicate 6")]
    n = 0
    for name, fn in chain_rows + [(h, None) for h in hostile]:
        ix, db = copy.deepcopy(ix_w), copy.deepcopy(db_core)
        if fn:
            sub_ix = copy.deepcopy(cix0)
            fn(sub_ix, db)
            if sub_ix["accs"] != cix0["accs"] or sub_ix["ixd"] != cix0["ixd"] or sub_ix["writable"] != cix0["writable"]:
                continue  # instruction-shape rows only make sense for Core called directly
        tok = hostile.get(name)
        out = end_to_end(ix, db, tok_o=tok or oracle_token, tok_m=tok)
        label = "chain:" + ("ok" if out[0] == "ok" else str(out[1]))
        outcomes[label] = outcomes.get(label, 0) + 1
        n += 1
    counts["chain"] = n

    # 5. Random withdrawals through the whole chain.
    rng = random.Random(0x1C0)
    steps, lives = 0, {}
    for _ in range(200):
        db, slot = copy.deepcopy(db_core), 123
        if rng.random() < 0.3:
            mut("pool" and list(db)[0], 152, 8, 0)(None, db)  # no withdraw delay on the pool
        for _ in range(rng.randrange(1, 5)):
            slot += rng.choice((0, 1, 10))
            burn = rng.choice((1, 100, 658, 1234, 1500, 3000, rng.randrange(1, 4000)))
            ix = dict(copy.deepcopy(ix_w), slot=slot, ixd=[2] + list(burn.to_bytes(8, "little")))
            if rng.random() < 0.3:
                mut(MKT, C["M_insurance"], 8, rng.choice((0, 1, 657, 10 ** 6, MAX)))(None, db)
            if rng.random() < 0.2:
                mut(DEX, rng.choice((C["D_totalInsurance"], C["D_vaultBalance"])), 8, rng.choice((0, 1, 10 ** 9)))(None, db)
            if rng.random() < 0.2:
                mut(VP, T["T_amount"], 8, rng.choice((0, 1, 10 ** 9)))(None, db)
            out = end_to_end(ix, db)
            label = "chain:" + ("ok" if out[0] == "ok" else str(out[1]))
            lives[label] = lives.get(label, 0) + 1
            steps += 1
            if out[0] == "ok":
                db = out[1]
    return {"recorded_fixtures": recorded, "ordered_failure_cases": counts,
            "ordered_outcomes": dict(sorted(outcomes.items())), "random_runs": 200, "random_steps": steps,
            "random_outcomes": dict(sorted(lives.items()))}


MUTANTS = [
    ("core authority-zero check dropped", "else if auth_zero { 22 }", "else if auth_zero && !auth_zero { 22 }"),
    ("core mint owner unchecked", "else if mint_owner != tp { 27 }", "else if mint_owner != mint_owner { 27 }"),
    ("core total before cash", "else if amt > cash { 31 }\n    else if amt > total { 32 }",
     "else if amt > total { 32 }\n    else if amt > cash { 31 }"),
    ("core buffer reads insurance", "fn core_cash_off(route: u64) -> u64 { if route == 1 { 184 } else { 400 } }",
     "fn core_cash_off(route: u64) -> u64 { 184 }"),
    ("core buffer authority", "fn core_auth_off(route: u64) -> u64 { if route == 1 { 368 } else { 408 } }",
     "fn core_auth_off(route: u64) -> u64 { 368 }"),
    ("core route accepts op 7", "fn core_route(op: u64) -> u64 { if op == 9 { 1 } else if op == 25 { 2 } else { 0 } }",
     "fn core_route(op: u64) -> u64 { if op == 9 || op == 7 { 1 } else if op == 25 { 2 } else { 0 } }"),
    ("core unauthorized code", "else if guard == 22 || guard == 23 { 102 }", "else if guard == 22 || guard == 23 { 111 }"),
    ("core transfer signed by authority", "fn core_tx_signer_slot() -> u64 { 3 }", "fn core_tx_signer_slot() -> u64 { 2 }"),
    ("core transfer dest read-only", "fn core_tx_writable(slot: u64) -> bool { slot == 0 || slot == 2 }",
     "fn core_tx_writable(slot: u64) -> bool { slot == 0 }"),
    ("token funds after mint", "else if amt > s_amount { 7 }\n    else if !(s_mint == d_mint && mint == s_mint) { 8 }",
     "else if !(s_mint == d_mint && mint == s_mint) { 8 }\n    else if amt > s_amount { 7 }"),
    ("token decimals ignored", "else if m_dec != want_dec { 10 }", "else if m_dec != m_dec { 10 }"),
    ("token frozen accepted", "else if !(s_state == 1 && d_state == 1) { 6 }", "else if !(s_state != 0 && d_state != 0) { 6 }"),
    ("token self-transfer moves", "fn tc_dest(same: bool, d_amount: u64, amt: u64) -> u64 { if same { d_amount } else { d_amount + amt } }",
     "fn tc_dest(same: bool, d_amount: u64, amt: u64) -> u64 { d_amount + amt }"),
    ("token overflow off by one", "else if !same && d_amount > U64_MAX - amt { 14 }", "else if !same && d_amount >= U64_MAX - amt { 14 }"),
    ("nested CPI violation ignored", "else if !kept_rules { 133143986176 }", "else if !kept_rules { 0 }"),
]


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--crust-home", type=Path, required=True)
    p.add_argument("--allow-unpinned-local-tree", action="store_true", help="developer-only; labels the receipt as unpinned")
    p.add_argument("--mutants", action="store_true", help="require the replay to refuse edited models")
    a = p.parse_args()
    home = a.crust_home.resolve()
    if not a.allow_unpinned_local_tree:
        rev = subprocess.check_output(["git", "-C", str(home), "rev-parse", "HEAD"], text=True).strip()
        check(rev == PIN and not subprocess.check_output(["git", "-C", str(home), "status", "--porcelain"]),
              "use the pinned, clean Crust checkout")
    with TemporaryDirectory(prefix="percolator-crust-linked-") as tmp:
        f, ins_generated = compiled(home, Path(tmp), INS_SOURCE)
        if a.mutants:
            original = SOURCE.read_text(encoding="utf-8")
            results = {}
            path = Path(tmp) / "core_linked.crust"
            for name, old, new in [("unmodified", "", "")] + MUTANTS:
                check(name == "unmodified" or original.count(old) == 1, "mutation site not unique: " + name)
                path.write_text(original.replace(old, new) if old else original, encoding="utf-8")
                try:
                    g, _ = compiled(home, Path(tmp), path)
                    LOG.clear()
                    run_checks(f, g)
                    results[name] = "accepted"
                except Exception as e:
                    results[name] = "refused: " + str(e)[:120]
            ok = results["unmodified"] == "accepted" and all(
                v.startswith("refused") for k, v in results.items() if k != "unmodified")
            print(json.dumps({"mutants": len(MUTANTS), "all_refused_and_original_accepted": ok, "results": results}, indent=2))
            sys.exit(0 if ok else 1)
        g, generated = compiled(home, Path(tmp), SOURCE)
        record = {"schema": "percolator/crust-core-linked-model/v1",
                  "scope": "Insurance Withdraw through Core Ops 9/25 and SPL TransferChecked, two CPIs deep, "
                           "over the recorded fx-linked-* literals",
                  "crust_checkout_pin_verified": not a.allow_unpinned_local_tree, "crust_pin": PIN,
                  "reference_commit": REFERENCE, "svm_antt_commit_read": SVM_ANTT_READ,
                  "reference_functions": ["coreProgram", "coreWithdraw", "coreDebit", "cwChecks", "cwEffects", "cwTransfer"],
                  "svm_antt_functions": ["tokenProgram", "transferChecked", "tcChecks", "tcEffects", "invoke"],
                  "abi_sha256": digest(ABI.read_bytes()),
                  "source_sha256": {"core_linked.crust": digest(SOURCE.read_bytes()),
                                    "ins_depwd.crust": digest(INS_SOURCE.read_bytes())},
                  "generated_python_sha256": {"core_linked": generated, "ins_depwd": ins_generated},
                  "constants_traced": trace_constants(),
                  "oracle": "literal transcription of the AnTT lists and svm-antt transferChecked and invoke over account maps",
                  "not_covered": ["Core ops other than 9 and 25 as callees", "SPL instructions other than TransferChecked",
                                  "Token-2022 extensions", "PDA signer seeds", "executable flags", "the deployed programs"],
                  "checks": run_checks(f, g),
                  "upstream_executable_replayed": False, "core_program_executed": False,
                  "token_program_executed": False, "sbf_executed": False, "deployed": False}
    print(json.dumps(record, indent=2))


if __name__ == "__main__":
    main()
