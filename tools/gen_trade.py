#!/usr/bin/env python3
"""Writes src/TradeFx.antt: fixtures for Core op 11 Trade (modes 0 open, 1 close). Accounts are laid out with
Python struct at the Layout.lean offsets; the expected post-state bytes are computed HERE by following
TradeAndLiqOps.lean `handleTrade` and Kernels.lean `tradeCore` (findOrAllocLegSlot, settleAndRefreshLeg,
applyExecSpread, postAdlRawAddU64, creditTradeFee, updatePremiumEwma, creditLegRaw, requirePortfolioIm,
sideCapAndRedU64, bilateralReduceCore, debitLegRaw, freeLegIfEmpty) sequentially, independently of the model.
The shared kernels (settle, sync, freshness, ...) are the ones tools/gen_liq.py ports."""
import os, struct
HERE = os.path.dirname(os.path.abspath(__file__))
_src = open(os.path.join(HERE, "gen_liq.py")).read()
G = {"__file__": os.path.join(HERE, "gen_liq.py")}
exec(_src[:_src.index("out = [")], G)
globals().update({k: v for k, v in G.items() if not k.startswith("__")})

MAX_PRICE, MAX_MKT_NOTIONAL, MAX_RAW = 1_000_000_000_000, 100_000_000_000_000_000, 10_000_000_000_000_000
PREM_ZERO, MAX_PREM_W = 2**62, 250_000
A_, B_, OA, OB = 16, 18, 17, 19
def wsub(a, b): return (a - b) % 2**64
def wmul(a, b): return (a * b) % 2**64

def find_or_alloc(f, mid):
    e = find_leg(f, mid)
    if e < 8:
        req(gkey(f, LBf(e) + 16) == M, 110); return e
    k = next((i for i in range(8) if g8(f, LBf(i)) == 0), 8); req(k < 8, 124)
    q = LBf(k)
    u8(f, q, 1); u8(f, q + 1, 0); u64(f, q + 8, mid); key(f, q + 16, M); u64(f, q + 48, 0); u64(f, q + 56, K_ZERO)
    u64(f, q + 64, 0); u64(f, q + 72, 0); u64(f, q + 80, 0); u64(f, q + 88, 0); u64(f, q + 96, 0)
    return k

def spread(m, fA, fB, qty, ex, clamp):
    if ex == 0: return
    mark = g64(m, 80)
    if ex == mark: return
    diff = ex - mark if ex > mark else mark - ex
    if clamp:
        maxs = muldiv(mark, wsub(g64(m, 128), g64(m, 136)), BPS); req(diff <= maxs, 130)
    sp = muldivceil(qty, diff, POS)
    if sp > 0:
        payer, payee = (fA, fB) if ex > mark else (fB, fA)
        c = g64(payer, 88); req(c >= sp, 108); u64(payer, 88, c - sp); u64(payee, 88, chk_add(g64(payee, 88), sp))

