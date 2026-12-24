-- Percolator's own withdrawal math (aeyakovenko/percolator-lean, Apache-2.0) behind the same account checks as core_withdraw.crust.
import Percolator.Core.Impl.Withdraw
namespace WithdrawBench
open LeanSVM LeanSVM.Verify Percolator Percolator.Core.Impl

def entrypoint (input : Ptr) : SolanaM Unit := do
  let n ← Input.numAccounts input
  SolanaM.require (n == 2) Err.notEnoughAccountKeys
  let book := Input.firstAccount input
  let own ← AccountView.nextCursor book
  let after ← AccountView.nextCursor own
  let dup ← rawLoadU8 own
  SolanaM.require (dup == ABI.nonDupMarker) Err.invalidAccountData
  let ixLen ← rawLoadU64 after
  let ix := after + 8
  SolanaM.require (ixLen == 16) Err.invalidInstructionData
  let tag ← rawLoadU64 ix
  SolanaM.require (tag == 2495396153584390839) Err.invalidInstructionData
  let w ← AccountView.isWritable book
  SolanaM.require w Err.invalidAccountData
  let owned ← pubkeyEq (AccountView.ownerPtr book) (ix + ixLen)
  SolanaM.require owned Err.illegalOwner
  let dlen ← AccountView.dataLen book
  SolanaM.require (dlen == 80) Err.invalidAccountData
  let magic ← AccountView.readDataU64 book 0
  SolanaM.require (magic == 16020779810598494841) Err.invalidAccountData
  let sg ← AccountView.isSigner own
  SolanaM.require sg Err.missingRequiredSignature
  let same ← pubkeyEq (AccountView.dataPtr book + 8) (AccountView.keyPtr own)
  SolanaM.require same PErr.ownerMismatch
  let amount ← rawLoadU64 (ix + 8)
  SolanaM.require (amount > 0) PErr.invalidParams
  let freeCap ← AccountView.readDataU64 book 40
  let lockedMm ← AccountView.readDataU64 book 48
  let totalIm ← AccountView.readDataU64 book 56
  let totCap ← AccountView.readDataU64 book 64
  let vaultBal ← AccountView.readDataU64 book 72
  let r : WithdrawRead := ⟨amount, freeCap, lockedMm, totalIm, totCap, vaultBal, 0, 0⟩
  let res ← (withdrawCompute r).run
  AccountView.writeDataU64 book 40 res.1
  AccountView.writeDataU64 book 64 res.2.1
  AccountView.writeDataU64 book 72 res.2.2
end WithdrawBench
