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

## Off-chain suites — `tests/test_server.py` and `sdk/test_client.py`

Neither needs a chain or a network beyond localhost.

| suite | tests | what it pins |
|---|---|---|
| `tests/test_server.py::QuotesTest` | 5 | an order id is bound to its resource and price; issuing a new quote never evicts a live pending or settled one; a settled answer is handed back only to the exact signature that paid |
| `tests/test_server.py::Erc1271Test` | 6 | the pre-check accepts only the ABI-padded 32-byte magic and is gas-bounded (matches OpenZeppelin `SignatureChecker`) |
| `tests/test_server.py::DeliverSettledTest` | 3 | a reverted pending transaction releases its quote; a mined one without the `Charged` event keeps it reserved; a mined one with the event delivers and replays |
| `tests/test_server.py::PaymentRequestTest` | 6 | HTTP level: an invented order id and an out-of-`uint16` session id are refused **before any RPC call**; a settled retry inside the deadline margin still delivers; a mangled signature cannot read the paid body |
| `tests/test_server.py::ClientIpTest` | 5 | behind nginx the limit key comes from `CF-Connecting-IP`, or the rightmost `X-Forwarded-For` entry, and a forged or malformed value falls back safely |
| `tests/test_server.py::RateLimitTest` | 2 | the challenge window refills, and the public-buy budget is separate from it |
| `tests/test_server.py::DemoGuardTest` | 2 | owner actions need the demo token, buying does not, and demo mode off refuses everything |
| `tests/test_server.py::VerifyReceiptTest` | 2 | a malformed hash is refused before any RPC; a full hash reaches the chain read |
| `tests/test_server.py::VerifyLogFilterTest` | 2 | only `Charged` events emitted by this tab are reported |
| `sdk/test_client.py` | 19 | the client signs exactly what the merchant verifies (tab, chain, payee, amount, order id, memo); a missing tab, a foreign tab or another chain is refused before signing; the price ceiling refuses; `discover_session` picks the newest **live** session and refuses a dead one; header lookup is case-insensitive |

```bash
python3 tests/test_server.py     # 33 passed
python3 sdk/test_client.py       # 19 passed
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
