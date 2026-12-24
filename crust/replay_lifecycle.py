#!/usr/bin/env python3
"""Replay the vault withdrawal lifecycle in Crust and in the compiled Percolator programs.

request (Op 5) -> settle (Op 9) and request (Op 5) -> cancel (Op 6), for a vault with no open
position. The reference is not a transcription: it is percolator_vault.so and percolator.so,
compiled from percolator-lean by its pinned compiler and executed in LiteSVM with the bundled SPL
Token program. The build must match the SHA-256 digests percolator-lean pins for both programs.

For each instruction the Crust model predicts the outcome. On success the owner, lamports and
every byte of every account must match the VM; on failure the error code must match and no
account may change. NAV is computed from the portfolio bytes and the payout is a real Core and
SPL Token CPI, so nothing in this replay is mocked.
"""
import argparse
import copy
import hashlib
import json
from pathlib import Path
import random
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import replay_op56 as op56  # noqa: E402
import replay_op9_prenav as prenav  # noqa: E402

C, MAX, check, digest = op56.C, op56.MAX, op56.check, op56.digest
PIN = op56.PIN
REFERENCE = {"repository": "https://github.com/Solizardking/percolator-lean",
             "commit": "94ea245b6ca28b074512984b4f02ab97d70f58c2",
             "compiler": "aeyakovenko/lean-svm@7dc0f9353f372804b4a6a4f731a4833519a32b19"}
# Percolator/Verify/TypedCertifiedIndex.lean, CertifiedTarget.expectedDigest.
ELFS = {"percolator_vault.so": "abffc0196a2bdc86a626a7eb5907c8e02cafad9fe3747482a328303d870ec4e2",
        "percolator.so": "a79323f143268571169ff496118d9e8149e0eb942297a40779e5280d0d947e26"}
MODELS = {"op56": "vault_op56.crust", "prenav": "vault_op9_prenav.crust", "op9": "vault_op9.crust",
          "tail": "vault_op9_tail.crust", "life": "vault_lifecycle.crust"}
F_MAGIC, F_DEX, F_OWNER, F_LEGS, LEG = 0, 24, 56, 144, 104
D_VAULT, D_BALANCE, D_CAPITAL, T_AMOUNT = 40, 88, 96, 64
ALLOWED_MISMATCH = {
    # The AnTT port (and so the Crust guards 32 and 36) refuses a truncated Core account with
    # AccountDataTooSmall before reading it. The compiled program has no such check there: it
    # reads the zero padding after the account and fails a later check. Both refuse.
    "settle: dex truncated": (C["mintMismatch"], op56.TOO_SMALL),
    "settle: portfolio truncated": (C["invalidAccountData"], op56.TOO_SMALL),
}


# ---- state -----------------------------------------------------------------------------

