# Vault Op 9 shared fixture — provenance and Lean harness interface

`settle-positive.json` is the canonical **positive-path** fixture for
PercolatorVault Op 9, `SettleMaturedWithdrawVault`: a matured queued withdrawal
settled permissionlessly — the full pending amount (2,500 shares) is burned
exactly, the payout is the capped pro-rata amount
(`min(floor(2500·40000/50000), floor(2500·1800/2500)) = min(2000, 1800) = 1800`),
paid via the Core Op 7 CPI into the token account whose owner field is the
receipt's owner, and the queue is cleared (pending / unlock / request slot /
exit cap all zeroed). It is the shared-fixture companion to the AnTT theorem
`settle-promise` in `src/Vault/Promises.antt`.

- **Fixture:** `settle-positive.json` (format `percolator-op9-fixture/1`)
- **Checker:** `python3 tools/check_op9_fixture.py --check` — read-only, never
  writes; exit 0 agree / 1 mismatch / 2 error. It verifies the fixture's
  recorded digests, re-derives the expected post-state byte-level from the
  pre-state bytes (an independent Python following of `src/Vault/Module.antt`
  `settle`, with the cap formula of percolator-lean's `pvExitCapLimit`), and
  cross-checks the derived vault/receipt post-state bytes against the
  `fx-pv-settle-vault` / `fx-pv-settle-receipt` literals in `src/Abi.antt`
  (same scenario as `tools/gen_abi.py`'s `dbPvMatured`).
- **Digests:** `tools/fixtures/SHA256SUMS` (repo-root relative; verify with
  `sha256sum -c tools/fixtures/SHA256SUMS`).

## Correction — vault PDA bump 254 → 253 (2026-12-18)

The fixture as first published stored `pdaBump = 254` at offset 4 of the
vault account (in both the pre-state and the expected post-state bytes).
That was wrong: the PDA derived with bump 254 is **on-curve**, so
`sol_create_program_address` rejects it and a settle against such a vault
cannot make its payout CPI. The canonical bump is **253** — it derives
exactly the `vaultAuthPda` key this fixture's own instruction already
carries (bump 255 is on-curve as well). The byte is now 253 everywhere it
lives: this fixture, the independent derivation in
`tools/check_op9_fixture.py` (which follows the pre-state bytes), and the
shared `vault()` builder in `tools/gen_abi.py`, whose regeneration also
carries 253 into every PercolatorVault fixture DB and vault post-state
literal in `src/Abi.antt` (the only change there is that one byte).

How this was found: the compiled-Lean harness in percolator-lean
(`clawd/op9-settle-handler`, PR #2 there) ran this fixture two ways. With
the recorded 254 bytes, the vault/receipt post-states matched byte-for-byte
but the CPI was blocked (no committed CPI, return ≠ 0) because of the
on-curve derivation; with the stored bump patched to the canonical 253,
the same run gave full success — return 0, exactly one committed CPI
(`[7] ++ u64le(1800)`), post-states agreeing except the bump byte. The
AnTT model does not model the curve check, which is why the inconsistency
only surfaced against compiled Lean. After this correction the fixture
as recorded — no patching — is the input the harness re-runs against.
Claim ceiling unchanged: model/output agreement only, nothing about
deployed sBPF bytecode.

## Honest status — what has and has not been run

- The expected outputs are **not compiled-Lean output**. As of this package
  there is nothing to run them against on the Lean side: in
  `aeyakovenko/percolator-lean`, `Percolator/PercolatorVault.lean`'s
  `dispatch` covers ops 0–8 only — **there is no Lean executable handler for
  Op 9** (`handleSettleMaturedWithdrawVault` does not exist), and
  COMPARISON.md already records that there is no Lean theorem for Op 9. The
  AnTT `settle` model is a hand port of ingredients that do exist in Lean:
  the `PvOff`/`PvRecOff` byte layout, the `VErr` codes, `pvExitCapLimit`,
  `pvCommitExitQueue`, `accruePvReceipt`, and `pvWithdrawPayoutNat`.
- No AnTT run was made for this package either (no toolchain on the build
  host; the `refl` fixtures in `src/Abi.antt` remain the AnTT-side check, by
  the repo author's recorded `antt check` status).
- What this package therefore establishes today is three-way **model/output
  agreement** — fixture ↔ independent Python derivation ↔ the ABI fixture
  bytes — plus a fixture format ready for a Lean runner. Claim ceiling:
  model/output agreement only, nothing about deployed sBPF bytecode.

## Lean-side harness interface (for the staged runner)

A Lean runner consumes the same fixture unchanged:

1. Parse `settle-positive.json`. Build the pre-state accounts from
   `accounts_pre` (`bytes_hex`, keyed by account key; lamports/owner given).
2. Build the instruction from `instruction` (prog, `data`, account keys in
   index order with signer/writable flags) at `scenario.slot`.
3. Provide the environment: `settleNav := scenario.env.settle_nav` (40000),
   `trail := []`. Model Core as accept-all/no-change (`coreNop`).
4. Run the Op 9 handler and emit a result object with exactly the fields of
   the fixture's `expected` section: `result`, `error_code`, `burn`, `nav`,
   `live_payout`, `cap_limit`, `payout`, `accounts_post` (per-account
   `bytes_hex` + `sha256`), and the `cpi` descriptor
   (`prog`/`op`/`accs`/`signers`/`writable`/`data`).
5. Agreement = every emitted field equals the fixture's `expected`, byte-for-
   byte on account bytes. `tools/check_op9_fixture.py --check` is the
   reference for the comparison shape.

**Blocker, stated plainly (as of the original fixture package):** step 4
first required an Op 9 handler in percolator-lean — writing
`handleSettleMaturedWithdrawVault` (dispatch op 9) from the same
ingredients was the real Lean-side work this fixture exposed.

**Update (2026-12-18):** that handler now exists —
`handleSettleMaturedWithdrawVault` in Solizardking/percolator-lean
(branch `clawd/op9-settle-handler`, PR #2 there) — and this fixture has
been run against the compiled Lean harness on a Lean toolchain host (see
the bump correction note above for what that run found). The tracked
Lean-side copy of this fixture lives in that repo under `Op9Fixture/`,
digest-pinned to the `SHA256SUMS` entry here.
