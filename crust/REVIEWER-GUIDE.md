# Percolator × Crust: reviewer guide

This guide accompanies upstream draft [aeyakovenko/percolator-antt#9](https://github.com/aeyakovenko/percolator-antt/pull/9). It summarizes the evidence committed on this branch. It is a reference-model contribution, not an endorsement, audit, deployment or a claim that Crust compiles Percolator.

## Evidence inventory

| Lane | Committed receipt | Evidence class |
| --- | --- | --- |
| Vault settlement | `op9-model-receipt.json` | Executable model / recorded fixture |
| Vault pre-NAV | `op9-prenav-model-receipt.json` | Executable model / independent reference |
| Vault payout boundary | `op9-tail-model-receipt.json` | Model / mocked Core |
| Vault request and cancel | `op56-model-receipt.json` | Model / recorded fixtures |
| Insurance receipt lifecycle | `ins-receipt-model-receipt.json` | Model / recorded fixtures |
| Insurance deposit and withdraw | `ins-depwd-model-receipt.json` | Model / recorded fixtures |
| Linked Core and token boundary | `core-linked-model-receipt.json` | Model / linked fixtures |
| Vault withdrawal lifecycle | `lifecycle-replay-receipt.json` | Compiled reference programs / local LiteSVM |

The receipt verifier enumerates seven model lanes. The eighth, compiled-program receipt is separate. Do not treat a model receipt as an executable proof.

## Reviewer acceptance checklist

- Review the pinned source revision and dependency versions.
- Confirm all seven model receipts reproduce with a clean Crust checkout at the pinned revision. Review generated receipts against committed evidence.
- Independently review the separate compiled-reference result. The committed receipt reports 5,037 local instruction executions, matching accepted state transitions and atomic refusal behavior; two documented refusal-code differences mean exact error-code parity is not established.
- Record reference ELF hashes, runtime version and whether inputs are seeded, mocked or executed by compiled reference programs. Retain the existing no-wallet, no-RPC test boundary.
- The compiled replay is not part of standard CI. `.github/workflows/crust-lifecycle-replay.yml` is an opt-in lane (label a fork pull request `lifecycle-replay`) that rebuilds the pinned programs and requires the committed receipt byte for byte. Look for a passing run of it before relying on repeatability.
- No permission is needed to run Crust. The compiler at the pinned revision is under Apache License 2.0; the Crust name, websites and hosted products are not. See `LICENSING.md` in the Crust repository.

## Scope and remaining work

- Extend model coverage using synthetic fixtures for the open-position lifecycle and insurance initialization.
- Define the semantics and trusted assumptions of the first narrow Crust-native instruction proof; keep it distinct from Percolator runtime conformance.
- Publish reproducibility status and review conclusions independently of benchmark marketing.

See [crust/README.md](README.md) for the local reproduction procedure and the detailed scope limitations.
