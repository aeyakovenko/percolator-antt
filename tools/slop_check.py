#!/usr/bin/env python3
"""Anti-slop gate for TRACE promise theorems (owner's rules, 2026-12-18).

Every premise of a TRACE theorem must be one of:
  (a) a pre-state fact a user or client can check   -> none of the TRACE theorems needs one yet
  (b) the global invariant at the genesis state      -> ALLOWED_INV
  (c) a trace (reachability) premise                 -> ALLOWED_TRACE
Named trust assumptions (oracle = Pyth, keeper/user liveness, runtime = svm-antt) live IN THE MODEL
(svm-antt Trace: ForeignOk / SplSpec / signersOk / Frame), never as theorem premises.
Universally quantified data binders (`Ids`: program ids with checkable distinctness facts; `Params`:
the not-yet-ported read-only parts, any PDA classification, ANY third-party CPI callee) are parameters,
not assumptions: the theorem holds for every value. Any other premise (a
mid-run or post state, "the callee succeeds", a restated conclusion, an arbitrary record of facts)
fails the check. Exit status 1 on any violation.
"""
import re, sys, pathlib

ROOT = pathlib.Path(__file__).resolve().parent.parent
SVM = ROOT.parent / "svm-antt"
ALLOWED_DATA = [r"ℕ", r"Bool", r"Ix", r"Db", r"(svm\.Trace\.)?St", r"(perc\.Global\.)?Ids", r"(perc\.Global\.)?Params",
                # runtime parameters of a transaction run on the certified bytes (the theorem holds for every value; what is
                # trusted about them is the named runtime record below)
                r"svm\.Runtime\.Pda\.Sha", r"List ℕ", r"svm\.Runtime\.Machine\.Code", r"svm\.sBPF\.Sim\.Ctx",
                r"List ℕ → ℕ → Ix → Db → svm\.Account\.Res \(Db × ℕ × List ℕ × ℕ\)"]
# binder groups that bind data the theorem quantifies over: `(g s : St)`, `(ix : Ix)`
ALLOWED_INV = [r"(perc\.Global\.)?AllP \((perc\.Global\.)?DexCons I\.core\) g\.db", r"(perc\.Solvency\.)?Inv2 I\.core \((perc\.Global\.)?world I P\) g\.db",
               r"(perc\.Buckets\.)?Inv3 I\.core g\.db", r"(perc\.LegTrade\.)?LegW I\.core g\.db", r"(perc\.Showcase\.PnlTrace\.)?InvW I\.core g\.db",
               r"(perc\.Showcase\.DebtTrace\.)?B I\.core U g\.db r", r"(perc\.MargTrace\.)?MargW I\.core g\.db", r"(perc\.ShareSum\.)?ShareSum I g\.db"]
ALLOWED_TRACE = [r"(svm\.Trace\.)?Reach \((perc\.Global\.)?world I P\) g [ds]0?", r"(svm\.Trace\.)?Step \((perc\.Global\.)?world I P\) s s'"]
# (a) pre-state facts a user or client can check on the state before the transaction
ALLOWED_PRE = [r"liveRec I \(s\.db r\) ≡ true", r"liveVRec I \(s\.db r\) ≡ true", r"0 < \(s\.db r\)\.lamports",
               r"LpExit I P s ix", r"CollExit I P s ix", r"WinExit I P s ixC ix", r"WinClaim I P s ixC", r"WinRealize I P s ix", r"RealizeWd I P s ix ixW", r"WinFront I P s ix", r"FrontWd I P s ix ixW",   # records of pre-state facts: text pinned, fields classified below
               r"(perc\.Receipts\.)?liveRec I \(g\.db r\) ≡ true", r"(perc\.Receipts\.)?liveVRec I \(g\.db r\) ≡ true",
               r"0 < \(g\.db r\)\.lamports", r"\(g\.db r\)\.owner ≡ I\.core", r"length \(g\.db r\)\.bytes ≡ PFL_SIZE", r"length \(g\.db r\)\.bytes ≡ MKT_SIZE",
               # the LP's request transaction at its pre-state s0 (Lean: LocalTxSetup / RequestReady / Funded)
               r"ix1\.prog ≡ I\.ins", r"svm\.Bytes\.rd 1 ix1\.ixd 0 ≡ 4", r"s0\.slot ≤ ix1\.slot", r"svm\.Trace\.signersOk \(perc\.Global\.world I P\) ix1\.signers ≡ true",
               r"allOk \(perc\.Ins\.Module\.requestChecks \(perc\.Ins\.Module\.kindOf ix1 s0\.db\) ix1 s0\.db\) ≡ true",
               r"0 < \(s0\.db \(key ix1 1\)\)\.lamports", r"0 < \(s0\.db \(key ix1 0\)\)\.lamports",
               # the instant path: records of pre-state facts (text pinned, fields classified below)
               r"WdTx0 I ix s\.db", r"WdCore I P s ix"]