class World:
    """Fixed local keys and the seeded accounts, in the integer form the Crust adapters use."""

    def __init__(self):
        from solders.keypair import Keypair
        from solders.pubkey import Pubkey
        self.Pubkey, self.signers = Pubkey, {}

        def key(tag, signer=False):
            kp = Keypair.from_seed(hashlib.sha256(b"percolator-crust-lifecycle:test-only:" + tag.encode()).digest())
            k = self.num(kp.pubkey())
            self.signers[k] = kp
            return k
        self.vault_prog, self.core = key("vault-program"), key("core-program")
        self.vault, self.receipt, self.owner = key("vault"), key("receipt"), key("owner")
        self.dest, self.dex, self.pfl, self.mint = key("dest"), key("dex"), key("portfolio"), key("mint")
        self.other = key("other")
        self.payer = key("payer")
        self.token = op56.TOKEN
        auth, self.bump = Pubkey.find_program_address([b"pvlt", self.raw(self.vault)], self.pk(self.vault_prog))
        dexv, self.dex_bump = Pubkey.find_program_address([b"dvlt", self.raw(self.dex)], self.pk(self.core))
        self.auth, self.dex_vault = self.num(auth), self.num(dexv)

    @staticmethod
    def num(pubkey):
        return int.from_bytes(bytes(pubkey), "little")

    @staticmethod
    def raw(k):
        return k.to_bytes(32, "little")

    def pk(self, k):
        return self.Pubkey.from_bytes(self.raw(k))

    def db(self, shares=10000, total=50000, capital=40000, locked=0, delay=30, lockup=10, last=100,
           other_capital=1_000_000):
        put = lambda size, *fields: self.build(size, fields)
        u = lambda o, v, w=8: (o, v, w)
        v = put(304, u(0, C["MAGIC_PVAULT"], 4), u(4, self.bump, 1), u(5, 1, 1), u(8, self.core, 32),
                u(40, self.dex, 32), u(72, self.pfl, 32), u(136, lockup), u(152, total), u(264, delay))
        r = put(152, u(0, C["MAGIC_PVREC"], 4), u(8, self.vault, 32), u(40, self.owner, 32), u(72, shares),
                u(80, last), u(104, last), u(128, shares), u(136, 77), u(144, last))
        f = put(976, u(0, 0x4F4C4650, 4), u(8, 1), u(16, locked), u(24, self.dex, 32), u(56, self.auth, 32),
                u(88, capital))
        d = put(136, u(0, 0x58454450, 4), u(4, 2, 1), u(5, self.dex_bump, 1), u(6, 6, 1), u(8, self.mint, 32),
                u(40, self.dex_vault, 32), u(88, other_capital + capital), u(96, other_capital + capital))
        tok = lambda owner, amount: put(165, u(0, self.mint, 32), u(32, owner, 32), u(64, amount), u(108, 1, 1))
        m = put(82, u(0, 0, 4), u(36, 5_000_000), u(44, 6, 1), u(45, 1, 1))
        rent = lambda n: (128 + n) * 6960
        acc = lambda owner, data: {"lamports": rent(len(data)), "owner": owner, "data": data}
        return {self.vault: acc(self.vault_prog, v), self.receipt: acc(self.vault_prog, r),
                self.owner: {"lamports": 10_000_000, "owner": 0, "data": b""},
                self.dest: acc(self.token, tok(self.owner, 7)), self.dex: acc(self.core, d),
                self.pfl: acc(self.core, f), self.mint: acc(self.token, m),
                self.dex_vault: acc(self.token, tok(self.dex_vault, other_capital + capital))}

    @staticmethod
    def build(size, fields):
        data = bytearray(size)
        for o, v, w in fields:
            data[o:o + w] = v.to_bytes(w, "little")
        return bytes(data)

    def request(self, shares, slot):
        return {"prog": self.vault_prog, "accs": [self.vault, self.receipt, self.owner, self.pfl, self.core],
                "signers": [self.owner], "writable": [self.vault, self.receipt],
                "ixd": [5] + list(shares.to_bytes(8, "little")), "slot": slot}

    def cancel(self, slot):
        return {"prog": self.vault_prog, "accs": [self.vault, self.receipt, self.owner],
                "signers": [self.owner], "writable": [self.vault, self.receipt], "ixd": [6], "slot": slot}

    def settle(self, slot):
        return {"prog": self.vault_prog,
                "accs": [self.vault, self.receipt, self.owner, self.dest, self.dex, self.pfl, self.auth, self.mint,
                         self.dex_vault, self.token, self.core],
                "signers": [], "ixd": [9], "slot": slot,
                "writable": [self.vault, self.receipt, self.owner, self.dest, self.dex, self.pfl, self.dex_vault]}


# ---- the compiled programs in LiteSVM ----------------------------------------------------

# InstructionError variants that a program returns as `code << 32`.
BUILTIN = {"InvalidArgument": 2, "InvalidInstructionData": 3, "InvalidAccountData": 4, "AccountDataTooSmall": 5,
           "InsufficientFunds": 6, "IncorrectProgramId": 7, "MissingRequiredSignature": 8,
           "NotEnoughAccountKeys": 11, "IllegalOwner": 18, "ArithmeticOverflow": 24}


