#!/usr/bin/env python3
"""Writes src/RefreshFx.antt: fixtures for Core op 10 RefreshLeg. Accounts are laid out with Python
struct at the percolator-lean Layout.lean offsets; the expected post-state bytes are computed HERE by
following TradeAndLiqOps.lean `handleRefreshLeg` and Kernels.lean (settleAndRefreshLeg,
settleFirewallLoss, creditMarketFromLoser, realizeWinnerPnl, syncLegMargins, freeLegIfEmpty) step by
step in sequential (mutating) form, independently of the AnTT final-values model."""
import struct, os
HERE = os.path.dirname(os.path.abspath(__file__))
M64 = 2**64 - 1
def u8(b, o, v): b[o] = v
def u16(b, o, v): struct.pack_into("<H", b, o, v)
def u32(b, o, v): struct.pack_into("<I", b, o, v)
def u64(b, o, v): struct.pack_into("<Q", b, o, v)
def g8(b, o): return b[o]
def g16(b, o): return struct.unpack_from("<H", b, o)[0]
def g64(b, o): return struct.unpack_from("<Q", b, o)[0]
def key(b, o, k): b[o:o+32] = int(k).to_bytes(32, "little")
class Fail(Exception): pass
def chk_add(a, b):
    if a + b > M64: raise Fail("ovf")
    return a + b
def chk_sub(a, b):
    if b > a: raise Fail("ovf")
    return a - b
def muldiv(a, b, d):
    if d == 0: raise Fail("div0")
    if a == 0 or b == 0: return 0
    q = a * b // d
    if q > M64: raise Fail("ovf")
    return q
def muldivceil(a, b, d):
    if d == 0: raise Fail("div0")
    if a == 0 or b == 0: return 0
    q = muldiv(a, b, d)
    return q if (a * b) % d == 0 else chk_add(q, 1)
def mulhi(a, b): return (a * b) >> 64
def muldivsat(a, b, d): return M64 if mulhi(a, b) >= d else muldiv(a, b, d)
def muldivceilsat(a, b, d):
    if mulhi(a, b) >= d: return M64
    q = muldiv(a, b, d)
    if q == M64: return M64
    return q if (a * b) % d == 0 else q + 1
POS, KS, BPS = 1_000_000, 10_000, 10_000
def effqty(rawB, oi, raw):
    if raw == 0: return 0
    if oi >= raw: return rawB
    return muldivceil(rawB, oi, raw)
def adldust(eff, oi, raw): return 0 if (raw == 0 or oi >= raw or eff == 0) else (eff - 1) // 2_000_000 + 1
def mreq(eff, mark, bps): return 0 if eff == 0 else muldivceil(muldivceil(eff, mark, POS), bps, BPS)
def marg(eff, oi, raw, mark, bps, floor):
    if eff == 0: return 0
    r = chk_add(mreq(eff, mark, bps), adldust(eff, oi, raw))
    return floor if r < floor else r

D, M, F, CORE = 10, 11, 12, 102
LB = 144
def mk_dex(C, I, R):
    b = bytearray(136); u32(b, 0, 0x58454450); u64(b, 88, C + I + R); u64(b, 96, C); u64(b, 104, I); u64(b, 112, R); return b
def mk_mkt(st, mfb, mark, lastO, imb, mmb, rp, ins, tp, oiL, rawL, kL, minMm, fronted):
    b = bytearray(464); u32(b, 0, 0x50544B4D); u8(b, 4, st); u16(b, 6, mfb); u64(b, 8, 77); key(b, 16, D)
    u64(b, 80, mark); u64(b, 88, lastO); u64(b, 128, imb); u64(b, 136, mmb); u64(b, 176, rp); u64(b, 184, ins); u64(b, 192, tp)
    u64(b, 208, oiL); u64(b, 224, rawL); u64(b, 256, kL); u64(b, 296, minMm); u64(b, 360, fronted); return b
def mk_pfl(tl, cap, tmm, tim, rawB, entry, pos, cmm, cim, lock):
    b = bytearray(976); u32(b, 0, 0x4F4C4650); u64(b, 16, tl); key(b, 24, D); key(b, 56, 13); u64(b, 88, cap); u64(b, 96, tmm); u64(b, 104, tim)
    u8(b, LB, 1); u8(b, LB + 1, 1); u64(b, LB + 8, 77); key(b, LB + 16, M); u64(b, LB + 48, rawB); u64(b, LB + 56, entry)
    u64(b, LB + 64, pos); u64(b, LB + 72, cmm); u64(b, LB + 80, cim); u64(b, LB + 96, lock); return b