# named runtime trust (svm-antt runtime / SBF TCB): the compiled program, serialized input, clock, metered budget, the CPI callee law
ALLOWED_RT = [r"InsRt S1 clk1 c1 cu1 X1", r"svm\.sBPF\.MeterSim\.CallLaw call1", r"X1\.ix ≡ ix1", r"X1\.db0 ≡ s0\.db",
              r"InsRt S2 clk2 c2 cu2 X2", r"WdRt I P S2 tx2 st2 X2", r"X2\.ix ≡ ix", r"X2\.db0 ≡ s\.db"]


def source(mod):
    parts = mod.split(".")
    base = SVM if parts[0] == "svm" else ROOT
    return (base / "src" / ("/".join(parts[1:]) + ".antt")).read_text()

def signature(text, name):
    m = re.search(r"^pub " + re.escape(name) + r" :(.*?)\n(?=\S)", text, re.S | re.M)
    if not m:
        raise SystemExit(f"slop_check: {name} not found")
    return " ".join(m.group(1).split())

def split_arrows(sig):
    out, depth, cur, i = [], 0, "", 0
    while i < len(sig):
        c = sig[i]
        if c in "({[": depth += 1
        if c in ")}]": depth -= 1
        if depth == 0 and sig.startswith(" → ", i):
            out.append(cur.strip()); cur = ""; i += 3; continue
        cur += c; i += 1
    out.append(cur.strip())
    return out[:-1], out[-1]

def binders(part):
    bs = re.findall(r"\(([^():]+?) : ((?:[^()]|\([^()]*\))+)\)", part)
    rest = re.sub(r"\(([^():]+?) : ((?:[^()]|\([^()]*\))+)\)", "", part).strip()
    return bs, rest
# TEMPORARY premises (team-lead 2026-12-19): AMM-QUOTE = the LP's pinned OracleAmm quotes our reduce-only
# request (to be discharged by porting OracleAmmMatcher). Only the theorems listed may use it; each use is
# printed as TEMP so it cannot spread silently.
# (HDR-ROOM was discharged by `MargTrace.marg-trace`: `CloseAt` takes the invariant `MO`, `marg-room` gives `Room`.)
TEMP = {"AMM-QUOTE": [r"(perc\.\w+\.)?AmmQuote .*"]}
TEMP_USERS = {"AMM-QUOTE": set()}


def full(rx, s): return any(re.fullmatch(r, s) for r in rx)

bad, rows = 0, []
for line in (ROOT / "tools" / "promises.txt").read_text().splitlines():
    if not line.strip() or line.startswith("#"): continue
    scope, qual = line.split()
    if scope == "LINK":
        lm, ln = qual.rsplit(".", 1)
        signature(source(lm), ln)   # exits if the link theorem is gone
        print(f"LINK (bytes run this model, perc.Prog.InsCert) {qual}"); continue
    if scope != "TRACE":
        print(f"STEP (not a promise) {qual}"); continue
    mod, name = qual.rsplit(".", 1)
    prems, concl = split_arrows(signature(source(mod), name))
    for p in prems:
        bs, rest = binders(p)
        for names, ty in bs:
            kind = "parameter" if full(ALLOWED_DATA, ty.strip()) else "trace" if full(ALLOWED_TRACE, ty.strip()) else None
            rows.append((qual, f"∀ {names.strip()} : {ty.strip()}", kind or "NOT ALLOWED"))
            bad += kind is None
        if rest:
            kind = ("Inv at genesis" if full(ALLOWED_INV, rest) else "trace" if full(ALLOWED_TRACE, rest)
                    else "pre-state fact" if full(ALLOWED_PRE, rest) else "runtime trust" if full(ALLOWED_RT, rest) else None)
            for tag, rx in TEMP.items():
                if kind is None and full(rx, rest) and name in TEMP_USERS[tag]: kind = f"TEMP {tag}"
            rows.append((qual, rest, kind or "NOT ALLOWED"))
            bad += kind is None
