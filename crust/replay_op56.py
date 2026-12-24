#!/usr/bin/env python3
"""Replay Vault Op 5 (request) and Op 6 (cancel) in Crust, and the withdrawal lifecycle.

Inputs and expected bytes are read from the recorded literals in src/Abi.antt
(ixPvRequest, ixPvCancel, ixPvSettle, dbPv, dbPvIdle and the fx-pv-request-*,
fx-pv-cancel-* and fx-pv-request-busy fixtures). The Crust model is
vault_op56.crust for Ops 5 and 6, plus the existing vault_op9_prenav.crust and
vault_op9.crust for settle. The oracle is a literal Python transcription of
requestW, cancelW and settle (with the fixture's coreNop Core) over account maps.
Model and oracle must agree on every outcome, error code and account, step by
step, through request -> mature -> settle and request -> cancel sequences.

This is model agreement. No AnTT checker, Core program or runtime is run.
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
ABI = HERE.parent / "src/Abi.antt"
MAX = (1 << 64) - 1
SOURCE = HERE / "vault_op56.crust"
PIN = "d435a917441abc7323a6ace64787cc5f73b56006"
REFERENCE = "1c1f9414541822e4005f729cf5f044ca0394d94e"

# Layout and errors, traced to the AnTT sources by trace_constants().
C = {"MAGIC_PVAULT": 0x544C5650, "MAGIC_PVREC": 0x524C5650, "DEAD_PV_SHARES": 1000,
     "VAULT_SIZE": 304, "VREC_SIZE": 152, "MAGIC_CLOSED": 0x44454144, "MAX_LEGS": 8,
     "V_magic": 0, "V_percProg": 8, "V_dex": 40, "V_lockupSlots": 136, "V_totalShares": 152,
     "V_withdrawDelaySlots": 264, "V_totalPendingShares": 296,
     "VR_magic": 0, "VR_vault": 8, "VR_owner": 40, "VR_shares": 72, "VR_lastDepositSlot": 80,
     "VR_pending": 88, "VR_unlock": 96, "VR_startSlot": 104, "VR_requestSlot": 112, "VR_exitCap": 120,
     "VR_minShares": 128, "VR_cumShareSlots": 136, "VR_lastAccrualSlot": 144,
     "F_totalLockedMm": 16, "F_capital": 88, "F_totalIm": 104, "D_quoteMint": 8,
     "invalidInstructionData": 0x300000000, "invalidAccountData": 0x400000000,
     "missingRequiredSignature": 0x800000000, "notEnoughAccountKeys": 0xb00000000,
     "illegalOwner": 0x1200000000, "arithmeticOverflow": 0x1800000000,
     "invalidMagic": 100, "invalidParams": 103, "insufficientFunds": 108, "aliasedAccounts": 109,
     "ownerMismatch": 111, "mintMismatch": 112, "invalidTokenProg": 120, "dexMismatch": 127,
     "lockupActive": 501, "progMismatchV": 503, "feeTokBad": 505, "vaultMismatch": 506,
     "imCapExceeded": 510, "withdrawNotRequestedV": 512, "withdrawExceedsRequestV": 513,
     "withdrawTimerActiveV": 514, "withdrawAlreadyPendingV": 515}
TRACE_SOURCES = ("src/Vault/Layout.antt", "src/Errors.antt", "src/Core.antt", "src/Ins/Layout.antt")
# svm-antt (not vendored): Spl.antt:15/94/21/23/31, Account.antt:127.
TOKEN = 0xa900ff7e85f58c3a91375b5fed85b41cac79ebce46e1cbd993a165d7e1f6dd06
TOKEN_2022 = 0xfc8ba1d828f9bdfe270db9834dfc1ab6dacd6ce4bc5d4218de8f75eee1f6dd06
T_MINT, T_OWNER, T_STATE, TOO_SMALL = 0, 32, 108, 0x500000000
NAV = 40000  # env0 of the vault fixtures: requestNav and settleNav both return 40000


def check(condition, message):
    if not condition:
        raise ValueError(message)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def trace_constants():
    where = {}
    for rel in TRACE_SOURCES:
        for no, line in enumerate((HERE.parent / rel).read_text(encoding="utf-8").splitlines(), 1):
            m = re.fullmatch(r"([A-Za-z_][A-Za-z0-9_]*) = (0x[0-9a-fA-F]+|[0-9]+)", line.strip())
            if m and m.group(1) in C:
                check(m.group(1) not in where, "constant defined twice: " + m.group(1))
                check(int(m.group(2), 0) == C[m.group(1)], "constant differs from the AnTT source: " + m.group(1))
                where[m.group(1)] = f"{rel}:{no}"
    check(set(where) == set(C), "untraced constants: " + repr(sorted(set(C) - set(where))))
    return dict(sorted(where.items()))


# ---- recorded literals in src/Abi.antt ----------------------------------------------

def nums(text):
    return [int(x) for x in text.replace(" ", "").split(",") if x]


def abi_ix(text, name):
    m = re.search(r"^" + name + r" = record \{ prog = (\d+); accs = \[([^\]]*)\]; signers = \[([^\]]*)\];"
                  r" writable = \[([^\]]*)\]\n\s*; ixd = \[([^\]]*)\]; slot = (\d+);", text, re.M)
    check(m is not None, name + " not found in src/Abi.antt")
    return {"prog": int(m.group(1)), "accs": nums(m.group(2)), "signers": nums(m.group(3)),
            "writable": nums(m.group(4)), "ixd": nums(m.group(5)), "slot": int(m.group(6))}


def abi_db(text, name):
    start = re.search(r"^" + name + r" k =\n", text, re.M)
    check(start is not None, name + " not found in src/Abi.antt")
    body = text[start.end():text.index("\n\n", start.end())]
    found = re.findall(r"cond \(eqb k (\d+)\) \(record \{ lamports = (\d+); owner = (\d+); executable = false;"
                       r" bytes = \[([^\]]*)\] \}\)", body)
    check(found, name + " has no accounts")
    return {int(k): {"lamports": int(lam), "owner": int(own), "data": bytes(nums(b))} for k, lam, own, b in found}


def abi_bytes(text, name):
    m = re.search(r"^" + re.escape(name) + r" : bytesOf \(([^)]*)\) (\d+) ≡ \[([^\]]*)\]", text, re.M)
    check(m is not None, name + " not found in src/Abi.antt")
    return m.group(1), int(m.group(2)), bytes(nums(m.group(3)))


def abi_code(text, name):
    m = re.search(r"^" + re.escape(name) + r" : codeOf \(([^)]*)\) ≡ (\d+)", text, re.M)
    check(m is not None, name + " not found in src/Abi.antt")
    return m.group(1), int(m.group(2))


# ---- oracle: literal transcription over account maps --------------------------------

EMPTY = {"lamports": 0, "owner": 0, "data": b""}


def get(db, k):
    return db.get(k, EMPTY)


def rd(w, data, o):
    return sum((data[o + j] if o + j < len(data) else 0) << (8 * j) for j in range(w))


class Oracle:
    def __init__(self, ix, db):
        self.ix, self.db = ix, db

    def key(self, i):
        return self.ix["accs"][i] if i < len(self.ix["accs"]) else 0

    def fld(self, w, k, o):
        return rd(w, get(self.db, k)["data"], o)

    def length(self, k):
        return len(get(self.db, k)["data"])

    def signer(self, i):
        return self.key(i) in self.ix["signers"]

    def writable(self, i):
        return self.key(i) in self.ix["writable"]

    def non_dup(self, i, n):
        return [(self.key(j) not in self.ix["accs"][:j], C["aliasedAccounts"]) for j in range(i, i + n)]

    def vault_checks(self, v):
        return [(get(self.db, v)["owner"] == self.ix["prog"], C["illegalOwner"]),
                (self.length(v) == C["VAULT_SIZE"], C["invalidAccountData"]),
                (self.fld(4, v, C["V_magic"]) == C["MAGIC_PVAULT"], C["invalidMagic"])]

    def vrec_checks(self, r, v, o):
        return [(get(self.db, r)["owner"] == self.ix["prog"], C["illegalOwner"]),
                (self.length(r) == C["VREC_SIZE"], C["invalidAccountData"]),
                (self.fld(4, r, C["VR_magic"]) == C["MAGIC_PVREC"], C["invalidMagic"]),
                (self.fld(32, r, C["VR_vault"]) == v, C["vaultMismatch"]),
                (self.fld(32, r, C["VR_owner"]) == o, C["ownerMismatch"])]

    def accrue(self, r, slot):
        sh, pend = self.fld(8, r, C["VR_shares"]), self.fld(8, r, C["VR_pending"])
        last = self.fld(8, r, C["VR_lastAccrualSlot"])
        active = sh - pend if pend <= sh else 0
        dt = slot - last if last < slot else 0
        sat = lambda x: x if x < 1 << 64 else (1 << 64) - 1  # satAdd / satMul: U64 - 1 on overflow
        return [("w", 8, r, C["VR_cumShareSlots"], sat(self.fld(8, r, C["VR_cumShareSlots"]) + sat(active * dt))),
                ("w", 8, r, C["VR_lastAccrualSlot"], slot)]


def apply(effects, db):
    db = copy.deepcopy(db)
    for e in effects:
        if e[0] == "w":
            _, w, k, o, v = e
            a = dict(get(db, k))
            data = bytearray(a["data"])
            for j in range(w):  # svm-antt `wr`/`set`: writes past the end are dropped
                if o + j < len(data):
                    data[o + j] = (v >> (8 * j)) & 0xFF
            db[k] = dict(a, data=bytes(data))
        elif e[0] == "lam":
            db[e[1]] = dict(get(db, e[1]), lamports=e[2])
        elif e[0] == "zero":
            a = get(db, e[1])
            db[e[1]] = dict(a, data=bytes(len(a["data"])))
    return db


def first_failure(checks):
    return next((e for ok, e in checks if not ok), None)


def oracle_request(ix, db, nav):
    o = Oracle(ix, db)
    v, r = o.key(0), o.key(1)
    req = rd(8, ix["ixd"], 1)
    cur, total = o.fld(8, r, C["VR_shares"]), o.fld(8, v, C["V_totalShares"])
    checks1 = [(len(ix["accs"]) >= 5 and len(ix["ixd"]) >= 9, C["invalidInstructionData"])]
    checks1 += o.non_dup(0, 5)
    checks1 += [(o.signer(2), C["missingRequiredSignature"]), (o.writable(1), C["invalidAccountData"])]
    checks1 += o.vault_checks(v)
    checks1 += [(o.key(4) == o.fld(32, v, C["V_percProg"]), C["progMismatchV"])]
    checks1 += o.vrec_checks(r, v, o.key(2))
    checks1 += [(0 < req and req <= cur and cur <= total and C["DEAD_PV_SHARES"] <= max(0, total - req), C["insufficientFunds"]),
                (o.fld(8, r, C["VR_pending"]) == 0, C["withdrawAlreadyPendingV"]),
                (ix["slot"] + o.fld(8, v, C["V_withdrawDelaySlots"]) < 1 << 64, C["arithmeticOverflow"])]
    e = first_failure(checks1)
    if e is not None:
        return ("err", e), 0
    calls = 1  # env.requestNav
    checks2 = [(nav == 0 or (total > 0 and req * nav // total < 1 << 64), C["arithmeticOverflow"]),
               (o.writable(0), C["invalidAccountData"]),
               (o.fld(8, v, C["V_totalPendingShares"]) + req < 1 << 64, C["arithmeticOverflow"])]
    e = first_failure(checks2)
    if e is not None:
        return ("err", e), calls
    effects = [("w", 8, v, C["V_totalPendingShares"], o.fld(8, v, C["V_totalPendingShares"]) + req)]
    effects += o.accrue(r, ix["slot"])
    effects += [("w", 8, r, C["VR_pending"], req), ("w", 8, r, C["VR_requestSlot"], ix["slot"]),
                ("w", 8, r, C["VR_unlock"], ix["slot"] + o.fld(8, v, C["V_withdrawDelaySlots"])),
                ("w", 8, r, C["VR_exitCap"], 0 if nav == 0 else req * nav // total)]
    return ("ok", apply(effects, db)), calls


def oracle_cancel(ix, db):
    o = Oracle(ix, db)
    v, r = o.key(0), o.key(1)
    checks = [(len(ix["accs"]) >= 3, C["notEnoughAccountKeys"])] + o.non_dup(0, 3)
    checks += [(o.writable(1), C["invalidAccountData"]), (o.signer(2), C["missingRequiredSignature"])]
    checks += o.vault_checks(v) + o.vrec_checks(r, v, o.key(2))
    checks += [(o.writable(0), C["invalidAccountData"]),
               (o.fld(8, r, C["VR_pending"]) <= o.fld(8, v, C["V_totalPendingShares"]), C["arithmeticOverflow"])]
    e = first_failure(checks)
    if e is not None:
        return ("err", e)
    effects = [("w", 8, v, C["V_totalPendingShares"],
                max(0, o.fld(8, v, C["V_totalPendingShares"]) - o.fld(8, r, C["VR_pending"])))]
    effects += o.accrue(r, ix["slot"])
    effects += [("w", 8, r, C["VR_pending"], 0), ("w", 8, r, C["VR_requestSlot"], 0),
                ("w", 8, r, C["VR_unlock"], 0), ("w", 8, r, C["VR_exitCap"], 0),
                ("w", 8, r, C["VR_startSlot"], ix["slot"])]
    return ("ok", apply(effects, db))


def oracle_settle(ix, db, nav):
    """settle env0 coreNop: settleChecks1, NAV, settleChecks2, settleEffects, then the tail with coreNop."""
    o = Oracle(ix, db)
    v, r, d = o.key(0), o.key(1), o.key(3)
    burn, last = o.fld(8, r, C["VR_pending"]), o.fld(8, r, C["VR_lastDepositSlot"])
    slot = ix["slot"]
    tok = lambda k: k in (TOKEN, TOKEN_2022)
    checks1 = [(len(ix["accs"]) >= 11 and len(ix["ixd"]) >= 1, C["invalidInstructionData"])] + o.non_dup(0, 11)
    checks1 += [(o.writable(0), C["invalidAccountData"]), (o.writable(1), C["invalidAccountData"]),
                (o.writable(2), C["invalidAccountData"]), (r != o.key(2), C["aliasedAccounts"])]
    checks1 += o.vault_checks(v)
    checks1 += [(o.key(10) == o.fld(32, v, C["V_percProg"]), C["progMismatchV"]),
                (o.key(4) == o.fld(32, v, C["V_dex"]), C["dexMismatch"]), (tok(o.key(9)), C["invalidTokenProg"])]
    checks1 += o.vrec_checks(r, v, o.key(2))
    checks1 += [(tok(get(db, d)["owner"]), C["feeTokBad"]), (165 <= o.length(d), C["feeTokBad"]),
                (o.fld(1, d, T_STATE) == 1, C["feeTokBad"]),
                (o.fld(32, d, T_OWNER) == o.fld(32, r, C["VR_owner"]), C["ownerMismatch"]),
                (C["D_quoteMint"] + 32 <= o.length(o.key(4)), TOO_SMALL),
                (o.fld(32, d, T_MINT) == o.fld(32, o.key(4), C["D_quoteMint"]), C["mintMismatch"]),
                (last + o.fld(8, v, C["V_lockupSlots"]) < 1 << 64, C["arithmeticOverflow"]),
                (last + o.fld(8, v, C["V_lockupSlots"]) <= slot, C["lockupActive"]),
                (C["F_totalIm"] + 8 <= o.length(o.key(5)), TOO_SMALL),
                (o.fld(8, o.key(5), C["F_totalIm"]) == 0 or last < slot, C["lockupActive"]),
                (0 < burn, C["withdrawNotRequestedV"]),
                (o.fld(8, r, C["VR_unlock"]) <= slot, C["withdrawTimerActiveV"]),
                (burn <= o.fld(8, v, C["V_totalPendingShares"]), C["arithmeticOverflow"])]
    e = first_failure(checks1)
    if e is not None:
        return ("err", e), 0
    cur, total = o.fld(8, r, C["VR_shares"]), o.fld(8, v, C["V_totalShares"])
    mdok = lambda a, b, dd: dd > 0 and a * b // dd < 1 << 64
    owner_lam, rec_lam = get(db, o.key(2))["lamports"], get(db, r)["lamports"]
    checks2 = [(burn <= cur and cur <= total and C["DEAD_PV_SHARES"] <= max(0, total - burn), C["insufficientFunds"]),
               (nav == 0 or mdok(burn, nav, total), C["arithmeticOverflow"]),
               (0 < burn, C["withdrawNotRequestedV"]), (burn <= burn, C["withdrawExceedsRequestV"]),
               (o.fld(8, r, C["VR_unlock"]) <= slot, C["withdrawTimerActiveV"]),
               (mdok(burn, o.fld(8, r, C["VR_exitCap"]), burn), C["arithmeticOverflow"]),
               (max(0, cur - burn) != 0 or owner_lam + rec_lam < 1 << 64, C["arithmeticOverflow"])]
    e = first_failure(checks2)
    if e is not None:
        return ("err", e), 1
    rem, old_min = cur - burn, o.fld(8, r, C["VR_minShares"])
    effects = [("w", 8, v, C["V_totalPendingShares"], o.fld(8, v, C["V_totalPendingShares"]) - burn)]
    effects += o.accrue(r, slot)
    effects += [("w", 8, v, C["V_totalShares"], total - burn)]
    if rem == 0:  # closeEffs db r o MAGIC_CLOSED
        effects += [("zero", r), ("w", 4, r, 0, C["MAGIC_CLOSED"]), ("lam", o.key(2), owner_lam + rec_lam), ("lam", r, 0)]
    else:
        effects += [("w", 8, r, C["VR_shares"], rem), ("w", 8, r, C["VR_minShares"], old_min if old_min <= rem else rem),
                    ("w", 8, r, C["VR_pending"], 0), ("w", 8, r, C["VR_requestSlot"], 0),
                    ("w", 8, r, C["VR_unlock"], 0), ("w", 8, r, C["VR_exitCap"], 0)]
    db1 = apply(effects, db)
    # tail with coreNop and env0's empty trail: the CPI changes nothing; the exit gate reads the portfolio.
    live = 0 if nav == 0 else burn * nav // total
    pay = min(live, burn * o.fld(8, r, C["VR_exitCap"]) // burn)
    o1 = Oracle(ix, db1)
    f = o1.key(5)
    gate = [(o1.fld(8, f, C["F_capital"]) + o1.fld(8, f, C["F_totalLockedMm"]) < 1 << 64, C["arithmeticOverflow"]),
            (pay == 0 or o1.fld(8, f, C["F_totalIm"]) == 0 or
             o1.fld(8, f, C["F_totalIm"]) <= (o1.fld(8, f, C["F_capital"]) + o1.fld(8, f, C["F_totalLockedMm"])) // 5,
             C["imCapExceeded"])]
    e = first_failure(gate)
    return (("err", e) if e is not None else ("ok", db1)), 1


# ---- model: Crust decisions and arithmetic, adapter does length-checked I/O ------------

def load(name):
    spec = importlib.util.spec_from_file_location(name, HERE / (name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def compiled(home, out, path):
    text = path.read_text(encoding="utf-8")
    output = out / (path.stem + "_compiled.py")
    subprocess.run([sys.executable, "-m", "compiler", "compile", str(path), "--target", "python",
                    "--out", str(output)], cwd=home, check=True, stdout=sys.stderr)
    if str(home) not in sys.path:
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


class View:
    """Length-checked read of one account; a read past the data is refused."""

    def __init__(self, account):
        self.owner, self.lamports, self.data = account["owner"], account["lamports"], bytes(account["data"])

    def u(self, o, w):
        check(o + w <= len(self.data), "model read past an account")
        return int.from_bytes(self.data[o:o + w], "little")


def write(db, k, o, w, v):
    a = db[k]
    data = bytearray(a["data"])
    check(o + w <= len(data), "model write past an account")
    data[o:o + w] = v.to_bytes(w, "little")
    db[k] = dict(a, data=bytes(data))


def shape(ix, n):
    accs = ix["accs"]
    key = lambda i: accs[i] if i < len(accs) else 0
    first_dup = next((i for i in range(n) if key(i) in accs[:i]), n)
    return key, first_dup


def record_facts(ix, db, ident):
    """Vault and receipt facts shared by Ops 5 and 6; fields only when the size guard holds."""
    key, _ = shape(ix, 0)
    v, r = View(get(db, key(0))), View(get(db, key(1)))
    v_ok, r_ok = len(v.data) == C["VAULT_SIZE"], len(r.data) == C["VREC_SIZE"]
    return v, r, v_ok, r_ok, [
        ident(v.owner), ident(ix["prog"]), len(v.data), v.u(C["V_magic"], 4) if v_ok else 0]


def model_request(f, ix, db, nav):
    ids = {}
    ident = lambda value: ids.setdefault(value, len(ids) + 1)
    key, first_dup = shape(ix, 5)
    v, r, v_ok, r_ok, vault_facts = record_facts(ix, db, ident)
    req = int.from_bytes(bytes(ix["ixd"][1:9]), "little") if len(ix["ixd"]) >= 9 else 0
    rf = lambda o, w=8: r.u(o, w) if r_ok else 0
    vf = lambda o, w=8: v.u(o, w) if v_ok else 0
    guard = f["op56"]("request_pre_nav_check", len(ix["accs"]), len(ix["ixd"]), first_dup,
                      key(2) in ix["signers"], key(1) in ix["writable"], *vault_facts,
                      ident(key(4)), ident(vf(C["V_percProg"], 32)),
                      ident(r.owner), len(r.data), rf(C["VR_magic"], 4),
                      ident(rf(C["VR_vault"], 32)), ident(key(0)), ident(rf(C["VR_owner"], 32)), ident(key(2)),
                      req, rf(C["VR_shares"]), vf(C["V_totalShares"]), rf(C["VR_pending"]),
                      ix["slot"], vf(C["V_withdrawDelaySlots"]))
    if guard:
        return ("err", f["op56"]("request_error", guard)), 0
    tp = vf(C["V_totalPendingShares"])
    guard = f["op56"]("request_post_nav_check", key(0) in ix["writable"], tp, req)
    if guard:
        return ("err", f["op56"]("request_error", guard)), 1
    out = copy.deepcopy(db)
    slot, total = ix["slot"], vf(C["V_totalShares"])
    write(out, key(0), C["V_totalPendingShares"], 8, f["op56"]("request_total_pending", tp, req))
    write(out, key(1), C["VR_cumShareSlots"], 8, f["op56"]("accrue", rf(C["VR_shares"]), rf(C["VR_pending"]),
                                                          rf(C["VR_lastAccrualSlot"]), slot, rf(C["VR_cumShareSlots"])))
    write(out, key(1), C["VR_lastAccrualSlot"], 8, slot)
    write(out, key(1), C["VR_pending"], 8, req)
    write(out, key(1), C["VR_requestSlot"], 8, slot)
    write(out, key(1), C["VR_unlock"], 8, f["op56"]("request_unlock", slot, vf(C["V_withdrawDelaySlots"])))
    write(out, key(1), C["VR_exitCap"], 8, f["op56"]("request_exit_cap", req, nav, total))
    return ("ok", out), 1


def model_cancel(f, ix, db):
    ids = {}
    ident = lambda value: ids.setdefault(value, len(ids) + 1)
    key, first_dup = shape(ix, 3)
    v, r, v_ok, r_ok, vault_facts = record_facts(ix, db, ident)
    rf = lambda o, w=8: r.u(o, w) if r_ok else 0
    vf = lambda o, w=8: v.u(o, w) if v_ok else 0
    guard = f["op56"]("cancel_check", len(ix["accs"]), first_dup,
                      key(1) in ix["writable"], key(2) in ix["signers"], *vault_facts,
                      ident(r.owner), len(r.data), rf(C["VR_magic"], 4),
                      ident(rf(C["VR_vault"], 32)), ident(key(0)), ident(rf(C["VR_owner"], 32)), ident(key(2)),
                      key(0) in ix["writable"], rf(C["VR_pending"]), vf(C["V_totalPendingShares"]))
    if guard:
        return ("err", f["op56"]("cancel_error", guard))
    out = copy.deepcopy(db)
    slot = ix["slot"]
    write(out, key(0), C["V_totalPendingShares"], 8,
          f["op56"]("cancel_total_pending", vf(C["V_totalPendingShares"]), rf(C["VR_pending"])))
    write(out, key(1), C["VR_cumShareSlots"], 8, f["op56"]("accrue", rf(C["VR_shares"]), rf(C["VR_pending"]),
                                                          rf(C["VR_lastAccrualSlot"]), slot, rf(C["VR_cumShareSlots"])))
    write(out, key(1), C["VR_lastAccrualSlot"], 8, slot)
    for o in (C["VR_pending"], C["VR_requestSlot"], C["VR_unlock"], C["VR_exitCap"]):
        write(out, key(1), o, 8, 0)
    write(out, key(1), C["VR_startSlot"], 8, slot)
    return ("ok", out)


def model_settle(f, prenav, ix, db, nav):
    """Settle through the existing Crust Op 9 models: pre-NAV guards, post-NAV guards, effects.

    The tail is the fixture's: coreNop and an empty trail, and the exit gate passes because the
    fixture portfolio holds no IM; the replay asserts that with the oracle on every run.
    """
    case = {"keys": list(ix["accs"]), "writable": [k in ix["writable"] for k in ix["accs"]],
            "data": list(ix["ixd"]), "prog": ix["prog"], "slot": ix["slot"], "dup": None,
            "accounts": {k: {"owner": a["owner"], "bytes": bytearray(a["data"])} for k, a in db.items()}}
    guard = f["prenav"]("pre_nav_guard", *prenav.model_scalars(case))
    if guard:
        return ("err", f["prenav"]("pre_nav_error", guard)), 0
    key, _ = shape(ix, 0)
    v, r = View(db[key(0)]), View(db[key(1)])
    burn, shares, total = r.u(C["VR_pending"], 8), r.u(C["VR_shares"], 8), v.u(C["V_totalShares"], 8)
    owner_lam, rec_lam = get(db, key(2))["lamports"], r.lamports
    guard = f["op9"]("settle_post_nav_check", burn, shares, total, nav, r.u(C["VR_unlock"], 8), ix["slot"],
                     owner_lam, rec_lam)
    if guard:
        return ("err", f["op9"]("settle_post_nav_error", guard)), 1
    out = copy.deepcopy(db)
    slot = ix["slot"]
    write(out, key(0), C["V_totalPendingShares"], 8, f["op9"]("after_burn", v.u(C["V_totalPendingShares"], 8), burn))
    write(out, key(0), C["V_totalShares"], 8, f["op9"]("after_burn", total, burn))
    remaining = f["op9"]("after_burn", shares, burn)
    if remaining == 0:
        out[key(2)] = dict(get(out, key(2)), lamports=f["op9"]("close_owner_balance", owner_lam, rec_lam))
        tomb = f["op9"]("close_receipt_magic").to_bytes(4, "little") + bytes(C["VREC_SIZE"] - 4)
        out[key(1)] = dict(out[key(1)], lamports=f["op9"]("close_receipt_balance"), data=tomb)
    else:
        write(out, key(1), C["VR_cumShareSlots"], 8,
              f["op9"]("accrue", shares, burn, r.u(C["VR_lastAccrualSlot"], 8), slot, r.u(C["VR_cumShareSlots"], 8)))
        write(out, key(1), C["VR_lastAccrualSlot"], 8, slot)
        write(out, key(1), C["VR_shares"], 8, remaining)
        write(out, key(1), C["VR_minShares"], 8, f["op9"]("clamp_min_shares", r.u(C["VR_minShares"], 8), remaining))
        for o in (C["VR_pending"], C["VR_unlock"], C["VR_requestSlot"], C["VR_exitCap"]):
            write(out, key(1), o, 8, f["op9"]("cleared_queue_field"))
    return ("ok", out), 1


# ---- checks ---------------------------------------------------------------------------

def at(ix, slot, **changes):
    return dict(copy.deepcopy(ix), slot=slot, **changes)


def request_ix(base, shares):
    return dict(copy.deepcopy(base), ixd=[5] + list(shares.to_bytes(8, "little")))


def u64(db, k, o):
    return rd(8, get(db, k)["data"], o)


def run_checks(f, prenav):
    text = ABI.read_text(encoding="utf-8")
    ix_req, ix_can, ix_set = abi_ix(text, "ixPvRequest"), abi_ix(text, "ixPvCancel"), abi_ix(text, "ixPvSettle")
    db_pv, db_idle = abi_db(text, "dbPv"), abi_db(text, "dbPvIdle")
    V, R, O = ix_req["accs"][0], ix_req["accs"][1], ix_req["accs"][2]

    def both(op, ix, db, nav=NAV):
        if op == "request":
            m, mc = model_request(f, ix, db, nav)
            o, oc = oracle_request(ix, db, nav)
            check(mc == oc, f"request: NAV resolved {mc} vs {oc} times")
        elif op == "cancel":
            m, o = model_cancel(f, ix, db), oracle_cancel(ix, db)
        else:
            m, mc = model_settle(f, prenav, ix, db, nav)
            o, oc = oracle_settle(ix, db, nav)
            check(mc == oc, f"settle: NAV resolved {mc} vs {oc} times")
        check(m[0] == o[0] and m[1] == o[1], f"{op}: model {m[0]} {m[1] if m[0] == 'err' else ''} "
                                              f"oracle {o[0]} {o[1] if o[0] == 'err' else ''}")
        return m

    # 1. Recorded fixtures in src/Abi.antt.
    recorded = {}
    for name, op, ix, db in (("fx-pv-request-receipt", "request", ix_req, db_idle),
                             ("fx-pv-request-vault", "request", ix_req, db_idle),
                             ("fx-pv-cancel-receipt", "cancel", ix_can, db_pv),
                             ("fx-pv-cancel-vault", "cancel", ix_can, db_pv)):
        expr, k, want = abi_bytes(text, name)
        check(expr.split()[0] == {"request": "requestW", "cancel": "cancelW"}[op], name + ": unexpected expression")
        status, post = both(op, ix, db)
        check(status == "ok" and post[k]["data"] == want, name + ": post-state bytes differ")
        recorded[name] = digest(want)
    expr, code = abi_code(text, "fx-pv-request-busy")
    check(expr == "requestW env0 ixPvRequest dbPv", "fx-pv-request-busy: unexpected expression")
    check(both("request", ix_req, db_pv) == ("err", code), "fx-pv-request-busy code differs")
    recorded["fx-pv-request-busy"] = code

    # 2. Lifecycles from the idle receipt. Delay 30, request at slot 123 -> unlock 153.
    lifecycles = {}
    s, db1 = both("request", ix_req, db_idle)
    check(u64(db1, R, C["VR_unlock"]) == 153 and u64(db1, V, C["V_totalPendingShares"]) == 2500, "request queue")
    check(both("settle", at(ix_set, 152), db1) == ("err", C["withdrawTimerActiveV"]), "settle before unlock")
    s, db2 = both("settle", at(ix_set, 153), db1)
    check(s == "ok" and u64(db2, R, C["VR_shares"]) == 7500 and u64(db2, V, C["V_totalShares"]) == 47500
          and u64(db2, V, C["V_totalPendingShares"]) == 0 and u64(db2, R, C["VR_pending"]) == 0
          and u64(db2, R, C["VR_minShares"]) == 7500, "request -> mature -> settle accounting")
    check(both("settle", at(ix_set, 154), db2) == ("err", C["withdrawNotRequestedV"]), "settle twice")
    lifecycles["request_mature_settle"] = digest(db2[V]["data"] + db2[R]["data"])

    s, db3 = both("cancel", at(ix_can, 140), db1)
    check(s == "ok" and u64(db3, V, C["V_totalPendingShares"]) == 0 and u64(db3, R, C["VR_shares"]) == 10000
          and all(u64(db3, R, C[f]) == 0 for f in ("VR_pending", "VR_unlock", "VR_requestSlot", "VR_exitCap"))
          and u64(db3, R, C["VR_startSlot"]) == 140, "request -> cancel restores the idle queue")
    check(both("settle", at(ix_set, 200), db3) == ("err", C["withdrawNotRequestedV"]), "settle after cancel")
    s, db4 = both("request", at(ix_req, 141), db3)
    check(s == "ok" and u64(db4, R, C["VR_unlock"]) == 171, "request again after cancel")
    check(both("request", at(ix_req, 142), db4) == ("err", C["withdrawAlreadyPendingV"]), "second request")
    lifecycles["request_cancel_request"] = digest(db4[V]["data"] + db4[R]["data"])

    s, db5 = both("request", request_ix(ix_req, 10000), db_idle)
    s, db6 = both("settle", at(ix_set, 153), db5)
    check(s == "ok" and db6[R]["data"][:4] == b"DAED" and db6[R]["lamports"] == 0
          and db6[O]["lamports"] == db_idle[O]["lamports"] + db_idle[R]["lamports"]
          and u64(db6, V, C["V_totalShares"]) == 40000, "full request -> settle closes the receipt")
    lifecycles["full_request_settle_close"] = digest(db6[V]["data"] + db6[R]["data"])
    s, db7 = both("cancel", at(ix_can, 124), db_idle)
    check(s == "ok", "cancelling an idle receipt is accepted upstream")
    lifecycles["cancel_idle"] = digest(db7[R]["data"])

    # Boundaries: the dead-share floor, a rounding exit cap, and saturating accrual.
    for total, want in ((10999, "err"), (11000, "ok")):
        db = copy.deepcopy(db_idle)
        data = bytearray(db[V]["data"])
        data[C["V_totalShares"]:C["V_totalShares"] + 8] = total.to_bytes(8, "little")
        db[V] = dict(db[V], data=bytes(data))
        check(both("request", request_ix(ix_req, 10000), db)[0] == want, f"dead-share floor at total {total}")
    s, db8 = both("request", request_ix(ix_req, 3), db_idle, nav=7)
    check(s == "ok" and u64(db8, R, C["VR_exitCap"]) == 3 * 7 // 50000 == 0, "exit cap rounds down")
    s, db9 = both("request", request_ix(ix_req, 2501), db_idle, nav=7)
    check(s == "ok" and u64(db9, R, C["VR_exitCap"]) == 2501 * 7 // 50000, "exit cap floor")
    db = copy.deepcopy(db_idle)
    data = bytearray(db[R]["data"])
    data[C["VR_cumShareSlots"]:C["VR_cumShareSlots"] + 8] = (MAX - 5).to_bytes(8, "little")
    db[R] = dict(db[R], data=bytes(data))
    s, db10 = both("request", ix_req, db)
    check(s == "ok" and u64(db10, R, C["VR_cumShareSlots"]) == MAX, "accrual saturates at u64 max")
    lifecycles["boundaries"] = "dead-share floor 999/1000, exit cap floor, accrual saturation"

    # 3. Ordered failures: single and paired mutations of the request and cancel inputs.
    def mutate_db(k, o, w, value):
        def go(ix, db):
            if k in db:
                data = bytearray(db[k]["data"])
                data[o:o + w] = value.to_bytes(w, "little")
                db[k] = dict(db[k], data=bytes(data[:len(db[k]["data"])]))
        return go

    def resize(k, n):
        return lambda ix, db: db.__setitem__(k, dict(db[k], data=(db[k]["data"] + bytes(n))[:n])) if k in db else None

    def owner(k, value):
        return lambda ix, db: db.__setitem__(k, dict(db[k], owner=value)) if k in db else None

    def ixm(field, fn):
        return lambda ix, db: ix.__setitem__(field, fn(ix[field]))

    def setkey(i, value):
        return lambda ix, db: ix["accs"].__setitem__(i, value) if i < len(ix["accs"]) else None

    common = [("vault owner", owner(V, 999)), ("vault size", resize(V, 303)),
              ("vault magic", mutate_db(V, 0, 4, 0)), ("receipt owner", owner(R, 999)),
              ("receipt size", resize(R, 151)), ("receipt magic", mutate_db(R, 0, 4, 0)),
              ("receipt vault", mutate_db(R, C["VR_vault"], 32, 77)),
              ("receipt owner key", mutate_db(R, C["VR_owner"], 32, 77)),
              ("owner not signer", ixm("signers", lambda s: [])),
              ("receipt read-only", ixm("writable", lambda w: [x for x in w if x != R])),
              ("vault read-only", ixm("writable", lambda w: [x for x in w if x != V])),
              ("duplicate account 1", setkey(1, V)), ("duplicate account 2", setkey(2, R))]
    req_only = [("four accounts", ixm("accs", lambda a: a[:4])), ("short data", ixm("ixd", lambda d: d[:8])),
                ("duplicate account 4", setkey(4, O)), ("percProg key", setkey(4, 777)),
                ("zero request", ixm("ixd", lambda d: [5] + [0] * 8)),
                ("request above shares", ixm("ixd", lambda d: [5] + list((10001).to_bytes(8, "little")))),
                ("request leaves under 1000", lambda ix, db: (
                    mutate_db(V, C["V_totalShares"], 8, 10500)(ix, db),
                    ix.__setitem__("ixd", [5] + list((10000).to_bytes(8, "little"))))),
                ("already pending", mutate_db(R, C["VR_pending"], 8, 1)),
                ("delay overflows", mutate_db(V, C["V_withdrawDelaySlots"], 8, MAX)),
                ("queue total overflows", mutate_db(V, C["V_totalPendingShares"], 8, MAX - 100))]
    can_only = [("two accounts", ixm("accs", lambda a: a[:2])),
                ("pending above queue total", mutate_db(V, C["V_totalPendingShares"], 8, 2499))]
    counts = {}
    for op, ix0, db0, rows in (("request", ix_req, db_idle, common + req_only),
                               ("cancel", ix_can, db_pv, common + can_only)):
        n = 0
        for name, fn in rows:
            ix, db = copy.deepcopy(ix0), copy.deepcopy(db0)
            fn(ix, db)
            check(both(op, ix, db)[0] == "err", f"{op}: {name} was accepted")
            n += 1
        for (n1, f1), (n2, f2) in ((a, b) for a in rows for b in rows if a is not b):
            ix, db = copy.deepcopy(ix0), copy.deepcopy(db0)
            f1(ix, db)
            f2(ix, db)
            both(op, ix, db)
            n += 1
        counts[op] = n

    # 4. Random lifecycles: request, cancel and settle at random slots and amounts.
    rng = random.Random(0x0506)
    steps, outcomes = 0, {}
    for _ in range(300):
        db, slot = copy.deepcopy(db_idle), 123
        for _ in range(rng.randrange(2, 7)):
            slot += rng.choice((0, 1, 15, 29, 30, 31, 200))
            op = rng.choice(("request", "request", "cancel", "settle", "settle"))
            if op == "request":
                ix = at(request_ix(ix_req, rng.choice((1, 999, 2500, 9000, 9001, 10000, 10001,
                                                     rng.randrange(1, 12000)))), slot)
            elif op == "cancel":
                ix = at(ix_can, slot)
            else:
                ix = at(ix_set, slot)
            nav = rng.choice((NAV, NAV, 0, 1, MAX))
            m = both(op, ix, db, nav)
            label = op + ":" + ("ok" if m[0] == "ok" else str(m[1]))
            outcomes[label] = outcomes.get(label, 0) + 1
            steps += 1
            if m[0] == "ok":
                db = m[1]
                if op == "settle" and get(db, R)["data"][:4] == b"DAED":
                    break
    return {"recorded_fixtures": recorded, "lifecycles": lifecycles,
            "ordered_failure_cases": counts, "random_lifecycles": 300, "random_steps": steps,
            "random_outcomes": dict(sorted(outcomes.items()))}


MUTANTS = [
    ("request dead-share floor 1000 -> 999", "total - req >= 1000", "total - req >= 999"),
    ("request pending check dropped", "else if pending != 0 { 19 }", "else if pending != pending { 19 }"),
    # Dropping the NAV-0 branch is an equivalent mutant (muldiv(req, 0, total) is 0), so test rounding instead.
    ("request exit cap rounds up", "if nav == 0 { 0 } else { muldiv(req, nav, total) }",
     "if nav == 0 { 0 } else { ceildiv(req, nav, total) }"),
    ("request vault writability before NAV order", "if !w_vault { 22 }", "if !w_vault { 21 }"),
    ("request busy code", "else if guard == 19 { 515 }", "else if guard == 19 { 514 }"),
    ("cancel signer before writable", "else if !w_receipt { 5 }\n    else if !owner_signs { 6 }",
     "else if !owner_signs { 6 }\n    else if !w_receipt { 5 }"),
    ("cancel pending bound", "else if pending > total_pending { 16 }", "else if pending >= total_pending { 16 }"),
    ("accrue saturation", "if a <= U64_MAX - b { a + b } else { U64_MAX }", "if a <= U64_MAX - b { a + b } else { 0 }"),
]


def compile_all(home, tmp, op56_source=None):
    prenav = load("replay_op9_prenav")
    fs, hashes = {}, {}
    for label, path in (("op56", op56_source or SOURCE), ("op9", HERE / "vault_op9.crust"),
                        ("prenav", HERE / "vault_op9_prenav.crust")):
        fs[label], hashes[label] = compiled(home, Path(tmp), path)
    return fs, hashes, prenav


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--crust-home", type=Path, required=True)
    p.add_argument("--allow-unpinned-local-tree", action="store_true",
                   help="developer-only; labels the receipt as unpinned")
    p.add_argument("--mutants", action="store_true", help="require the replay to refuse edited Op 5/6 models")
    a = p.parse_args()
    home = a.crust_home.resolve()
    if not a.allow_unpinned_local_tree:
        rev = subprocess.check_output(["git", "-C", str(home), "rev-parse", "HEAD"], text=True).strip()
        check(rev == PIN and not subprocess.check_output(["git", "-C", str(home), "status", "--porcelain"]),
              "use the pinned, clean Crust checkout")
    if a.mutants:
        original = SOURCE.read_text(encoding="utf-8")
        results = {}
        with TemporaryDirectory(prefix="percolator-crust-op56-mutants-") as tmp:
            path = Path(tmp) / "vault_op56.crust"
            for name, old, new in [("unmodified", "", "")] + MUTANTS:
                check(name == "unmodified" or original.count(old) == 1, "mutation site not unique: " + name)
                path.write_text(original.replace(old, new) if old else original, encoding="utf-8")
                try:
                    fs, _, prenav = compile_all(home, tmp, path)
                    run_checks(fs, prenav)
                    results[name] = "accepted"
                except (ValueError, Exception) as e:  # a trap in the mutant also counts as refused
                    results[name] = "refused: " + str(e)[:120]
        ok = results["unmodified"] == "accepted" and all(v.startswith("refused") for k, v in results.items() if k != "unmodified")
        print(json.dumps({"mutants": len(MUTANTS), "all_refused_and_original_accepted": ok, "results": results}, indent=2))
        sys.exit(0 if ok else 1)
    with TemporaryDirectory(prefix="percolator-crust-op56-") as tmp:
        fs, hashes, prenav = compile_all(home, tmp)
        record = {"schema": "percolator/crust-op56-model/v1",
                  "scope": "Vault Op 5 request and Op 6 cancel, and request/cancel/settle lifecycles over recorded Abi.antt literals",
                  "crust_checkout_pin_verified": not a.allow_unpinned_local_tree, "crust_pin": PIN,
                  "reference_commit": REFERENCE,
                  "reference_functions": ["requestChecks1", "requestChecks2", "requestEffects", "requestW",
                                          "cancelChecks", "cancelEffects", "cancelW", "settle"],
                  "abi_sha256": digest(ABI.read_bytes()),
                  "source_sha256": {k: digest(p.read_bytes()) for k, p in (
                      ("vault_op56.crust", SOURCE), ("vault_op9.crust", HERE / "vault_op9.crust"),
                      ("vault_op9_prenav.crust", HERE / "vault_op9_prenav.crust"))},
                  "generated_python_sha256": hashes, "constants_traced": trace_constants(),
                  "oracle": "literal transcription of requestW, cancelW and settle env0 coreNop over account maps",
                  "nav_environment": "env0: requestNav and settleNav return 40000 in the fixtures; random runs vary it",
                  "settle_tail_in_model": "coreNop, empty trail; the oracle runs the exit gate and must agree",
                  "checks": run_checks(fs, prenav),
                  "upstream_executable_replayed": False, "core_program_executed": False,
                  "sbf_executed": False, "deployed": False}
    print(json.dumps(record, indent=2))


if __name__ == "__main__":
    main()