def refresh(d, m, f, slot):
    """sequential port of handleRefreshLeg optFlag 0 (leg slot 0)"""
    lp = LB
    side, rawB = g8(f, lp + 1), g64(f, lp + 48)
    pos = g64(f, lp + 64)
    if side != 0 and rawB > 0:
        kSide = g64(m, 256 if side == 1 else 264); entry = g64(f, lp + 56)
        if kSide > entry:
            raw_gain = muldivsat(rawB, kSide - entry, POS * KS)
            cur = g64(m, 192); room = min(M64 - pos, M64 - cur)
            gain = raw_gain if raw_gain < room else room
            u64(m, 192, cur + gain); pos = pos + gain
        elif entry > kSide:
            loss = muldivceilsat(rawB, entry - kSide, POS * KS)
            burned = loss if loss < pos else pos; pos1 = pos - burned
            if burned > 0: u64(m, 192, chk_sub(g64(m, 192), burned))
            rem1 = loss - burned; fc = g64(f, 88); fd = rem1 if rem1 < fc else fc
            if fd > 0: u64(f, 88, fc - fd)
            rem2 = rem1 - fd; ll = g64(f, lp + 96); ld = rem2 if rem2 < ll else ll
            if ld > 0: u64(f, lp + 96, ll - ld); u64(f, 16, chk_sub(g64(f, 16), ld))
            if rem2 - ld > 0: raise Fail("insufficientMargin")
            cd = fd + ld
            if cd > 0:
                u64(d, 96, chk_sub(g64(d, 96), cd))
                fr = g64(m, 360); repay = cd if cd < fr else fr
                if repay > 0:
                    u64(m, 360, fr - repay); u64(m, 184, chk_add(g64(m, 184), repay)); u64(d, 104, chk_add(g64(d, 104), repay))
                    u64(m, 448, (g64(m, 448) + repay) & M64)
                toR = cd - repay
                if toR > 0: u64(m, 176, chk_add(g64(m, 176), toR)); u64(d, 112, chk_add(g64(d, 112), toR))
            pos = pos1
        u64(f, lp + 56, kSide)
    # realizeWinnerPnl
    if pos != 0 and g8(m, 4) == 0:
        rp, tp = g64(m, 176), g64(m, 192)
        if rp >= tp and tp > 0:
            u64(m, 176, chk_sub(rp, pos)); u64(d, 112, chk_sub(g64(d, 112), pos)); u64(f, 88, chk_add(g64(f, 88), pos))
            u64(d, 96, chk_add(g64(d, 96), pos)); u64(m, 192, chk_sub(tp, pos)); pos = 0
        else:
            mfb = g16(m, 6)
            if mfb > 0 and tp > 0:
                ins, fr = g64(m, 184), g64(m, 360)
                nav = M64 if ins > M64 - fr else ins + fr
                capIns = nav if mfb == BPS else muldiv(nav, mfb, BPS)
                avail = (min(capIns - fr, ins) if capIns - fr < ins else ins) if capIns > fr else 0
                avail = (capIns - fr if capIns - fr < ins else ins) if capIns > fr else 0
                tot = chk_add(rp, avail)
                if tot >= tp and pos <= tp:
                    fromR = pos if pos < rp else rp; fromI = pos - fromR
                    if fromR > 0: u64(m, 176, rp - fromR); u64(d, 112, chk_sub(g64(d, 112), fromR))
                    if fromI > 0:
                        u64(m, 184, chk_sub(ins, fromI)); u64(d, 104, chk_sub(g64(d, 104), fromI))
                        u64(m, 360, chk_add(fr, fromI)); u64(m, 440, (g64(m, 440) + fromI) & M64)
                    u64(f, 88, chk_add(g64(f, 88), pos)); u64(d, 96, chk_add(g64(d, 96), pos)); u64(m, 192, chk_sub(tp, pos)); pos = 0
    u64(f, lp + 64, pos)
    # syncLegMargins
    oldMm, oldIm = g64(f, lp + 72), g64(f, lp + 80)
    act = side != 0 and rawB > 0; isLong = side == 1
    oi, raw = g64(m, 208 if isLong else 216), g64(m, 224 if isLong else 232)
    eff = effqty(rawB, oi, raw) if act else 0
    mark, minMm = g64(m, 80), g64(m, 296)
    nmm0 = marg(eff, oi, raw, mark, g64(m, 136), minMm); nim0 = marg(eff, oi, raw, mark, g64(m, 128), minMm)
    nmm = minMm if act and nmm0 < minMm else nmm0; nim = minMm if act and nim0 < minMm else nim0
    tmm, tim = g64(f, 96), g64(f, 104)
    u64(f, 96, chk_add(tmm - oldMm if tmm >= oldMm else 0, nmm)); u64(f, 104, chk_add(tim - oldIm if tim >= oldIm else 0, nim))
    u64(f, lp + 72, nmm); u64(f, lp + 80, nim); u64(f, lp + 88, slot); u8(f, lp + 2, 0); u8(f, lp + 3, 1 if g64(m, 88) == slot else 0)
    old = g64(f, lp + 96)
    if old > nmm:
        rel = old - nmm; u64(f, lp + 96, nmm); u64(f, 16, chk_sub(g64(f, 16), rel)); u64(f, 88, chk_add(g64(f, 88), rel))
    elif nmm > old:
        need = nmm - old; fc = g64(f, 88); top = need if need < fc else fc
        if top > 0: u64(f, 88, fc - top); u64(f, 16, chk_add(g64(f, 16), top)); u64(f, lp + 96, old + top)
    # freeLegIfEmpty
    if g8(f, lp) != 0 and g8(f, lp + 1) == 0 and g64(f, lp + 48) == 0 and g64(f, lp + 64) == 0 and g64(f, lp + 96) == 0:
        f[lp:lp + 104] = bytes(104)