class Runtime:
    def __init__(self, world, elf_dir):
        from solders.litesvm import LiteSVM
        self.w, self.vm = world, LiteSVM()
        self.vm.add_program(world.pk(world.vault_prog), (elf_dir / "percolator_vault.so").read_bytes())
        self.vm.add_program(world.pk(world.core), (elf_dir / "percolator.so").read_bytes())
        self.vm.airdrop(world.pk(world.payer), 10 ** 12)
        self.known, self.runs, self.units = set(), 0, {}

    def load(self, db):
        from solders.account import Account
        for k in self.known - set(db):
            self.vm.set_account(self.w.pk(k), Account(0, b"", self.w.pk(0)))
        for k, a in db.items():
            self.vm.set_account(self.w.pk(k), Account(a["lamports"], a["data"], self.w.pk(a["owner"])))
        self.known |= set(db)

    def read(self, keys):
        out = {}
        for k in keys:
            a = self.vm.get_account(self.w.pk(k))
            if a is not None and a.lamports:
                out[k] = {"lamports": a.lamports, "owner": self.w.num(a.owner), "data": bytes(a.data)}
        return out

    def run(self, ix, db, refund=None):
        """Execute one instruction on exactly these accounts; `refund` funds an account afterwards."""
        from solders.instruction import AccountMeta, Instruction
        from solders.message import Message
        from solders.system_program import TransferParams, transfer
        from solders.transaction import Transaction
        self.load(db)
        clock = self.vm.get_clock()
        clock.slot = ix["slot"]
        self.vm.set_clock(clock)
        ixs = [Instruction(self.w.pk(ix["prog"]), bytes(ix["ixd"]), [
            AccountMeta(self.w.pk(k), k in ix["signers"], k in ix["writable"]) for k in ix["accs"]])]
        payer = self.w.signers[self.w.payer]
        if refund:
            ixs.append(transfer(TransferParams(from_pubkey=payer.pubkey(), to_pubkey=self.w.pk(refund[0]),
                                               lamports=refund[1])))
        self.vm.expire_blockhash()
        used = [payer] + [self.w.signers[k] for k in dict.fromkeys(ix["accs"]) if k in ix["signers"]]
        tx = Transaction(used, Message(ixs, payer.pubkey()), self.vm.latest_blockhash())
        result = self.vm.send_transaction(tx)
        self.runs += 1
        post = self.read(set(db) | set(ix["accs"]) - {self.w.token, self.w.core})
        if hasattr(result, "err"):
            return ("err", self.code(result.err())), post
        op = ix["ixd"][0]
        self.units[op] = max(self.units.get(op, 0), result.compute_units_consumed())
        return ("ok", None), post

    @staticmethod
    def code(err):
        inner = getattr(err, "err", None)
        check(inner is not None, "the runtime refused the transaction itself: " + repr(err))
        custom = getattr(inner, "code", None)
        if custom is not None:
            return custom
        name = str(inner).split(".")[-1]
        check(name in BUILTIN, "unmapped program error: " + repr(err))
        return BUILTIN[name] << 32


# ---- the Crust model, with NAV and payout linked in -----------------------------------------

def nav_stage(f, check_name, ix, db):
    """Read NAV from the portfolio. Returns (error, nav)."""
    ids = {}
    ident = lambda value: ids.setdefault(value, len(ids) + 1)
    settle = check_name == "settle_nav_check"
    key_pfl, key_perc = ix["accs"][5 if settle else 3], ix["accs"][10 if settle else 4]
    account = op56.get(db, key_pfl)
    pfl, vault = account["data"], op56.View(db[ix["accs"][0]])
    whole = len(pfl) == 976
    u = lambda o, w: int.from_bytes(pfl[o:o + w], "little") if whole else 0
    guard = f["life"](check_name, ident(key_pfl), ident(vault.u(72, 32)), ident(account["owner"]), ident(key_perc),
                      len(pfl), u(F_MAGIC, 4), u(C["F_capital"], 8), u(C["F_totalLockedMm"], 8))
    if guard:
        return f["life"]("nav_error", guard), 0
    check(u(C["F_totalIm"], 8) == 0 and not any(pfl[F_LEGS + i * LEG] for i in range(8)),
          "out of scope: the vault holds an open position")
    check(len(ix["accs"]) == (11 if settle else 5), "out of scope: trailing market accounts")
    return None, f["life"]("flat_nav", u(C["F_capital"], 8), u(C["F_totalLockedMm"], 8))