for q, p, k in rows:
    print(f"{k:16} {q}: {p}")
print(f"slop_check: {bad} premise(s) outside the allow-list")

# --- self-test: premises that restate a run's success or name a mid/post state must be refused
for mutant in ["errOf ((world I P).run ix.prog ix s.db) ≡ 0", "allOk (perc.CoreOps.cwChecks (W ix s.db) s.db 184 368 104) ≡ true",
               "AllP (DexCons I.core) d.db", "liveRec I (s'.db r) ≡ true"]:
    if full(ALLOWED_INV, mutant) or full(ALLOWED_TRACE, mutant) or full(ALLOWED_PRE, mutant):
        print(f"SELFTEST FAILED  a mutant premise was accepted: {mutant}"); bad += 1

# --- the trust assumptions live in the svm-antt trace model: pin their text, so that any change to
# what a foreign program, the SPL program, a signer, a transaction or a third-party callee may do
# fails this check until it is re-audited (and re-pinned with --repin)
import hashlib
MODEL = ["World", "regPda", "signersOk", "fAuth", "zeros", "ForeignOk", "tokSafe", "isMultisig", "authBy", "SplSpec",
         "Frame", "Tx", "St", "Step", "Reach", "sigOk", "fChk", "foreignCallee", "allK"]
trace = (SVM / "src" / "Trace.antt").read_text()
def decl_text(name):
    m = re.search(r"^(?:pub |unfoldable pub |abbrev pub )(?:record |data )?" + re.escape(name) + r"\b.*?(?=\n\S)(?:\n(?:\S*" + re.escape(name) + r"\b.*?(?=\n\S)))*", trace, re.S | re.M)
    if not m: raise SystemExit(f"slop_check: model declaration {name} not found")
    return m.group(0)
pins_file = ROOT / "tools" / "model_pins.txt"
cur = {n: hashlib.sha256(decl_text(n).encode()).hexdigest()[:16] for n in MODEL}
if "--repin" in sys.argv:
    pins_file.write_text("".join(f"{n} {h}\n" for n, h in cur.items())); print("slop_check: model re-pinned")
pins = dict(l.split() for l in pins_file.read_text().splitlines() if l.strip())
changed = [n for n in MODEL if pins.get(n) != cur[n]]
for n in changed: print(f"MODEL CHANGED    svm.Trace.{n} (re-audit the trust list in COMPARISON.md, then --repin)")
bad += len(changed)

# --- pre-state fact RECORDS: pinned, so that adding a field (a new premise) fails until audited; every
# field must be classified here (the LP's own instruction / requires / accounts, or IRREDUCIBLE)
LP_FIELDS = {
  "prog": "instruction", "core9": "instruction", "tok8": "instruction", "op2": "instruction", "slot": "instruction",
  "sig": "instruction (signers are no registry PDA)", "poolPda": "pool is a PDA", "poolOfIns": "pool is the InsuranceModule's PDA",
  "ins": "the module's own requires on the LP's receipt and pool", "pay": "the module's paying requires", "pos": "payout > 0",
  "dex": "binding: the pool's Dex is a Core Dex", "mkt": "binding: the pool's market is a Core market", "link": "binding: market -> Dex",
  "auth": "binding: the market's auth is the pool", "authNz": "binding", "mint": "binding: quote mint", "vault": "binding: Dex vault key",
  "mintOwn": "mint account", "mintLen": "mint account", "mintInit": "mint account", "mintDec": "mint account",
  "vaultState": "IRREDUCIBLE: the Dex vault is not frozen (freeze authority)",
  "dstOwn": "destination", "dstLen": "destination", "dstState": "destination (IRREDUCIBLE: not frozen)", "dstMint": "destination", "dstNotVault": "destination",
  "dstRoom": "destination", "dstFunded": "destination" }