def premium(m, qty, ex, mark, oiRef):
    if ex == 0 or mark == 0 or oiRef == 0: return
    if g64(m, 344) == 0: return
    diff = ex - mark if ex >= mark else mark - ex
    raw = wmul(diff, POS) // mark; cap = wmul(g64(m, 160), 100); stored = g64(m, 352)
    cur = PREM_ZERO if stored == 0 else stored
    mag = raw if raw < cap else cap
    sample = (PREM_ZERO + mag) % 2**64 if ex >= mark else wsub(PREM_ZERO, mag)
    w0 = wmul(qty, POS) // oiRef; weight = w0 if w0 < MAX_PREM_W else MAX_PREM_W
    v = (cur + wmul(sample - cur, weight) // POS) % 2**64 if sample >= cur else wsub(cur, wmul(cur - sample, weight) // POS)
    u64(m, 352, v)

def raw_add(q, oi, raw):
    if raw == 0: return q
    req(oi > 0, 115)
    if oi == raw: return q
    req(oi < raw, 103)
    r = muldiv(q, raw, oi); return q if r < q else r

def credit_leg(m, f, k, side, add, slot):
    q = LBf(k)
    if g8(f, q + 1) == 0:
        u8(f, q + 1, side); u64(f, q + 56, g64(m, 256 if side == 1 else 264)); u64(m, 288, chk_add(g64(m, 288), 1))
    u64(f, q + 48, chk_add(g64(f, q + 48), add)); sync(m, f, q, slot)

def debit_leg(m, f, k, sub, slot):
    q = LBf(k); r = g64(f, q + 48) - sub; u64(f, q + 48, r)
    if r == 0: u8(f, q + 1, 0); u64(m, 288, chk_sub(g64(m, 288), 1))
    sync(m, f, q, slot)

def free_leg(f, k):
    q = LBf(k)
    if g8(f, q) != 0 and g8(f, q + 1) == 0 and g64(f, q + 48) == 0 and g64(f, q + 64) == 0 and g64(f, q + 96) == 0: f[q:q + 104] = bytes(104)

def im(accts, f, mkts, slot):
    verify_fresh(accts, f, mkts, slot, True)
    req(chk_add(g64(f, 88), g64(f, 16)) >= g64(f, 104), 107)

def side_cap_red(oi, rM, rL, qty):
    req(qty <= oi and rL > 0 and rM > 0, 103)
    cap = (rL if rL < oi else oi) if oi == rM else min(muldiv(rL, oi, rM), oi)
    req(qty <= cap, 103)
    if oi == 0 or rM == 0: r0 = rL
    elif oi == rM: r0 = qty if qty < rL else rL
    else:
        c = muldivceil(qty, rM, oi); r1 = 1 if c == 0 else c; r0 = r1 if r1 < rL else rL
    red = rL if qty == cap else r0
    req(red > 0 and rL >= red and rM >= red, 103)
    return red

def close_cap_u64(m, f, mid, tgt):
    k = find_leg(f, mid)
    if k >= 8: return 0
    q = LBf(k)
    if g8(f, q + 1) != tgt: return 0
    rL = g64(f, q + 48)
    if rL == 0: return 0
    oi, raw = g64(m, 208 if tgt == 1 else 216), g64(m, 224 if tgt == 1 else 232)
    if oi == 0 or raw == 0: return 0
    if oi == raw: return rL if rL < oi else oi
    x = muldiv(rL, oi, raw); return x if x < oi else oi

def trade(accts, keys, mode, qty, ex, slot):
    req(ex <= MAX_PRICE, 103)
    if mode == 4:
        req(qty > 0, 103)
        m = accts[M][1]; fB, fS = accts[keys[2]][1], accts[keys[4]][1]; mid = g64(m, 8)
        cB, cS = close_cap_u64(m, fB, mid, 2), close_cap_u64(m, fS, mid, 1)
        both = min(qty, min(cB, cS))
        if both > 0: core(accts, keys, 1, both, ex, slot, keys[4], keys[2])
        rem1 = qty - both; rem2 = rem1
        if rem1 > 0:
            rS, rB = close_cap_u64(m, fS, mid, 1), close_cap_u64(m, fB, mid, 2)
            if rS > 0:
                h = min(rem1, rS); core(accts, keys, 2, h, ex, slot, keys[4], keys[2]); rem2 = rem1 - h
            elif rB > 0:
                h = min(rem1, rB); core(accts, keys, 3, h, ex, slot, keys[2], keys[4]); rem2 = rem1 - h
        if rem2 > 0: core(accts, keys, 0, rem2, ex, slot, keys[2], keys[4])
        return
    core(accts, keys, mode, qty, ex, slot, keys[2], keys[4])

def core(accts, keys, mode, qty, ex, slot, kL, kS):
    d, m, fA, fB = accts[D][1], accts[M][1], accts[kL][1], accts[kS][1]
    mkts = [M] + keys[6:]
    req(qty > 0, 103)
    st = g8(m, 4); mid = g64(m, 8)
    if mode == 0:
        req(st == 0, 101)
        last = g64(m, 88); age = slot - last if slot >= last else 0; req(age <= g64(m, 112), 106)
        kA = find_or_alloc(fA, mid); kB = find_or_alloc(fB, mid)
        sA, sB = g8(fA, LBf(kA) + 1), g8(fB, LBf(kB) + 1)
        req(sA in (0, 1), 121); req(sB in (0, 2), 121)
        settle_and_refresh(d, m, fA, LBf(kA), slot, False); settle_and_refresh(d, m, fB, LBf(kB), slot, False)
        spread(m, fA, fB, qty, ex, True)
        oiL, oiS, rL, rS = g64(m, 208), g64(m, 216), g64(m, 224), g64(m, 232)
        oiL2, oiS2 = chk_add(oiL, qty), chk_add(oiS, qty)
        req(oiL2 <= g64(m, 168) and oiS2 <= g64(m, 168), 114)
        mark = g64(m, 80); mx = oiL2 if oiL2 > oiS2 else oiS2
        req(muldivceil(mx, mark, POS) <= MAX_MKT_NOTIONAL, 114)
        aL, aS = raw_add(qty, oiL, rL), raw_add(qty, oiS, rS)
        rL2, rS2 = chk_add(rL, aL), chk_add(rS, aS)
        req(rL2 <= MAX_RAW and rS2 <= MAX_RAW and oiL2 <= rL2 and oiS2 <= rS2, 114)
        nL, nS = chk_add(g64(fA, LBf(kA) + 48), aL), chk_add(g64(fB, LBf(kB) + 48), aS)
        req(closecap(nL, oiL2, rL2) > 0 and closecap(nS, oiS2, rS2) > 0, 103)
        fee = mreq(qty, mark, g64(m, 152))
        if fee > 0:
            cL, cS = g64(fA, 88), g64(fB, 88); req(cL >= fee and cS >= fee, 108)
            u64(fA, 88, cL - fee); u64(fB, 88, cS - fee)
            t = chk_add(fee, fee); u64(d, 96, chk_sub(g64(d, 96), t)); u64(m, 304, chk_add(g64(m, 304), t)); u64(d, 120, chk_add(g64(d, 120), t))
            premium(m, qty, ex, mark, mx)
        u64(m, 208, oiL2); u64(m, 216, oiS2); u64(m, 224, rL2); u64(m, 232, rS2)
        u64(m, 240, derive_adl(oiL2, rL2)); u64(m, 248, derive_adl(oiS2, rS2))
        credit_leg(m, fA, kA, 1, aL, slot); credit_leg(m, fB, kB, 2, aS, slot)
        im(accts, fA, mkts, slot); im(accts, fB, mkts, slot)
    elif mode == 1:
        req(st in (0, 1), 101)
        kA, kB = find_leg(fA, mid), find_leg(fB, mid); req(kA < 8 and kB < 8, 125)
        req(gkey(fA, LBf(kA) + 16) == M and gkey(fB, LBf(kB) + 16) == M, 110)
        req(g8(fA, LBf(kA) + 1) == 1 and g8(fB, LBf(kB) + 1) == 2, 121)
        settle_and_refresh(d, m, fA, LBf(kA), slot, False); settle_and_refresh(d, m, fB, LBf(kB), slot, False)
        oiL, oiS, rML, rMS = g64(m, 208), g64(m, 216), g64(m, 224), g64(m, 232)
        rLL, rLS = g64(fA, LBf(kA) + 48), g64(fB, LBf(kB) + 48)
        redL, redS = side_cap_red(oiL, rML, rLL, qty), side_cap_red(oiS, rMS, rLS, qty)
        req(qty <= oiL and qty <= oiS and redL > 0 and redS > 0 and rML >= redL and rMS >= redS, 103)
        req(rLL >= redL and rLS >= redS and rML >= rLL and rMS >= rLS, 103)
        oiL2, oiS2, rML0, rMS0 = oiL - qty, oiS - qty, rML - redL, rMS - redS
        req(oiL2 <= rML0 and oiS2 <= rMS0, 103)
        # 5803a0d (#237): a residual with close cap 0 is refused when the other leg keeps raw too, and folded into
        # the reduction (auto-cleared) when the other leg closed in full
        remL, remS = rLL - redL, rLS - redS
        redL2, redS2 = redL, redS
        if remL > 0:
            capL = closecap(remL, oiL2, rML0)
            if remS > 0: req(capL > 0, 103)
            elif capL == 0: redL2 = rLL
        if remS > 0:
            capS = closecap(remS, oiS2, rMS0)
            if remL > 0: req(capS > 0, 103)
            elif capS == 0: redS2 = rLS
        redL, redS = redL2, redS2
        rML2, rMS2 = rML - redL, rMS - redS
        req(oiL2 <= rML2 and oiS2 <= rMS2, 103)
        u64(m, 208, oiL2); u64(m, 216, oiS2); u64(m, 224, rML2); u64(m, 232, rMS2)
        u64(m, 240, derive_adl(oiL2, rML2)); u64(m, 248, derive_adl(oiS2, rMS2))
        debit_leg(m, fA, kA, redL, slot); debit_leg(m, fB, kB, redS, slot)
        spread(m, fB, fA, qty, ex, False)
        mark = g64(m, 80)
        if ex != 0 and ex != mark: im(accts, fB if ex > mark else fA, mkts, slot)
        free_leg(fA, kA); free_leg(fB, kB)
    elif mode in (2, 3):
        req(st in (0, 1), 101)
        if st == 0:
            last = g64(m, 88); age = slot - last if slot >= last else 0; req(age <= g64(m, 112), 106)
        tgt = 1 if mode == 2 else 2
        oiSide, rMktSide = g64(m, 208 if mode == 2 else 216), g64(m, 224 if mode == 2 else 232)
        req(oiSide > 0 and qty <= oiSide, 103)
        kS = find_leg(fA, mid); req(kS < 8, 125)
        req(gkey(fA, LBf(kS) + 16) == M, 110); req(g8(fA, LBf(kS) + 1) == tgt, 121)
        kB = find_or_alloc(fB, mid); sB = g8(fB, LBf(kB) + 1); req(sB == 0 or sB == tgt, 121)
        settle_and_refresh(d, m, fA, LBf(kS), slot, False); settle_and_refresh(d, m, fB, LBf(kB), slot, False)
        rSell = g64(fA, LBf(kS) + 48); xf = side_cap_red(oiSide, rMktSide, rSell, qty)
        if rSell - xf > 0: req(closecap(rSell - xf, oiSide, rMktSide) > 0, 103)
        debit_leg(m, fA, kS, xf, slot)
        if mode == 2: spread(m, fB, fA, qty, ex, True)
        else: spread(m, fA, fB, qty, ex, True)
        mark = g64(m, 80); fee = mreq(qty, mark, g64(m, 152))
        if fee > 0:
            cB = g64(fB, 88); req(cB >= fee, 108); u64(fB, 88, cB - fee)
            u64(d, 96, chk_sub(g64(d, 96), fee)); u64(m, 304, chk_add(g64(m, 304), fee)); u64(d, 120, chk_add(g64(d, 120), fee))
            premium(m, qty, ex, mark, oiSide)
        credit_leg(m, fB, kB, tgt, xf, slot)
        im(accts, fB, mkts, slot)
        if ex != 0 and ex != mark:
            if (mode == 2 and ex < mark) or (mode == 3 and ex > mark): im(accts, fA, mkts, slot)
        free_leg(fA, kS)
    else:
        raise Fail(103)

def mkt(oiL, rawL, oiS, rawS, active):
    b = mk_mkt(0, 1_000_000_000, oiL, rawL, oiS, rawS, 1_000_000, active)
    u64(b, 152, 10); u64(b, 168, 1_000_000_000_000); u64(b, 344, 1); u64(b, 160, 500); return b
out = ["""-- GENERATED by tools/gen_trade.py: do not edit. Core op 11 Trade fixtures: expected post bytes computed by that
-- script following the Lean handler sequentially, independently of the AnTT model.
from Prim.Native.Nat use suc, zero, ℕ, ◌<◌
from native.Bool use eqb
from std.Bool use cond, false, true
from std.List use List, [], ◌∷◌
from std.Path use refl, ◌≡◌
from svm.Account use Account, Db, Ix, Res, ok, err, empty

pub unfolding K = (perc.LiqFx.K, perc.CoreTrade.trade, perc.CoreTrade.tradeHead, perc.CoreTrade.tradeOpen, perc.CoreTrade.tradeClose, perc.CoreTrade.tradeHand, perc.CoreTrade.handPre, perc.CoreTrade.tradeNet, perc.CoreTrade.closeCapOf, perc.CoreTrade.closeCapOfOk, perc.CoreTrade.closePre, perc.CoreTrade.openPre, perc.CoreTrade.sidesOk,
  perc.CoreTrade.spreadStep, perc.CoreTrade.spreadChecks, perc.CoreTrade.spreadEffects, perc.CoreTrade.spreadOn, perc.CoreTrade.spreadAmt,
  perc.CoreTrade.feeStep, perc.CoreTrade.feeChecks, perc.CoreTrade.feeEffects, perc.CoreTrade.premOn, perc.CoreTrade.premV, perc.CoreTrade.premEffects,
  perc.CoreTrade.rawAdd, perc.CoreTrade.rawAddOk, perc.CoreTrade.openV, perc.CoreTrade.openMkt, perc.CoreTrade.imCs,
  perc.CoreTrade.capOf, perc.CoreTrade.redOf, perc.CoreTrade.redOk, perc.CoreTrade.redClr, perc.CoreTrade.capCs, perc.CoreTrade.reduceCs, perc.CoreTrade.reduceMkt)
"""]
def pfl(owner, cap, legs): return mk_pfl(owner, cap, sum(l[6] for l in legs), sum(l[4] for l in legs), sum(l[5] for l in legs), legs)
cases = [
  # name, mode, qty, exec, A legs, B legs, market (oiL, rawL, oiS, rawS, active)
  ("OpenAtMark", 0, 1_000_000, 50_000_000, [], [], (0, 0, 0, 0, 0)),
  ("OpenSpread", 0, 1_000_000, 50_100_000, [], [], (0, 0, 0, 0, 0)),
  ("Close", 1, 3_000_000, 50_000_000, [(1, 3_000_000, 1_000_000_000, 0, 7_500_000, 15_000_000, 7_500_000, 400)],
      [(2, 3_000_000, 1_000_000_000, 0, 7_500_000, 15_000_000, 7_500_000, 400)], (3_000_000, 3_000_000, 3_000_000, 3_000_000, 2)),
  ("ClosePartWide", 1, 1_000_000, 51_000_000, [(1, 3_000_000, 1_000_000_000, 0, 7_500_000, 15_000_000, 7_500_000, 400)],
      [(2, 3_000_000, 1_000_000_000, 0, 7_500_000, 15_000_000, 7_500_000, 400)], (3_000_000, 3_000_000, 3_000_000, 3_000_000, 2)),
  # hand-off of 1.0 of A's long to B (mode 2); B pays the spread when exec > mark
  ("HandLong", 2, 1_000_000, 50_050_000, [(1, 3_000_000, 1_000_000_000, 0, 7_500_000, 15_000_000, 7_500_000, 400)], [],
      (3_000_000, 3_000_000, 3_000_000, 3_000_000, 2)),
  # hand-off of 1.0 of A's short to B (mode 3)
  ("HandShort", 3, 1_000_000, 50_000_000, [(2, 3_000_000, 1_000_000_000, 0, 7_500_000, 15_000_000, 7_500_000, 400)], [],
      (3_000_000, 3_000_000, 3_000_000, 3_000_000, 2)),
  # netted: A (buyer, short 1.0) buys 3.0 from B (seller, long 2.0): close 1.0, hand-off 1.0 of B's long, open 1.0
  ("Net", 4, 3_000_000, 50_000_000, [(2, 1_000_000, 1_000_000_000, 0, 2_500_000, 5_000_000, 2_500_000, 400)],
      [(1, 2_000_000, 1_000_000_000, 0, 5_000_000, 10_000_000, 5_000_000, 400)], (2_000_000, 2_000_000, 1_000_000, 1_000_000, 2)),
  # A REDUCING close below the mark by a portfolio above MM but below IM (capital 0.1, lock 7.5 = MM of 3.0 < IM 15):
  # A pays the spread, so A's IM is checked after the reduce (2.0 left: IM 10 > 7.6) -> refused (insufficientMargin)
  ("CloseBelowIm", 1, 1_000_000, 49_500_000, [(1, 3_000_000, 1_000_000_000, 0, 7_500_000, 15_000_000, 7_500_000, 400)],
      [(2, 3_000_000, 1_000_000_000, 0, 7_500_000, 15_000_000, 7_500_000, 400)], (3_000_000, 3_000_000, 3_000_000, 3_000_000, 2), 100_000),
  # #237 (5803a0d): long (oi 4, raw 4, leg 1) vs short (oi 4, raw 6, leg 3), qty 1: the long closes in full and the
  # short's residual 1 has close cap floor(1·3/4) = 0, so it is auto-cleared: oiShort 3, rawShort 3, the leg flat
  ("CloseAutoClear", 1, 1, 50_000_000, [(1, 1, 1_000_000_000, 0, 0, 0, 0, 400)], [(2, 3, 1_000_000_000, 0, 0, 0, 0, 400)], (4, 4, 4, 6, 2)),
  # both legs keep raw and the short's residual has close cap 0: refused (103)
  ("CloseDustRefused", 1, 1, 50_000_000, [(1, 2, 1_000_000_000, 0, 0, 0, 0, 400)], [(2, 3, 1_000_000_000, 0, 0, 0, 0, 400)], (4, 4, 4, 6, 2)),
  # the same portfolio closing ALL of the leg at the same price passes (no IM left)
  ("CloseAllBelowIm", 1, 3_000_000, 49_500_000, [(1, 3_000_000, 1_000_000_000, 0, 7_500_000, 15_000_000, 7_500_000, 400)],
      [(2, 3_000_000, 1_000_000_000, 0, 7_500_000, 15_000_000, 7_500_000, 400)], (3_000_000, 3_000_000, 3_000_000, 3_000_000, 2), 100_000),
]
for case in cases:
    (name, mode, qty, ex, la, lb, mk) = case[:7]
    capA = case[7] if len(case) > 7 else 50_000_000
    fa, fb = pfl(OA, capA, la), pfl(OB, 50_000_000, lb)
    m0 = mkt(*mk)
    cap = 100_000_000 + sum(l[6] for l in la + lb)
    dex = mk_dex(cap, 500_000, 200_000, 1_000_000)
    acc0 = {D: (CORE, dex), M: (CORE, m0), A_: (CORE, fa), B_: (CORE, fb)}
    keys = [D, M, A_, OA, B_, OB]
    data = bytearray(18); u8(data, 0, 11); u8(data, 1, mode); u64(data, 2, qty); u64(data, 10, ex)
    out.append(dblit(f"db{name}", acc0))
    out.append(ixlit(f"ix{name}", keys, [D, M, A_, B_], [OA, OB], data))
    acc1 = {k: (o, bytearray(b)) for k, (o, b) in acc0.items()}
    try:
        trade(acc1, keys, mode, qty, ex, 500)
        for k in sorted(acc1):
            if acc1[k][1] != acc0[k][1]:
                out.append(f"pub fx-trade-{name.lower()}-{k} : perc.RefreshFx.after (perc.CoreTrade.trade ix{name} db{name}) {k} ≡ {lit(acc1[k][1])}\nunfolding K\nfx-trade-{name.lower()}-{k} = refl\n")
        out.append(f"pub fx-trade-{name.lower()}-world : perc.RefreshFx.after (perc.Global.coreRun (λ i d. []) (λ c d. svm.Account.err 0) ix{name} db{name}) {A_} ≡ {lit(acc1[A_][1])}\nunfolding K perc.Global.coreRun perc.CoreAll.ownRun\nfx-trade-{name.lower()}-world = refl\n")
        print(name, "ok")
    except Fail as e:
        assert isinstance(e.code, int), e.code
        out.append(f"pub fx-trade-{name.lower()}-fails : perc.LiqFx.codeOf (perc.CoreTrade.trade ix{name} db{name}) ≡ {e.code}\nunfolding K\nfx-trade-{name.lower()}-fails = refl\n")
        print(name, "fails", e.code)
open(os.path.join(HERE, "..", "src", "TradeFx.antt"), "w").write("\n".join(out))
