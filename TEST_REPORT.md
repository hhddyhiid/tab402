# Tab402 test report

Generated 2026-11-29 from `forge test` (solc 0.8.24, `evm_version = shanghai`, optimizer on, via-ir).

**44 tests passed, 0 failed** — 41 unit, boundary, permission and fuzz tests, plus 3 integration tests that fork the live QDay Aevum testnet state (chain 44005).

## Unit, boundary and fuzz suite — `contracts/test/SpendTab.t.sol`

| test | result | gas |
|---|---|---|
| `testAgentCanRevokeItself` | pass | 146,027 |
| `testChargeHappyPath` | pass | 273,233 |
| `testChargeReplayReverts` | pass | 263,066 |
| `testChargeWithExpiredDeadlineReverts` | pass | 167,985 |
| `testChargeWithWrongSignerReverts` | pass | 174,711 |
| `testChargeZeroAmountAndZeroPayeeRevert` | pass | 177,639 |
| `testChildCannotBeBroaderThanParent` | pass | 167,114 |
| `testChildSharesParentWindowBudget` | pass | 445,874 |
| `testChildSpendDebitsParent` | pass | 437,460 |
| `testDeepDescendantBlockedByRevokedAncestor` | pass | 573,531 |
| `testDelegationRequiresFlag` | pass | 163,534 |
| `testDepositMovesFunds` | pass | 69,612 |
| `testDepositZeroReverts` | pass | 11,409 |
| `testDepthLimit` | pass | 865,084 |
| `testFactoryDeterministicAddress` | pass | 2,030,030 |
| `testFactoryRejectsDoubleCreateAndForeignOwner` | pass | 1,994,921 |
| `testInsufficientTabBalance` | pass | 240,198 |
| `testOnlyParentKeyMayOpenChild` | pass | 162,183 |
| `testOpenRootOnlyOwner` | pass | 15,047 |
| `testOpenSessionRejectsBadPolicies` | pass | 32,921 |
| `testPayeeAllowlist` | pass | 330,169 |
| `testPerChargeCap` | pass | 177,339 |
| `testPreviewAgreesWithChargeForEveryLimit` | pass | 339,260 |
| `testPreviewCodes` | pass | 211,195 |
| `testPreviewWindowAndExpiry` | pass | 309,190 |
| `testRemaining` | pass | 261,851 |
| `testRemainingOfChildIsMinOfChain` | pass | 386,736 |
| `testRevokedSessionBlocksCharges` | pass | 159,840 |
| `testRevokingParentKillsDirectChildren` | pass | 294,829 |
| `testSessionCountAndView` | pass | 166,315 |
| `testSessionExpiry` | pass | 175,678 |
| `testSignatureDoesNotTransferToAnotherPayee` | pass | 176,676 |
| `testThirdPartyCannotRevoke` | pass | 159,864 |
| `testTotalCap` | pass | 401,470 |
| `testUnknownSessionReverts` | pass | 25,238 |
| `testWindowCapAndRollover` | pass | 368,625 |
| `testWithdrawMoreThanBalanceReverts` | pass | 23,201 |
| `testWithdrawOnlyOwner` | pass | 41,766 |

Fuzz tests run 256 cases each over three invariants: accounting identity (tab balance + merchant receipts = deposit), the lifetime cap across window rollovers, and child-never-exceeds-parent budget.

## Integration suite against live Aevum state — `contracts/test/fork/AevumFork.t.sol`

| test | result | gas |
|---|---|---|
| `testForkChargeMovesRealTusd8` | pass | 326,979 |
| `testForkPolicyStillAppliesToRealToken` | pass | 239,092 |
| `testForkRealTokenShape` | pass | 29,365 |

The fork suite asserts chain id 44005, reads the real tUSD8 (6 decimals, real supply), confirms the canonical ERC-4337 v0.7 EntryPoint is deployed, funds the tab from a real tUSD8 holder inside the fork, and settles a merchant-relayed charge in real tUSD8.

Reproduce:

```bash
cd contracts
forge test                              # everything
forge test --match-path 'test/fork/*'   # live-state integration only
```
