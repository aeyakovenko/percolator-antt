# Proposal: shared exact-minimum swap fixture for Rattle AMM

Would a small JSON fixture for the standard-pool Swap be useful in your AMM verification suite? I'd like to use the same case on the Crust side so both implementations can compare results without agreeing on a test language or harness.

At [3527d4f](https://github.com/RattleSolana/Rattle-Solana-Client/commit/3527d4f10bc48b5024f413d5d74911910d9c6e9a), the case starts with 10,000 A and 20,000 B, no virtual reserves, a 30-bps fee, and 1,234 A in. Pricing uses 1,230 A and quotes 2,190 B. With the minimum set to 2,190, the swap should pay 2,190 B and finish at 11,234 A and 17,810 B. With the minimum set to 2,191, the same swap should refuse and leave both reserves unchanged.

The approach mirrors the shared fixtures we use for Percolator, where one recorded case is replayed by both the AnTT model and a Crust port ([aeyakovenko/percolator-antt#9](https://github.com/aeyakovenko/percolator-antt/pull/9)).

I’ve checked those expectations with a standalone integer reference. I haven’t replayed the fixture through either compiled program. Would `amm/verification/` be the right place for the JSON fixture, or is there an existing test runner you’d prefer it to target?