def predict(f, ix, db):
    """The Crust outcome of one instruction: ("err", code) or ("ok", accounts)."""
    op = ix["ixd"][0]
    if op == 6:
        return op56.model_cancel(f, ix, db)
    if op == 5:
        first, calls = op56.model_request(f, ix, db, 0)
        if first[0] == "err" and calls == 0:
            return first
        error, nav = nav_stage(f, "flat_nav_check", ix, db)
        return ("err", error) if error else op56.model_request(f, ix, db, nav)[0]
    first, calls = op56.model_settle(f, prenav, ix, db, 0)
    if first[0] == "err" and calls == 0:
        return first
    error, nav = nav_stage(f, "settle_nav_check", ix, db)
    if error:
        return ("err", error)
    result, _ = op56.model_settle(f, prenav, ix, db, nav)
    if result[0] == "err":
        return result
    out = result[1]
    V, R, _, D, X, P, auth, mint, xv, _, _ = ix["accs"]
    v, r = op56.View(db[V]), op56.View(db[R])
    pay = f["op9"]("settle_payout", r.u(C["VR_pending"], 8), nav, v.u(C["V_totalShares"], 8), r.u(C["VR_exitCap"], 8))
    plan = f["tail"]("settle_cpi_plan", pay, 0)
    p, x, src, dst = (op56.View(out[k]) for k in (P, X, xv, D))
    if plan == 1:
        ids = {}
        ident = lambda value: ids.setdefault(value, len(ids) + 1)
        guard = f["life"]("payout_check", ident(p.u(F_DEX, 32)), ident(X), ident(p.u(F_OWNER, 32)), ident(auth),
                          ident(mint), ident(x.u(8, 32)), ident(xv), ident(x.u(D_VAULT, 32)), pay,
                          p.u(C["F_capital"], 8), x.u(D_CAPITAL, 8), x.u(D_BALANCE, 8), src.u(T_AMOUNT, 8))
        if guard:
            return ("err", f["life"]("payout_error", guard))
        for k, view, o in ((P, p, C["F_capital"]), (X, x, D_CAPITAL), (X, x, D_BALANCE), (xv, src, T_AMOUNT)):
            op56.write(out, k, o, 8, f["life"]("debit", view.u(o, 8), pay))
        op56.write(out, D, T_AMOUNT, 8, f["life"]("credit", dst.u(T_AMOUNT, 8), pay))
    after = op56.View(out[P])
    stage = f["tail"]("settle_tail_stage", plan == 1, False, True, pay, after.u(C["F_capital"], 8),
                      after.u(C["F_totalLockedMm"], 8), after.u(C["F_totalIm"], 8))
    return ("err", f["tail"]("settle_tail_error", stage, 0)) if stage else ("ok", out)


# ---- comparison -------------------------------------------------------------------------

def live(db):
    return {k: a for k, a in db.items() if a["lamports"]}


class Replay:
    def __init__(self, f, runtime, collect=False):
        self.f, self.rt, self.w = f, runtime, runtime.w
        self.codes, self.differences, self.accounts, self.bytes = {}, {}, 0, 0

    def step(self, ix, db, label):
        want = predict(self.f, ix, db)
        got, post = self.rt.run(ix, db)
        op = {5: "request", 6: "cancel", 9: "settle"}[ix["ixd"][0]]
        if got[0] == "err":
            check(post == live(db), label + ": a refused instruction changed an account")
        if got[0] != want[0] or (got[0] == "err" and got[1] != want[1]):
            found = (got[1], want[1] if want[0] == "err" else "accepted")
            check(ALLOWED_MISMATCH.get(label) == found,
                  f"{label}: program {got[0]} {got[1]}, Crust {want[0]} {want[1] if want[0] == 'err' else ''}")
            self.differences[label] = {"program": found[0], "crust": found[1]}
        if got[0] == "ok":
            expected = live(want[1])
            for k in sorted(set(post) | set(expected)):
                check(post.get(k) == expected.get(k), f"{label}: post-state differs in account {self.name(k)}")
                self.accounts += 1
                self.bytes += len(post.get(k, {"data": b""})["data"])
        tag = op + ":" + ("ok" if got[0] == "ok" else str(got[1]))
        self.codes[tag] = self.codes.get(tag, 0) + 1
        return got if got[0] == "err" else ("ok", want[1])

    def name(self, k):
        return next((n for n, v in vars(self.w).items() if v == k), hex(k))


def edit(k, o, w, value):
    def go(ix, db):
        if k in db and o + w <= len(db[k]["data"]):
            data = bytearray(db[k]["data"])
            data[o:o + w] = value.to_bytes(w, "little")
            db[k] = dict(db[k], data=bytes(data))
    return go


def resize(k, n):
    return lambda ix, db: db.__setitem__(k, dict(db[k], data=(db[k]["data"] + bytes(n))[:n]))


def owned(k, value):
    return lambda ix, db: db.__setitem__(k, dict(db[k], owner=value))


def field(name, fn):
    return lambda ix, db: ix.__setitem__(name, fn(ix[name]))


def account(i, value):
    return lambda ix, db: ix["accs"].__setitem__(i, value) if i < len(ix["accs"]) else None


