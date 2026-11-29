# Tab402 test report

Generated 2026-11-29 from `forge test` (solc 0.8.24, `evm_version = shanghai`, optimizer on, via-ir).

**59 tests passed, 0 failed** — 56 unit, boundary, permission, audit-regression and fuzz tests, plus 3 integration tests that fork the live QDay Aevum testnet state (chain 44005).

## Unit, boundary, audit-regression and fuzz suite — `contracts/test/SpendTab.t.sol`

| test | result | gas |
|---|---|---|
| `testAgentCanRevokeItself` | pass | 146,697 |
| `testAllowlistToggle` | pass | 262,085 |
| `testChargeHappyPath` | pass | 277,594 |
| `testChargeReplayReverts` | pass | 267,126 |
| `testChargeWithExpiredDeadlineReverts` | pass | 169,141 |
| `testChargeWithWrongSignerReverts` | pass | 178,611 |
| `testChargeZeroAmountAndZeroPayeeRevert` | pass | 178,941 |
| `testContractWalletKeyCanCharge` | pass | 504,896 |
| `testContractWalletWrongSignerReverts` | pass | 417,178 |
| `testChildCannotBeBroaderThanParent` | pass | 170,933 |
| `testChildCannotOutliveParentAndParentCanRevokeChild` | pass | 285,865 |
| `testChildSharesParentWindowBudget` | pass | 452,404 |
| `testChildSpendDebitsParent` | pass | 444,225 |
| `testDeepDescendantBlockedByRevokedAncestor` | pass | 588,995 |
| `testDelegationRequiresFlag` | pass | 166,009 |
| `testDepositMovesFunds` | pass | 72,212 |
| `testDepositZeroReverts` | pass | 16,527 |
| `testDepthLimit` | pass | 723,570 |
| `testDescendantOfRevokedChainCannotDelegate` | pass | 294,880 |
| `testExpiredSessionCannotDelegate` | pass | 165,654 |
| `testFactoryDeterministicAddress` | pass | 2,506,756 |
| `testFactoryRejectsDoubleCreateAndAllowsRelayedCreate` | pass | 4,958,519 |
| `testFuzzChargeAccounting` | pass | 0 |
| `testFuzzChildNeverExceedsParentTotal` | pass | 0 |
| `testFuzzLifetimeCapHolds` | pass | 0 |
| `testInitialAllowlistIsBounded` | pass | 24,820 |
| `testInsufficientTabBalance` | pass | 244,076 |
| `testMemoIsPartOfTheSignature` | pass | 278,490 |
| `testOnlyParentKeyMayOpenChild` | pass | 163,651 |
| `testOpenRootOnlyOwner` | pass | 15,771 |
| `testOpenSessionRejectsBadPolicies` | pass | 36,220 |
| `testOpenSessionWithInitialAllowlist` | pass | 352,315 |
| `testPayeeAllowlist` | pass | 359,625 |
| `testPerChargeCap` | pass | 181,195 |
| `testPreviewAgreesWithChargeForEveryLimit` | pass | 347,255 |
| `testPreviewCodes` | pass | 243,252 |
| `testPreviewMirrorsChargeForZeroInputsAndBalance` | pass | 197,441 |
| `testPreviewWindowAndExpiry` | pass | 314,940 |
| `testRemaining` | pass | 268,615 |
| `testRemainingAfterRevocationAndClamping` | pass | 294,069 |
| `testRemainingOfChildIsMinOfChain` | pass | 394,047 |
| `testRemovingLastPayeeFailsClosed` | pass | 292,310 |
| `testRevocationCostDoesNotGrowWithSessions` | pass | 25,120,226 |
| `testRevokedSessionBlocksCharges` | pass | 163,263 |
| `testRevokedSessionCannotDelegate` | pass | 168,404 |
| `testRevokingParentBlocksDirectChildren` | pass | 333,630 |
| `testSessionCountAndView` | pass | 167,487 |
| `testSessionExpiry` | pass | 179,578 |
| `testSignatureDoesNotTransferToAnotherPayee` | pass | 180,686 |
| `testStatusView` | pass | 164,336 |
| `testThirdPartyCannotRevoke` | pass | 161,376 |
| `testTotalCap` | pass | 407,030 |
| `testUnknownSessionReverts` | pass | 25,508 |
| `testWindowCapAndRollover` | pass | 374,397 |
| `testWithdrawMoreThanBalanceReverts` | pass | 23,465 |
| `testWithdrawOnlyOwner` | pass | 41,910 |

Fuzz tests run 256 cases each over three invariants: the accounting identity (tab balance + merchant receipts = deposit), the lifetime cap across window rollovers, and child-never-exceeds-parent budget.

The audit-regression block pins the behaviour that the 2026-11-29 external review changed (see [`docs/AUDIT_REPORT.md`](docs/AUDIT_REPORT.md)): constant-cost revocation, no delegation under a revoked or expired ancestor, atomic and bounded initial allowlists, an allowlist that fails closed, `preview`/`remaining` parity with `charge`, the signed memo, depth checked at open time, `status()` naming the session that refuses a charge, and a factory that lets a relayer deploy someone's tab safely.

## Integration suite against live Aevum state — `contracts/test/fork/AevumFork.t.sol`

| test | result | gas |
|---|---|---|
| `testForkChargeMovesRealTusd8` | pass | 331,602 |
| `testForkPolicyStillAppliesToRealToken` | pass | 243,459 |
| `testForkRealTokenShape` | pass | 29,365 |

The fork suite asserts chain id 44005, reads the real tUSD8 (6 decimals, real supply), confirms the canonical ERC-4337 v0.7 EntryPoint is deployed, funds the tab from a real tUSD8 holder inside the fork, and settles a merchant-relayed charge in real tUSD8.

Reproduce:

```bash
cd contracts
forge test                              # everything
forge test --match-path 'test/fork/*'   # live-state integration only
```

## Adversarial run (not `forge test`, but part of the evidence)

`ops/adversarial_run.py` sends charges that a rogue key signed and that the contract refuses, so the
refusal is a mined transaction rather than a local check:

| attempt | contract error | gas | tx |
|---|---|---|---|
| child session signs 0.25 against a 0.10 per-charge cap | `PerChargeCapExceeded(4, 250000, 100000)` | 51,234 | `0xabd829c80f5ccebd…` |
| root session pays an address outside its allowlist | `PayeeNotAllowed(3, 0x…dEaD)` | 48,815 | `0x2b441d1266d42e77…` |
| child keeps spending after the parent is revoked | `SessionInactive(3)` | 60,472 | `0x7543490972f98d80…` |

Full log: `evidence/ADVERSARIAL_RUN.md`.