COLL_FIELDS = {
  "prog": "instruction", "op7": "instruction", "tok6": "instruction", "slot": "instruction",
  "sig": "instruction (signers are no registry PDA)", "shape": "instruction (accounts, data length, signer, writable)",
  "dex": "binding: the portfolio's Dex is a Core Dex", "pfl": "own portfolio is a Core portfolio", "link": "binding: portfolio -> Dex",
  "owner": "own portfolio records the signer as owner", "mint": "binding: quote mint", "vault": "binding: Dex vault key",
  "mintOwn": "mint account", "mintLen": "mint account", "mintInit": "mint account", "mintDec": "mint account",
  "vaultState": "IRREDUCIBLE: the Dex vault is not frozen (freeze authority)",
  "dstOwn": "destination", "dstLen": "destination", "dstState": "destination (IRREDUCIBLE: not frozen)", "dstMint": "destination",
  "dstNotVault": "destination", "dstRoom": "destination", "dstFunded": "destination",
  "pos": "instruction amount > 0", "flat": "own portfolio is flat (no open leg)", "cap": "own free capital covers the amount",
  "room": "own portfolio arithmetic", "margin": "own portfolio initial margin after the withdrawal" }
WIN_FIELDS = dict(COLL_FIELDS)
WIN_FIELDS.update({
  "cProg": "claim instruction", "cOp": "claim instruction", "cSlot": "claim instruction", "cSig": "claim instruction (signers are no registry PDA)",
  "cShape": "claim instruction (accounts, no duplicates)", "cWr": "claim instruction (writable accounts: Dex, market, portfolio)",
  "mkt": "the claim's market is a Core market", "mLink": "binding: market -> Dex", "pLink": "binding: portfolio -> Dex",
  "res": "the market is RESOLVED", "fund0": "funded account (Dex)", "fund1": "funded account (market)", "fund2": "funded account (portfolio)",
  "leg8": "own leg found on the market", "legKey": "own leg keyed to the market", "legSide": "own leg flat (side)", "legRaw": "own leg flat (raw basis)",
  "wD": "withdraw instruction: the claim's Dex", "wF": "withdraw instruction: the claim's portfolio", "wAmt": "withdraw instruction: amount = the payout",
  "wSlot": "withdraw instruction after the claim" })
for k in ("pfl", "link", "cap", "room"): WIN_FIELDS.pop(k, None)
WIN_FIELDS["pfl"] = "own portfolio is a Core portfolio"
CLAIM_FIELDS = {k: v for k, v in WIN_FIELDS.items() if k in ("cProg","cOp","cSlot","cSig","cShape","cWr","dex","mkt","pfl","mLink","pLink","res","fund0","fund1","fund2","leg8","legKey","legSide","legRaw")}
REAL_FIELDS = {
  "rProg": "refresh instruction", "rOp": "refresh instruction", "rFlag": "refresh instruction (optFlag 0)", "rSlot": "refresh instruction",
  "rSig": "refresh instruction (signers are no registry PDA)", "rShape": "refresh instruction (accounts, no duplicates)",
  "rWr": "refresh instruction (writable accounts: Dex, market, portfolio)",
  "dex": "the refresh's Dex is a Core Dex", "mkt": "the refresh's market is a Core market", "pfl": "own portfolio is a Core portfolio",
  "mLink": "binding: market -> Dex", "pLink": "binding: portfolio -> Dex", "active": "the market is ACTIVE",
  "cover": "market fact: realizedPool covers totalPosPnl (the losers have settled)",
  "fund0": "funded account (Dex)", "fund1": "funded account (market)", "fund2": "funded account (portfolio)",
  "leg8": "own leg found on the market", "legKey": "own leg keyed to the market", "legSide": "own leg closed (side)", "legRaw": "own leg closed (raw basis)",
  "legPos": "own leg has a pending gain", "lockLe": "own portfolio: the leg's lock is part of its locked margin" }
RWD_FIELDS = {k: v for k, v in WIN_FIELDS.items() if k not in CLAIM_FIELDS}
RWD_FIELDS.update({"wD": "withdraw instruction: the refresh's Dex", "wF": "withdraw instruction: the refresh's portfolio",
  "wAmt": "withdraw instruction: amount = the realized posPnl", "wSlot": "withdraw instruction after the refresh",
  "margin": "own portfolio initial margin within capital + locked margin"})
FRONT_FIELDS = {k: v for k, v in REAL_FIELDS.items() if k != "cover"}
FRONT_FIELDS.update({"short": "market fact: realizedPool short of totalPosPnl", "cover": "market fact: realizedPool + the insurance available to front covers totalPosPnl",
  "mfb0": "market parameter: fronting enabled (maxFrontBps > 0)", "mfb1": "market parameter: maxFrontBps <= 10000"})
