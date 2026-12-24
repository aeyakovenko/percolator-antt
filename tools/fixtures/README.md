# ABI fixture provenance

`src/Abi.antt` is a generated fixture file: 44 named `fx-*` fixture declarations that run the AnTT
models on instructions built by the percolator TypeScript client, against accounts
laid out at the percolator-lean offsets, with expected post-state bytes computed by
the generator.

- **Generator:** `tools/gen_abi.py`
- **Input:** `tools/ts_ix.json` (from `tools/ts_ix.ts`)
- **Regenerate:** `python3 tools/gen_abi.py`
- **Read-only check:** `python3 tools/gen_abi.py --check` — regenerates the expected
  content in memory, prints SHA-256 digests of expected vs on-disk, flags stale or
  missing fixtures, and never writes. Exit codes: 0 match / 1 stale-or-missing / 2 error.
- **Digests:** `SHA256SUMS` in this directory (repo-root-relative paths;
  verify with `sha256sum -c tools/fixtures/SHA256SUMS` from the repo root).
- **Full manifest:** `MANIFEST.txt` in this directory.

**CI.** The three read-only checks above run on every pull request and every
push to `main` via `.github/workflows/fixture-check.yml`, which calls the local
composite action `.github/actions/fixture-check` (`tools/gen_abi.py --check`,
`tools/check_op9_fixture.py --check`, `sha256sum -c tools/fixtures/SHA256SUMS`).
CI never regenerates fixtures: regeneration (`python3 tools/gen_abi.py`) is a
local, deliberate act, and a fixture change must be committed together with its
updated digests.

**What the fixtures do and do not prove.** The expected bytes are computed by
Python code that re-follows the Lean handler code — they are not compiled-Lean
output. A passing fixture shows the AnTT model and the Python re-implementation
agree on that input: model/output agreement only, and no claim about deployed
bytecode. See `MANIFEST.txt` for the toolchain pin and its re-pin evidence.