def without(k):
    return lambda keys: [x for x in keys if x != k]


def failures(w):
    """Every single mutation; each names the instruction input or account it breaks."""
    V, R, O, P, X, D = w.vault, w.receipt, w.owner, w.pfl, w.dex, w.dest
    common = [("vault owner", owned(V, w.other)), ("vault size", resize(V, 303)), ("vault magic", edit(V, 0, 4, 0)),
              ("receipt owner", owned(R, w.other)), ("receipt size", resize(R, 151)),
              ("receipt magic", edit(R, 0, 4, 0)), ("receipt vault", edit(R, 8, 32, 77)),
              ("receipt owner key", edit(R, 40, 32, 77)),
              ("receipt read-only", field("writable", without(R))), ("vault read-only", field("writable", without(V))),
              ("account 1 repeats 0", account(1, V)), ("account 2 repeats 1", account(2, R))]
    signed = [("owner not signer", field("signers", lambda s: []))]
    nav = [("portfolio key", edit(V, 72, 32, 77)), ("portfolio owner", owned(P, w.other)),
           ("portfolio size", resize(P, 975)), ("portfolio magic", edit(P, 0, 4, 0)),
           ("portfolio value overflows", edit(P, 16, 8, MAX))]
    request = common + signed + nav + [
        ("four accounts", field("accs", lambda a: a[:4])), ("short data", field("ixd", lambda d: d[:8])),
        ("account 4 repeats 2", account(4, O)), ("Core program key", edit(V, 8, 32, 77)),
        ("zero request", field("ixd", lambda d: [5] + [0] * 8)),
        ("request above shares", field("ixd", lambda d: [5] + list((10001).to_bytes(8, "little")))),
        ("dead-share floor", edit(V, 152, 8, 3499)), ("already pending", edit(R, 88, 8, 1)),
        ("delay overflows", edit(V, 264, 8, MAX)), ("queue total overflows", edit(V, 296, 8, MAX - 100))]
    cancel = common + signed + [("two accounts", field("accs", lambda a: a[:2])),
                                ("pending above queue total", edit(V, 296, 8, 2499))]
    settle = common + nav + [
        ("ten accounts", field("accs", lambda a: a[:10])), ("account 10 repeats 9", account(10, w.token)),
        ("owner read-only", field("writable", without(O))), ("Core program key", edit(V, 8, 32, 77)),
        ("dex key", edit(V, 40, 32, 77)), ("token program", account(9, w.other)),
        ("destination owner program", owned(D, w.other)), ("destination size", resize(D, 164)),
        ("destination frozen", edit(D, 108, 1, 2)), ("destination owner", edit(D, 32, 32, 77)),
        ("destination mint", edit(D, 0, 32, 77)), ("lockup overflows", edit(V, 136, 8, MAX)),
        ("lockup active", edit(V, 136, 8, 1000)), ("nothing pending", edit(R, 88, 8, 0)),
        ("timer active", edit(R, 96, 8, 154)), ("pending above queue total", edit(V, 296, 8, 2499)),
        ("pending above shares", edit(R, 72, 8, 2499)), ("dead-share floor", edit(V, 152, 8, 3499)),
        ("portfolio dex", edit(P, F_DEX, 32, 77)), ("portfolio authority", edit(P, F_OWNER, 32, 77)),
        ("mint account", account(7, w.other)), ("dex vault key", edit(X, D_VAULT, 32, 77)),
        ("free capital short", lambda ix, db: (edit(P, 88, 8, 1799)(ix, db), edit(P, 16, 8, 38201)(ix, db))),
        ("dex capital short", edit(X, D_CAPITAL, 8, 1799)), ("dex balance short", edit(X, D_BALANCE, 8, 1799)),
        ("dex vault tokens short", edit(w.dex_vault, T_AMOUNT, 8, 1799))]
    return {"request": request, "cancel": cancel, "settle": settle}