def lit(b): return "[ " + ", ".join(str(x) for x in b) + " ]"
def acc(b): return f"record {{ lamports = 1; owner = {CORE}; executable = false; bytes = {lit(b)} }}"
out = ["""-- GENERATED by tools/gen_refresh.py: do not edit. Core op 10 RefreshLeg fixtures: accounts laid out with
-- Python struct at the Layout.lean offsets, expected post-state bytes computed by that script following
-- the Lean handler step by step (sequential writes), independently of the AnTT final-values model.
from Prim.Native.Nat use suc, zero, ℕ, ◌<◌
from native.Bool use eqb
from std.Bool use cond, false, true
from std.List use List, [], ◌∷◌
from std.Path use refl, ◌≡◌
from svm.Account use Account, Db, Ix, Res, ok, err, empty

unfoldable pub after : Res Db → ℕ → List ℕ
after (ok d) k = (d k).bytes
after (err c) k = []

abbrev pub ixR : Ix
ixR = record { prog = 102; accs = [ 10, 11, 12 ]; signers = []; writable = [ 10, 11, 12 ]; ixd = [ 10 ]; slot = 500; slot_ok = omega }

pub unfolding K = (after, perc.CoreRefresh.refreshLeg, perc.CoreRefresh.refreshV, perc.CoreRefresh.refreshVG, perc.CoreRefresh.settleV, perc.CoreRefresh.settleVG, perc.CoreRefresh.realizeV, perc.CoreRefresh.syncV, perc.CoreRefresh.syncN, perc.CoreRefresh.refreshEffects, perc.CoreRefresh.dmpChecks,
  perc.CoreRefresh.findLeg, perc.CoreRefresh.legHit, perc.CoreRefresh.mdSat, perc.CoreRefresh.mdcSat, perc.CoreRefresh.mdc, perc.CoreRefresh.mdcOk,
  perc.CoreRefresh.mdOk, perc.CoreRefresh.effQ, perc.CoreRefresh.effQOk, perc.CoreRefresh.adlDust, perc.CoreRefresh.mreq, perc.CoreRefresh.mreqOk,
  perc.CoreRefresh.marg, perc.CoreRefresh.margOk, perc.CoreRefresh.zeroLeg, svm.Account.key, svm.Account.isWritable, svm.Account.isDup, svm.Account.mem,
  svm.Account.nAccs, svm.Account.ixLen, svm.Account.fld, svm.Account.put, svm.Account.setData, svm.Account.upd, svm.Bytes.rd, svm.Bytes.wr, svm.Bytes.byte,
  svm.Account.guard, svm.Account.allOk, svm.Contract.step, svm.Contract.apply, svm.Contract.apply1, perc.Ins.Module.len, perc.Ins.Module.nonDup)
"""]
cases = {
  # long leg: k up by 2e8 on rawB 3e6 -> gain 60e6? (3e6 * 2e8 / 1e10 = 60000); realizedPool covers totalPosPnl
  "Gain": (mk_dex(1_000_000, 500_000, 200_000), mk_mkt(0, 5000, 50_000_000, 400, 1000, 500, 200_000, 500_000, 60_000, 3_000_000, 3_000_000, 1_200_000_000, 100, 0),
           mk_pfl(10_000, 900_000, 10_000, 20_000, 3_000_000, 1_000_000_000, 0, 10_000, 20_000, 10_000)),
  # long leg: k down, loss covered by free capital, fronted 1000 repaid first
  "Loss": (mk_dex(1_000_000, 500_000, 200_000), mk_mkt(0, 5000, 50_000_000, 400, 1000, 500, 200_000, 500_000, 0, 3_000_000, 3_000_000, 900_000_000, 100, 1_000),
           mk_pfl(10_000, 900_000, 10_000, 20_000, 3_000_000, 1_000_000_000, 0, 10_000, 20_000, 10_000)),
  # long leg gain with realizedPool short of totalPosPnl: realized by fronting from insurance (maxFrontBps 50%)
  "Front": (mk_dex(1_000_000, 500_000, 10_000), mk_mkt(0, 5000, 50_000_000, 400, 1000, 500, 10_000, 500_000, 0, 3_000_000, 3_000_000, 1_200_000_000, 100, 0),
           mk_pfl(10_000, 900_000, 10_000, 20_000, 3_000_000, 1_000_000_000, 0, 10_000, 20_000, 10_000)),
  # flat leg (side 0, nothing open, lock 0): refresh frees the slot
  "Free": (mk_dex(1_000_000, 500_000, 200_000), mk_mkt(0, 5000, 50_000_000, 400, 1000, 500, 200_000, 500_000, 0, 0, 0, 1_000_000_000, 100, 0),
           mk_pfl(0, 900_000, 0, 0, 0, 1_000_000_000, 0, 0, 0, 0)),
  # the settle-gain caps (satAddGain into posPnl and totalPosPnl): a raw gain of 60000 against 1000 of room on
  # BOTH (pos = totalPosPnl = u64::MAX - 1000): the gain is 1000 and both land on u64::MAX; then each cap alone
  "CapBoth": (mk_dex(1_000_000, 500_000, 200_000), mk_mkt(0, 5000, 50_000_000, 400, 1000, 500, 200_000, 500_000, M64 - 1000, 3_000_000, 3_000_000, 1_200_000_000, 100, 0),
           mk_pfl(10_000, 900_000, 10_000, 20_000, 3_000_000, 1_000_000_000, M64 - 1000, 10_000, 20_000, 10_000)),
  "CapPos": (mk_dex(1_000_000, 500_000, 200_000), mk_mkt(0, 5000, 50_000_000, 400, 1000, 500, 200_000, 500_000, M64 - 1000, 3_000_000, 3_000_000, 1_200_000_000, 100, 0),
           mk_pfl(10_000, 900_000, 10_000, 20_000, 3_000_000, 1_000_000_000, M64 - 500, 10_000, 20_000, 10_000)),
  "CapTp": (mk_dex(1_000_000, 500_000, 200_000), mk_mkt(0, 5000, 50_000_000, 400, 1000, 500, 200_000, 500_000, M64 - 1000, 3_000_000, 3_000_000, 1_200_000_000, 100, 0),
           mk_pfl(10_000, 900_000, 10_000, 20_000, 3_000_000, 1_000_000_000, 0, 10_000, 20_000, 10_000)),
}
cases["Free"][2][LB + 1] = 0
for name, (d0, m0, f0) in cases.items():
    out.append(f"abbrev pub db{name} : Db\ndb{name} k = cond (eqb k {D}) ({acc(d0)}) (cond (eqb k {M}) ({acc(m0)}) (cond (eqb k {F}) ({acc(f0)}) empty))\n")
    d, m, f = bytearray(d0), bytearray(m0), bytearray(f0)
    refresh(d, m, f, 500)
    for nm, k, b in (("dex", D, d), ("mkt", M, m), ("pfl", F, f)):
        out.append(f"pub fx-refresh-{name.lower()}-{nm} : after (perc.CoreRefresh.refreshLeg ixR db{name}) {k} ≡ {lit(b)}\nunfolding K\nfx-refresh-{name.lower()}-{nm} = refl\n")
open(os.path.join(HERE, "..", "src", "RefreshFx.antt"), "w").write("\n".join(out))
print("cases:", list(cases))
