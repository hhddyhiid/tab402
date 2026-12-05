# What a settlement costs as the tree gets deeper

"A child can never outspend its parent" is enforced at charge time by walking every ancestor, so the
honest question is what that walk costs. `contracts/script/GasByDepth.s.sol` builds a fresh tree at
each depth and measures one settlement at the leaf:

```
forge script script/GasByDepth.s.sol --tc GasByDepth -vv      # simulates; never broadcasts
```

Measured 2026-12-05 on `SpendTab` as committed (Solidity 0.8.24, Shanghai EVM, 6-decimal token):

| depth | what it is | gas for one settlement | overhead vs depth 1 |
|---:|---|---:|---:|
| 1 | the owner's root session | 159,443 | — |
| 2 | a sub-agent hired by the root | 186,928 | +27,485 |
| 3 | the sub-agent's own sub-agent | 211,913 | +52,470 |
| 4 | `MAX_DEPTH` — the deepest the contract allows | 236,840 | +77,397 |

Two things follow:

- **The walk is linear, not exponential.** Each extra ancestor costs about **27.5k gas** — the
  ancestor's cap checks plus its `windowSpent` / `totalSpent` writes. A branch does not multiply:
  siblings share the parent's row, so a lead with two workers pays the same per charge as one worker.
- **Depth is cheap relative to the money.** Even the deepest allowed charge is ~237k gas. On Aevum
  at a 1 gwei base fee that is 0.000237 tQDAY, against a 0.20 tUSD8 payment — under a tenth of a
  percent of the amount moved, and it is paid by the merchant's relayer, not by the agent. The
  contract caps delegation at `MAX_DEPTH = 4` so a hostile tree cannot make settlement unbounded.

The first settlement on a brand-new tab reads ~3k higher than depth 2 would suggest, because it is
the charge that first touches the facilitator's token balance; the script warms the tab with one
throwaway charge before measuring, so every row above is the steady-state cost.

Measured in the test above: 159,443 gas at depth 1 for a 0.20 tUSD8 charge with the price gate on and
one ancestor. The live charge `0x0d211445…` (session #1, 0.25 tUSD8, price gate on) used 244,854 gas,
higher because it ran against the deployed token and relayer with cold storage slots — the same order
of magnitude.