def run_checks(f, runtime, rounds):
    w, t = runtime.w, Replay(f, runtime)
    V, R, O, P, X, D = w.vault, w.receipt, w.owner, w.pfl, w.dex, w.dest
    u = lambda db, k, o: int.from_bytes(db[k]["data"][o:o + 8], "little")
    state = lambda db: digest(b"".join(w.raw(k) + a["data"] for k, a in sorted(live(db).items())))
    ok = lambda ix, db, label: (lambda s: (check(s[0] == "ok", label + ": refused"), s[1])[1])(t.step(ix, db, label))

    def refused(ix, db, label, code):
        check(t.step(ix, db, label) == ("err", code), f"{label}: expected {code}")
    cases = []

    # Lifecycles. Request 2,500 of 10,000 shares at slot 123 with a 30-slot delay.
    idle = w.db()
    queued = ok(w.request(2500, 123), idle, "request")
    check((u(queued, R, 96), u(queued, R, 120), u(queued, V, 296)) == (153, 2000, 2500), "queue fields")
    refused(w.request(1, 124), queued, "request while pending", C["withdrawAlreadyPendingV"])
    refused(w.settle(152), queued, "settle one slot early", C["withdrawTimerActiveV"])
    paid = ok(w.settle(153), queued, "settle at maturity")
    check(u(paid, D, 64) - u(queued, D, 64) == 2000 == u(queued, P, 88) - u(paid, P, 88), "payout is 2,000")
    refused(w.settle(154), paid, "settle twice", C["withdrawNotRequestedV"])
    cases.append({"case": "request -> settle", "steps": ["request", "settle"], "paid": 2000, "post_state": state(paid)})

    gone = ok(w.cancel(140), queued, "cancel")
    check(u(gone, V, 296) == 0 and u(gone, R, 72) == 10000 and gone[D] == idle[D], "cancel moves no money")
    refused(w.settle(200), gone, "settle after cancel", C["withdrawNotRequestedV"])
    again = ok(w.request(2500, 141), gone, "request after cancel")
    check(u(again, R, 96) == 171, "a new request restarts the timer")
    cases.append({"case": "request -> cancel", "steps": ["request", "cancel"], "paid": 0, "post_state": state(gone)})

    def lifecycle(name, paid_want, between=(), shares=2500, **world):
        start = w.db(**world)
        db = copy.deepcopy(ok(w.request(shares, 123), start, name + ": request"))
        for e in between:
            e(None, db)
        end = ok(w.settle(153), db, name + ": settle")
        paid_now = u(end, D, 64) - u(db, D, 64)
        check(paid_now == paid_want, f"{name}: paid {paid_now}, expected {paid_want}")
        cases.append({"case": name, "steps": ["request", "settle"], "paid": paid_now, "post_state": state(end)})
        return db, end
    lifecycle("vault gains value while queued: the request-time cap holds", 2000, [edit(P, 88, 8, 80000)])
    lifecycle("vault loses value while queued: the live value is paid", 1000, [edit(P, 88, 8, 20000)])
    lifecycle("vault is empty at settlement: shares burn, no transfer", 0, [edit(P, 88, 8, 0)])
    lifecycle("payout rounds down", 2001 * 40000 // 50000, shares=2001)
    lifecycle("last shares above the dead-share floor", 10000 * 40000 // 11000, shares=10000, total=11000)
    queued_all, _ = lifecycle("full exit closes the receipt", 8000, shares=10000)

    # The closed receipt has no lamports, so the VM drops it. Refund it inside the same transaction
    # to read the 152 bytes the program left behind.
    want = predict(f, w.settle(153), queued_all)[1]
    got, post = runtime.run(w.settle(153), queued_all, refund=(R, 2_000_000))
    check(got[0] == "ok" and post[R] == dict(want[R], lamports=2_000_000), "tombstone bytes")
    check(post[R]["data"] == b"DAED" + bytes(148), "tombstone is the closed magic and zeroes")
    refused(w.settle(154), post, "settle a revived tombstone", C["invalidMagic"])
    cases.append({"case": "closed receipt bytes, and settling it again", "steps": ["settle", "refund", "settle"],
                  "paid": 8000, "post_state": digest(post[R]["data"])})

    ok(w.cancel(124), idle, "cancel with nothing pending")
    near = copy.deepcopy(idle)
    edit(R, 136, 8, MAX - 5)(None, near)
    check(u(ok(w.request(2500, 123), near, "accrual saturates"), R, 136) == MAX, "accrual saturation")
    for total, code in ((3499, C["insufficientFunds"]), (3500, None)):
        db = w.db(shares=2500, total=total)
        label = f"request leaves {total - 2500} dead shares"
        refused(w.request(2500, 123), db, label, code) if code else ok(w.request(2500, 123), db, label)

    # Error order: every single failure, then every ordered pair.
    counts = {}
    ready = {"request": (w.request(2500, 123), idle), "cancel": (w.cancel(140), queued),
             "settle": (w.settle(153), queued)}
    capped = copy.deepcopy(queued)  # settle's 1,799 edits assume a payout of 1,800
    edit(R, 120, 8, 1800)(None, capped)
    ready["settle"] = (w.settle(153), capped)
    for op, rows in failures(w).items():
        ix0, db0 = ready[op]
        for name, fn in rows:
            ix, db = copy.deepcopy(ix0), copy.deepcopy(db0)
            fn(ix, db)
            check(t.step(ix, db, f"{op}: {name}")[0] == "err", f"{op}: {name} was accepted")
        pairs = 0
        for a in range(len(rows)):
            for b in range(len(rows)):
                if a != b:
                    ix, db = copy.deepcopy(ix0), copy.deepcopy(db0)
                    rows[a][1](ix, db)
                    rows[b][1](ix, db)
                    t.step(ix, db, f"{op}: {rows[a][0]} + {rows[b][0]}")
                    pairs += 1
        counts[op] = {"single": len(rows), "ordered_pairs": pairs}
    for name, fn in (("dex truncated", resize(X, 39)), ("portfolio truncated", resize(P, 111))):
        ix, db = copy.deepcopy(ready["settle"])
        fn(ix, db)
        t.step(ix, db, "settle: " + name)

    # Random sequences: real state carried from step to step, with the vault's value moving.
    rng, steps = random.Random(0x050609), 0
    for n in range(rounds):
        capital = rng.choice((40000, 1, 999_999_937, rng.randrange(1, 1 << 40)))
        db, slot = w.db(shares=10000, total=rng.choice((11000, 50000, 99991)), capital=capital), 123
        for i in range(rng.randrange(3, 9)):
            slot += rng.choice((0, 1, 15, 29, 30, 31, 200))
            op = rng.choice(("request", "request", "cancel", "settle", "settle"))
            ix = {"request": lambda: w.request(rng.choice((1, 999, 2500, 10000, 10001, rng.randrange(1, 12000))), slot),
                  "cancel": lambda: w.cancel(slot), "settle": lambda: w.settle(slot)}[op]()
            result = t.step(ix, db, f"random {n}.{i} {op}")
            steps += 1
            if result[0] == "ok":
                db = result[1]
                if not db[R]["lamports"]:
                    break
            if rng.random() < 0.3:  # trading profit or loss, seeded because no market is open
                old, new = u(db, P, 88), rng.randrange(0, 2 * capital + 2)
                db = copy.deepcopy(db)
                edit(P, 88, 8, new)(None, db)
                for k, o in ((X, D_CAPITAL), (X, D_BALANCE), (w.dex_vault, T_AMOUNT)):
                    edit(k, o, 8, u(db, k, o) - old + new)(None, db)
    check(set(t.differences) == set(ALLOWED_MISMATCH), "the list of known differences is out of date: "
          + repr(sorted(t.differences)))
    return cases, counts, {"sequences": rounds, "steps": steps}, t


MUTANTS = [
    ("op56", "exit cap rounds up", "muldiv(req, nav, total)", "ceildiv(req, nav, total)"),
    ("op56", "dead-share floor", "total - req >= 1000", "total - req >= 999"),
    ("op56", "cancel guards swapped", "else if !w_receipt { 5 }\n    else if !owner_signs { 6 }",
     "else if !owner_signs { 6 }\n    else if !w_receipt { 5 }"),
    ("op9", "request-time cap ignored", "if live <= exit_cap { live } else { exit_cap }", "live"),
    ("prenav", "timer off by one", "if unlock > slot { 39 }", "if unlock >= slot { 39 }"),
    ("prenav", "wrong lockup code", "if g == 35 { 501 }", "if g == 35 { 502 }"),
    ("life", "locked margin left out of NAV", "{ capital + locked }", "{ capital }"),
    ("life", "NAV guards in request order at settle", "else if pfl_len != 976 { 3 }\n    else { flat",
     "else { flat"),
    ("life", "payout may exceed free capital", "else if pay > capital { 5 }", "else if pay > capital + 1 { 5 }"),
    ("life", "Core error order", "else if pay > capital { 5 }\n    else if pay > total_capital { 6 }",
     "else if pay > total_capital { 6 }\n    else if pay > capital { 5 }"),
    ("life", "debit off by one", "{ balance - pay }", "{ balance - pay + 1 }"),
]


def models(home, tmp, override=None):
    out = {}
    for label, name in MODELS.items():
        path = HERE / name
        if override and override[0] == label:
            path = Path(tmp) / name
            path.write_text(override[1], encoding="utf-8")
        out[label] = op56.compiled(home, Path(tmp), path)[0]
    return out


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--crust-home", type=Path, required=True, help="clean Crust checkout at " + PIN)
    p.add_argument("--elf-dir", type=Path, required=True, help="output of crust/build_percolator_elfs.sh")
    p.add_argument("--rounds", type=int, default=400, help="random sequences")
    p.add_argument("--mutants", action="store_true", help="require the programs to refute edited Crust rules")
    a = p.parse_args()
    home, elf_dir = a.crust_home.resolve(), a.elf_dir.resolve()
    git = lambda path, *args: subprocess.check_output(["git", "-C", str(path), *args], text=True).strip()
    check(git(home, "rev-parse", "HEAD") == PIN and not git(home, "status", "--porcelain"),
          "use the pinned, clean Crust checkout")
    for name, want in ELFS.items():
        check(digest((elf_dir / name).read_bytes()) == want, name + " is not the build percolator-lean pins")
    from solders import __version__ as solders
    world = World()
    with TemporaryDirectory(prefix="percolator-crust-lifecycle-") as tmp:
        if a.mutants:
            results = {}
            for label, name, old, new in [("life", "unmodified", "", "")] + MUTANTS:
                text = (HERE / MODELS[label]).read_text(encoding="utf-8")
                check(not old or text.count(old) == 1, "mutation site not unique: " + name)
                try:
                    run_checks(models(home, tmp, (label, text.replace(old, new) if old else text)),
                               Runtime(world, elf_dir), 100)
                    results[name] = "accepted"
                except ValueError as e:
                    results[name] = "refused: " + str(e)[:140]
                except Exception as e:  # the edited rule trapped where the program did not
                    if type(e).__name__ != "CrustTrap":
                        raise
                    results[name] = "refused: Crust trap, " + str(e)
            good = all(v.startswith("refused") != (k == "unmodified") for k, v in results.items())
            print(json.dumps({"mutants": len(MUTANTS), "all_refused": good, "results": results}, indent=2))
            sys.exit(0 if good else 1)
        runtime = Runtime(world, elf_dir)
        cases, counts, rand, t = run_checks(models(home, tmp), runtime, a.rounds)
    print(json.dumps({
        "schema": "crust/protocol-replay/v1",
        "protocol": "Percolator vault withdrawals",
        "instructions": {"request": "Op 5", "cancel": "Op 6", "settle": "Op 9"},
        "reference": REFERENCE,
        "crust": {"commit": PIN, "sources": {n: digest((HERE / n).read_bytes()) for n in sorted(MODELS.values())}},
        "binary": [{"file": n, "bytes": (elf_dir / n).stat().st_size, "sha256": d, "matches_upstream_pin": True}
                   for n, d in ELFS.items()],
        "runtimes": [{"runtime": f"LiteSVM (solders {solders})", "passed": True, "executions": runtime.runs,
                      "cases": cases, "failure_cases": counts, "random": rand,
                      "outcomes": dict(sorted(t.codes.items())),
                      "compared_after_success": {"accounts": t.accounts, "data_bytes": t.bytes},
                      "max_compute_units": {"request": runtime.units[5], "cancel": runtime.units[6],
                                            "settle": runtime.units[9]}}],
        "known_differences": t.differences,
        "execution": {
            "real": ["the Percolator vault and Core programs, compiled by their own toolchain",
                     "NAV, read by the program from the portfolio account", "the payout CPI into Core",
                     "the SPL Token transfer", "PDA derivation and signing", "the clock sysvar",
                     "transaction rollback"],
            "seeded": ["the vault, receipt, portfolio, dex, mint and token accounts are written directly",
                       "changes in the vault's value between steps are written directly"],
            "mocked": []},
        "not_covered": ["a vault with open positions: market prices, spot alignment and the initial-margin exit gate",
                        "Token-2022", "vault creation, deposits and the owner-signed withdrawal (Ops 0 to 3)"],
        "not_claimed": ["a Crust-compiled Percolator program: Crust supplies the rules, not the binary",
                        "a proof of the compiled programs", "a deployment", "a security audit"],
    }, indent=2))


if __name__ == "__main__":
    main()
