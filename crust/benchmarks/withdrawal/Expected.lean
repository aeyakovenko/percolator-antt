import Percolator.Core.Impl.Withdraw
open Percolator.Core.Impl
/-- Reads `amount free locked im tot vault` per line; prints what Percolator's own formula answers. -/
def main (args : List String) : IO Unit := do
  for l in ← IO.FS.lines args.head! do
    match (l.splitOn " ").map (fun x => UInt64.ofNat x.toNat!) with
    | [a, f, m, i, t, v] =>
      -- op 7 refuses amount = 0 before it reaches the formula
      if a == 0 then IO.println "err 103" else
      match (withdrawComputeSpec ⟨a, f, m, i, t, v, 0, 0⟩).eval with
      | .ok (x, y, z) => IO.println s!"ok {x} {y} {z}"
      | .error e => IO.println s!"err {e}"
    | _ => throw (IO.userError l)