WD0_FIELDS = {
  "prog": "instruction", "n10": "instruction (accounts)", "nd": "instruction (no duplicate accounts)", "len9": "instruction (data, no min payout)",
  "w0": "instruction (writable pool)", "w1": "instruction (writable receipt)", "s2": "instruction (owner signs)",
  "pool": "the pool account (owner, size, magic)", "binds": "instruction accounts match the pool's bindings",
  "rec": "own receipt (owner, size, magic, pool, owner binding)", "delay0": "the pool has no withdrawal delay",
  "fund": "own receipt is funded", "burn": "instruction amount: 0 < burn <= own shares", "cool": "own deposit cooldown passed" }
FIELD_CLASSES = {"WdTx0": WD0_FIELDS, "WdCore": LP_FIELDS, "LpExit": LP_FIELDS, "CollExit": COLL_FIELDS, "WinExit": WIN_FIELDS, "WinClaim": CLAIM_FIELDS, "WinRealize": REAL_FIELDS, "RealizeWd": RWD_FIELDS, "WinFront": FRONT_FIELDS, "FrontWd": RWD_FIELDS}
PREFACT_RECORDS = [("LpExitBytes", "WdTx0"), ("LpExitBytes", "WdCore"), ("Exit", "LpExit"), ("CoreExit", "CollExit"), ("Showcase/Winner", "WinExit"), ("Showcase/WinnerClaim", "WinClaim"), ("Showcase/Realize", "WinRealize"), ("Showcase/Realize", "RealizeWd"), ("Showcase/Realize", "WinFront"), ("Showcase/Realize", "FrontWd")]
for mod, name in PREFACT_RECORDS:
    t = (ROOT / "src" / (mod + ".antt")).read_text()
    m = re.search(r"^pub record " + name + r"\b.*?(?=\n\S)", t, re.S | re.M)
    for f in re.findall(r"^  pub ([\w-]+) :", m.group(0), re.M):
        cat = FIELD_CLASSES[name].get(f)
        print(f"{'LP fact' if cat else 'UNCLASSIFIED':16} perc.{mod}.{name}.{f}: {cat or '-'}")
        bad += cat is None
for mod, name in PREFACT_RECORDS:
    t = (ROOT / "src" / (mod + ".antt")).read_text()
    m = re.search(r"^pub record " + name + r"\b.*?(?=\n\S)", t, re.S | re.M)
    h = hashlib.sha256(m.group(0).encode()).hexdigest()[:16]
    key = f"perc.{mod}.{name}"
    if "--repin" in sys.argv:
        with open(pins_file, "a") as fp: fp.write(f"{key} {h}\n")
        pins[key] = h
    if pins.get(key) != h:
        print(f"PREFACTS CHANGED {key} (audit each field: a pre-state fact the user can check, or an IRREDUCIBLE one reported in COMPARISON.md; then --repin)"); bad += 1

# --- no axioms / postulates anywhere; holes are refused by `antt check` itself (no --allow-holes)
for base in (ROOT, SVM):
    for f in sorted((base / "src").rglob("*.antt")):
        for i, l in enumerate(f.read_text().splitlines(), 1):
            if re.match(r"\s*(axiom|postulate)\b", l) or re.search(r"(?<![\w-])\?[A-Za-z_]\w*", l.split("--")[0]):
                print(f"AXIOM/HOLE       {f.relative_to(base.parent)}:{i}: {l.strip()}"); bad += 1

# --- every TRACE row of COMPARISON.md names a listed TRACE theorem
listed = {l.split()[1].rsplit(".", 1)[1] for l in (ROOT / "tools" / "promises.txt").read_text().splitlines() if l.startswith("TRACE")}
for l in (ROOT / "COMPARISON.md").read_text().splitlines():
    if l.startswith("|") and "**TRACE**" in l:
        names = re.findall(r"`([\w-]+)`", l.split("|")[2])
        if not names or not all(n in listed for n in names):
            print(f"UNLISTED TRACE   COMPARISON.md row: {l[:100]}"); bad += 1
print(f"slop_check: {bad} problem(s) in total")
sys.exit(1 if bad else 0)
