# Rattle AMM swap fixture

An original, language-neutral fixture for **one standard constant-product A-to-B swap**, run twice from identical pre-state. It captures ordinary fee rounding, the inclusive minimum output boundary, and expected reserve changes. It is not a transaction, program reproduction, proof, or benchmark.

## Reproduce

In this directory, run `python3 -I -B verify.py` (Python 3.8+; standard library only). No packages, keys, or RPC are needed. The checked-in JSON is the fixture; the Python script is one reference consumer.

| Case | Minimum B out | Quoted B out | Paid B out | Ending A, B reserves |
|---|---:|---:|---:|---:|
| Accept at the exact minimum | 2,190 | 2,190 | 2,190 | 11,234, 17,810 |
| Refuse at one unit higher | 2,191 | 2,190 | 0 | 10,000, 20,000 |

Both cases start at A = 10,000, B = 20,000, with zero virtual reserves and a 30-bps fee. The trader offers 1,234 A. All amounts are base units. Apply the two floors separately:

1. Pricing input = floor(1,234 × 9,970 / 10,000) = 1,230.
2. Quote = floor(1,230 × 20,000 / (10,000 + 1,230)) = 2,190.
3. On acceptance, credit the full 1,234 A, not the 1,230 used for pricing, and debit 2,190 B. The product increases from 200,000,000 to 200,077,540.
4. On refusal, no transfer occurs and neither reserve changes. “Quoted out” is the arithmetic expectation, not a value returned by a refused Solana instruction.

JSON consumer notes: reset to the same pool for each case. Map A_TO_B to direction 0 if adapting to the Rattle Swap instruction. The status labels are fixture conventions, not chain error codes; in the pinned source the minimum-output guard uses InvalidArgument.

## Pinned references

Source: [RattleSolana/Rattle-Solana-Client at 3527d4f](https://github.com/RattleSolana/Rattle-Solana-Client/commit/3527d4f10bc48b5024f413d5d74911910d9c6e9a). See [the fee and quote definition](https://github.com/RattleSolana/Rattle-Solana-Client/blob/3527d4f10bc48b5024f413d5d74911910d9c6e9a/amm/RattleAMM/Math.rt#L21-L28), [the swap arithmetic and minimum guard](https://github.com/RattleSolana/Rattle-Solana-Client/blob/3527d4f10bc48b5024f413d5d74911910d9c6e9a/amm/RattleAMM/Program.rt#L211-L222), and [instruction-level reserve accounting and direction](https://github.com/RattleSolana/Rattle-Solana-Client/blob/3527d4f10bc48b5024f413d5d74911910d9c6e9a/amm/RattleAMM/Program.rt#L459-L488).

Only the standalone reference checker was run. Neither a Rattle build, a Crust build, nor a Solana runtime was used. The fixture makes no claim about their executable behavior. The accompanying upstream issue text is a draft and has not been posted.

## Crust side

In this repository, `crust/replay_amm_swap.py` runs both cases through `crust/amm_swap.crust` (interpreter and generated Python) at the pinned Crust compiler, checks them against a literal transcription of `swapStep`, and records `crust/amm-swap-model-receipt.json`. Six Crust-only extras (the other direction, the 128-bit path, both fee bounds, a zero output and the overflow order) live in `crust/amm-swap-extended-cases.json` and are not part of the shared ask. The Rattle program and a Solana runtime are still not run.
