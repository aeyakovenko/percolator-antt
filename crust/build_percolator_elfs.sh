#!/usr/bin/env bash
# Build the two reference programs replay_lifecycle.py executes, from pinned source, and require
# the exact bytes percolator-lean pins in Percolator/Verify/TypedCertifiedIndex.lean.
# Needs git and elan (https://github.com/leanprover/elan). The first build takes about an hour on 2 cores;
# with 8 GB of memory, set LEAN_NUM_THREADS=1 if a module is killed.
set -euo pipefail
commit=94ea245b6ca28b074512984b4f02ab97d70f58c2
work=${1:?usage: build_percolator_elfs.sh WORK_DIR}
[ -d "$work/.git" ] || git clone https://github.com/Solizardking/percolator-lean "$work"
cd "$work"
[ "$(git rev-parse HEAD)" = "$commit" ] || git checkout --detach "$commit"
[ -z "$(git status --porcelain --untracked-files=no)" ] || { echo "error: $work has local changes" >&2; exit 1; }
lake build Percolator.PercolatorVault Percolator.Core.Dispatch
lake build lean-svm:lean-svm
svm=.lake/packages/lean-svm/.lake/build
mkdir -p build
export LEAN_PATH="$svm/lib/lean:.lake/build/lib/lean"
"$svm/bin/lean-svm" build Percolator.PercolatorVault Percolator.PercolatorVault.entrypoint -o build/percolator_vault.so --certify
"$svm/bin/lean-svm" build Percolator.Core.Dispatch Percolator.Core.entrypoint -o build/percolator.so --certify
sha256sum -c <<'SUMS'
abffc0196a2bdc86a626a7eb5907c8e02cafad9fe3747482a328303d870ec4e2  build/percolator_vault.so
a79323f143268571169ff496118d9e8149e0eb942297a40779e5280d0d947e26  build/percolator.so
SUMS
echo "ELF directory: $PWD/build"
