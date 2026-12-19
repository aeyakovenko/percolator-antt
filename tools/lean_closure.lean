-- Exact elaborated dependency closure of Lean theorems, restricted to Percolator/ and LeanSVM/ declarations,
-- counted by source declaration ranges (deduplicated; auxiliary constants share their parent range).
-- Run in a BUILT percolator-lean tree (here: e37bfd9 with lean-svm 5430cfc):  lake env lean tools/lean_closure.lean
import Percolator.Verify.PromiseInsBufWithdrawCpi
import Percolator.Verify.TypedCertifiedInsuranceModule
open Lean Meta Elab Command

def depClosure (env : Environment) (root : Name) : NameSet := Id.run do
  let mut seen : NameSet := {}
  let mut todo : Array Name := #[root]
  while h : todo.size > 0 do
    let n := todo.back
    todo := todo.pop
    if seen.contains n then continue
    seen := seen.insert n
    if let some ci := env.find? n then
      for c in ci.getUsedConstantsAsSet.toList do
        if !seen.contains c then todo := todo.push c
  return seen

def report (roots : List Name) : CommandElabM Unit := do
  let env ← getEnv
  let root := roots
  let cl := roots.foldl (fun (a : NameSet) r => (depClosure env r).foldl (fun a n => a.insert n) a) {}
  let mut seenR : Std.HashSet (Name × Nat) := {}
  let mut perc : Nat := 0; let mut svm : Nat := 0; let mut nP : Nat := 0; let mut nS : Nat := 0
  for c in cl.toList do
    let some idx := env.getModuleIdxFor? c | continue
    let mod := env.header.moduleNames[idx.toNat]!
    let top := mod.getRoot
    if top != `Percolator && top != `LeanSVM then continue
    let some r ← liftCoreM (findDeclarationRanges? c) | continue
    let key := (mod, r.range.pos.line)
    if seenR.contains key then continue
    seenR := seenR.insert key
    let lines := r.range.endPos.line - r.range.pos.line + 1
    if top == `Percolator then perc := perc + lines; nP := nP + 1 else svm := svm + lines; nS := nS + 1
  let tot := perc + svm
  logInfo m!"{root} | consts {cl.size} | Percolator {perc} ({nP} decls) | LeanSVM {svm} ({nS} decls) | total {tot}"

def find (env : Environment) (s : String) : Name := Id.run do
  for (n, _) in env.constants.toList do
    if n.getRoot == `Percolator && n.toString.endsWith ("." ++ s) then return n
  return .anonymous

run_cmd do
  let env ← getEnv
  let w := find env "withdraw_cpi_settled"
  let iw := find env "instant_withdraw_cpi_settled"
  let d := find env "delayed_settlement_of_ledger"
  let c := find env "cancel_request_withdraw_close_trace"
  let cw := find env "certified_insuranceModule_withdraw_sound"
  let cr := find env "certified_insuranceModule_requestWithdraw_sound"
  for rs in [[w], [iw], [d], [c], [cw], [cr], [w, cw], [w, d, c, cw, cr], [iw, cw]] do report rs
