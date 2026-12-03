# Tab402 test report

Generated 2026-12-04 from `forge test` and the six off-chain suites (solc 0.8.24,
`evm_version = shanghai`, optimizer on, via-ir); the committed `evidence/forge-test.log` is the 29 Nov
capture, when the suite was 79 tests.

**105 contract tests + 230 off-chain tests = 335 tests, 0 failed.**

The contract side: 105 passed — 57 unit, boundary, permission, audit-regression and fuzz tests, 19 v2
tests (fee / registry / adapter), **19 v3 tests (the on-chain price list and `tightenSession`)**, 6
invariants over a fuzzed handler plus 1 scripted test of that handler, plus 3 integration tests that
fork the live QDay Aevum testnet state (chain 44005).
The off-chain side: `tests/test_server.py` 120, `tests/test_audit.py` 11,
`tests/test_export_contract.py` 13, `tests/test_policies.py` 13, `sdk/test_client.py` 31 and
`sdk/test_merchant.py` 42 — 230 in total, none of which needs a chain or a network beyond localhost.

Every count in this file is the count `make test-py` and `make test` actually print; the repository's
numbers, the video's closing card and the DoraHacks description are the same figures.

The tree case has two proofs now: `testTwoSiblingsCannotJointlyOverdrawTheParentBudget` in Foundry,
and the same outcome as a mined status-0 transaction on chain 44005
(`evidence/SIBLING_RUN.md`, `ops/sibling_run.py`), where the refusal is
`TotalCapExceeded(<parent>, …)` while the paying sibling still holds budget of its own. The gas
figure for that Foundry test is left out rather than guessed: the capture in `evidence/forge-test.log`
predates it.

## Unit, boundary, audit-regression and fuzz suite — `contracts/test/SpendTab.t.sol`

| test | result | gas |
|---|---|---|
| `testAgentCanRevokeItself` | pass | 147,136 |
| `testAllowlistToggle` | pass | 265,496 |
| `testChargeHappyPath` | pass | 374,945 |
| `testChargeReplayReverts` | pass | 364,527 |
| `testChargeWithExpiredDeadlineReverts` | pass | 169,681 |
| `testChargeWithWrongSignerReverts` | pass | 179,170 |
| `testChargeZeroAmountAndZeroPayeeRevert` | pass | 179,816 |
| `testChildCannotBeBroaderThanParent` | pass | 171,404 |
| `testChildCannotOutliveParentAndParentCanRevokeChild` | pass | 286,732 |
| `testChildSharesParentWindowBudget` | pass | 642,905 |
| `testTwoSiblingsCannotJointlyOverdrawTheParentBudget` | pass | — (see note) |
| `testChildSpendDebitsParent` | pass | 542,219 |
| `testContractWalletKeyCanCharge` | pass | 601,856 |
| `testContractWalletWrongSignerReverts` | pass | 417,561 |
| `testDeepDescendantBlockedByRevokedAncestor` | pass | 592,624 |
| `testDelegationRequiresFlag` | pass | 166,343 |
| `testDepositMovesFunds` | pass | 72,697 |
| `testDepositZeroReverts` | pass | 16,659 |
| `testDepthLimit` | pass | 821,208 |
| `testDescendantOfRevokedChainCannotDelegate` | pass | 295,527 |
| `testExpiredSessionCannotDelegate` | pass | 165,988 |
| `testFactoryDeterministicAddress` | pass | 2,893,933 |
| `testFactoryRejectsDoubleCreateAndAllowsRelayedCreate` | pass | 5,726,512 |
| `testFuzzChargeAccounting` | pass | fuzz |
| `testFuzzChildNeverExceedsParentTotal` | pass | fuzz |
| `testFuzzLifetimeCapHolds` | pass | fuzz |
| `testInitialAllowlistIsBounded` | pass | 25,001 |
| `testInsufficientTabBalance` | pass | 246,849 |
| `testMemoIsPartOfTheSignature` | pass | 375,612 |
| `testOnlyParentKeyMayOpenChild` | pass | 163,941 |
| `testOpenRootOnlyOwner` | pass | 15,968 |
| `testOpenSessionRejectsBadPolicies` | pass | 37,166 |
| `testOpenSessionWithInitialAllowlist` | pass | 450,120 |
| `testPayeeAllowlist` | pass | 459,257 |
| `testPerChargeCap` | pass | 183,877 |
| `testPreviewAgreesWithChargeForEveryLimit` | pass | 538,743 |
| `testPreviewCodes` | pass | 247,003 |
| `testPreviewMirrorsChargeForZeroInputsAndBalance` | pass | 200,528 |
| `testPreviewWindowAndExpiry` | pass | 505,662 |
| `testRemaining` | pass | 365,884 |
| `testRemainingAfterRevocationAndClamping` | pass | 484,336 |
| `testRemainingOfChildIsMinOfChain` | pass | 491,284 |
| `testRemovingLastPayeeFailsClosed` | pass | 390,477 |
| `testRevocationCostDoesNotGrowWithSessions` | pass | 25,147,999 |
| `testRevokedSessionBlocksCharges` | pass | 166,163 |
| `testRevokedSessionCannotDelegate` | pass | 168,870 |
| `testRevokingParentBlocksDirectChildren` | pass | 339,196 |
| `testSessionCountAndView` | pass | 167,838 |
| `testSessionExpiry` | pass | 182,302 |
| `testSignatureDoesNotTransferToAnotherPayee` | pass | 181,239 |
| `testStatusView` | pass | 165,207 |
| `testThirdPartyCannotRevoke` | pass | 161,749 |
| `testTotalCap` | pass | 783,068 |
| `testUnknownSessionReverts` | pass | 25,922 |
| `testWindowCapAndRollover` | pass | 657,871 |
| `testWithdrawMoreThanBalanceReverts` | pass | 23,597 |
| `testWithdrawOnlyOwner` | pass | 42,218 |

Fuzz tests run 256 cases each over four invariants: the accounting identity (tab balance + merchant
receipts = deposit), the lifetime cap across window rollovers, child-never-exceeds-parent budget, and
(the v2 one) a fee that never exceeds the amount it is taken from.

The audit-regression block pins the behaviour that the 2026-11-29 external review changed (see
[`docs/AUDIT_REPORT.md`](docs/AUDIT_REPORT.md)): constant-cost revocation, no delegation under a
revoked or expired ancestor, atomic and bounded initial allowlists, an allowlist that fails closed,
`preview`/`remaining` parity with `charge`, the signed memo, depth checked at open time, `status()`
naming the session that refuses a charge, and a factory that lets a relayer deploy someone's tab
safely.

## v3 suite: the price list and the owner's brake — `contracts/test/Tab402V3.t.sol`

| test | what it holds |
|---|---|
| `testPayeePublishesItsOwnMenu` | the payee writes its own entry, with the timestamp and the event |
| `testOnlyThePayeeOrTheOwnerWritesAnEntry` | a stranger cannot price someone else's resource; the owner can correct a vendor |
| `testRefusesAZeroPriceOrAZeroResource` | an active entry needs a price; withdrawing one needs none |
| `testEnforcementToggleIsOwnerOnly` | only the owner turns the menu on for the tab |
| `testChargeAtThePublishedPriceSettles` | the exact published amount settles and writes the receipt |
| `testChargeAboveThePublishedPriceIsRefused` | one base unit more reverts `PriceMismatch`, nothing moves, no budget spent |
| `testChargeBelowThePublishedPriceIsRefusedToo` | underpaying is the same refusal, not a silent discount |
| `testChargeForAnUnpublishedResourceIsRefused` | the resource key must exist on the payee's menu |
| `testAWithdrawnEntryClosesTheResource` | deactivating an entry stops settlement, and `quote` agrees (13) |
| `testRepricingAppliesToTheNextChargeImmediately` | the new price settles, the old one is a mismatch |
| `testWithEnforcementOffTheTabAcceptsAnyAmount` | a tab without enforcement behaves exactly as before |
| `testTheMenuIsPerPayeeNotGlobal` | two vendors price the same resource differently; each settles its own |
| `testPaymentCannotBeMovedToAnotherResourceAtTheSamePrice` | the memo is signed, so swapping it is a bad signature |
| `testQuoteReportsThePublishedPriceAndTheSplit` | `quote` returns gross, fee, net, the published price and the flag |
| `testPreviewAndChargeNameTheSameRefusalForPrice` | `preview` (no resource), `quote` (13/14) and `charge` agree |
| `testFuzzOnlyThePublishedPriceSettles` | over random amounts, exactly one settles and every other reverts |
| `testTightenSessionNarrowsLiveCaps` | the owner can cut caps on a live session; receipts survive |
| `testTightenCanOnlyNarrow` | widening reverts `NotTightening`; zero/invalid policies and strangers refused |
| `testTightenedExpiryStopsADescendantToo` | a tightened expiry kills the sub-sessions under it, naming the ancestor |

## v2 suite: fee split, receipt and payee identity — `contracts/test/Tab402V2.t.sol`

| test | result | gas |
|---|---|---|
| `testAdapterFailsClosedWhenTheRegistryErrors` | pass | 371,019 |
| `testAdapterIsOwnerOnly` | pass | 433,236 |
| `testAdapterRefusesBurnedIdentity` | pass | 469,422 |
| `testAdapterRequiresOwnedIdentityAndMatchingWallet` | pass | 541,530 |
| `testFeeCanBeTurnedOffAndIsCapped` | pass | 34,116 |
| `testFeeChangeIsOwnerOnly` | pass | 13,768 |
| `testFeeIsChargedOnceForADelegatedCharge` | pass | 563,850 |
| `testFeeIsCountedGrossAgainstEveryBudget` | pass | 416,380 |
| `testFeeSplitPaysMerchantAndFacilitator` | pass | 415,312 |
| `testFuzzFeeNeverExceedsAmount` | pass | fuzz |
| `testPreviewChargeQuotesGrossFeeAndNet` | pass | 201,902 |
| `testPreviewChargeReportsRefusalWithoutAFee` | pass | 196,216 |
| `testReceiptIsWrittenOnChain` | pass | 412,040 |
| `testReceiptOfUnknownOrderIsEmpty` | pass | 169,434 |
| `testRegistryGateRefusesUnregisteredPayee` | pass | 741,068 |
| `testRegistryIsOwnerOnlyAndCanBeCleared` | pass | 470,474 |
| `testSetPayeeRegistryRejectsAnEOA` | pass | 17,586 |
| `testTabAcceptsAdapterAsItsPayeeRegistry` | pass | 882,302 |
| `testUnknownSessionIsCodeTwelve` | pass | 14,487 |

What these pin, in order: the 97/3 split reaching the merchant and the facilitator; the fee counting
gross against every budget; exactly one fee per settled (possibly delegated) charge; the 5% cap, the
"fee needs a facilitator" rule and owner-only setters; the fee fuzz invariant; the on-chain receipt
(`receiptOf`) and `previewCharge` (including a refusal that reports no fee); the registry gate
refusing an unregistered payee, accepting a registered one and being clearable again; the setter
rejecting an EOA registry; the ERC-8004 adapter accepting a live identity whose published wallet
matches, refusing a rotated wallet, a burned identity, an unmapped address and a reverting registry;
the adapter working as a tab's registry; and `UNKNOWN` being code 12 rather than colliding with
`NOT_REGISTERED` (11).

## Invariants — `contracts/test/SpendTabInvariant.t.sol`

A handler is given the contract as its owner and driven by the fuzzer through deposits, withdrawals,
root sessions, delegated children, charges aimed above the caps, an order replayed, revocations and
time passing, while keeping its own ledger. Six invariants are checked after every sequence
(64 runs x 64 calls each, `fail_on_revert = false`):

| invariant | assertion |
|---|---|
| `invariant_tokenBalanceMatchesLedger` | `token.balanceOf(tab) == deposited - withdrawn - settledGross` |
| `invariant_rootSpendEqualsSettledGross` | the sum over root sessions' `totalSpent` equals every settlement |
| `invariant_capsAndAncestorsHold` | `totalSpent <= totalCap`, `windowSpent <= windowCap`, and every child's `totalSpent <= parent's` |
| `invariant_revokedTreeCannotSpend` | a session at or below a revoked one keeps the `totalSpent` it had when the tree was cut |
| `invariant_everyOrderSettlesAtMostOnce` | no order id settled twice |
| `invariant_feeSplitAddsUp` | facilitator balance == fees charged; payees hold gross - fees |

`testHandlerSettlesDelegatesAndFreezes` proves the same handler reaches real settlements (a root
charge, a child charge that debits its parent, a window refusal, a revoke that cuts the tree), so the
invariants are not passing on a no-op. Mutating `_applyPolicy` to skip ancestors makes two invariants
and that test fail.

## Integration suite against live Aevum state — `contracts/test/fork/AevumFork.t.sol`

| test | result | gas |
|---|---|---|
| `testForkChargeMovesRealTusd8` | pass | 428,870 |
| `testForkPolicyStillAppliesToRealToken` | pass | 246,184 |
| `testForkRealTokenShape` | pass | 29,365 |

The fork suite asserts chain id 44005, reads the real tUSD8 (6 decimals, real supply), confirms the
canonical ERC-4337 v0.7 EntryPoint is deployed, funds the tab from a real tUSD8 holder inside the
fork, and settles a merchant-relayed charge in real tUSD8.

Reproduce:

```bash
cd contracts
forge test                              # everything (86)
forge test --no-match-path 'test/fork/*'  # unit + fuzz (83)
forge test --match-path 'test/fork/*'   # live-state integration (3)
```

## Off-chain suites — `tests/test_server.py` and `sdk/test_client.py`

Neither needs a chain or a network beyond localhost.

| suite | tests | what it pins |
|---|---|---|
| `tests/test_server.py::PaymentRequestTest` | 18 | HTTP level: an invented order id and an out-of-`uint16` session id are refused **before any RPC call**; a settled retry inside the deadline margin still delivers **with** a fresh `X-PAYMENT-REFETCH` proof and is refused **without** one; a stale proof and another key's proof are refused; a mangled signature cannot read the paid body; recovery rebuilds a lost body with the session key and rejects a one-wei receipt or a receipt paid to another payee |
| `tests/test_server.py::RedownloadResourceBindingTest` | 6 | the resource binding of a re-download: a payment for one resource cannot be read as another (with the order record, and with the store wiped and only the chain's `Charged` memo left), the resource that was paid for still recovers without a second charge, a charge whose memo names another path is not delivered, no `Charged` event means no delivery, and an unreadable log with no local record is a 503 rather than a guess |
| `tests/test_server.py::QuotesTest` | 14 | an order id is bound to its resource and price; issuing a new quote never evicts a live pending or settled one; a settled answer is handed back only to the exact signature that paid; a settled order and its body survive a merchant restart, an unused quote does not; a claim that cannot be saved is rolled back, a corrupt store is kept aside, and a write failure after a charge is reported rather than swallowed |
| `tests/test_server.py::PaidDeliveryTest` | 11 | the settlement is written before the data is read; a failed data read still hands back the receipt; a rebuild needs no local quote but still checks the payee and the price (an underpaid receipt is refused, an overpaid one for the same resource is not); a recovery cannot bind a receipt to another session or another resource |
| `tests/test_server.py::Erc1271Test` | 6 | the pre-check accepts only the ABI-padded 32-byte magic and is gas-bounded (matches OpenZeppelin `SignatureChecker`) |
| `tests/test_server.py::TabInspectTest` | 6 | the read-only tab inspector: the rules and the session tree come from chain, the owner is resolved through the factory before deployment, a token without metadata does not break the read, a non-contract address is a 404, label decoding keeps only readable text |
| `tests/test_server.py::ClientIpTest` | 5 | behind nginx the limit key comes from `CF-Connecting-IP`, or the rightmost `X-Forwarded-For` entry, and a forged or malformed value falls back safely |
| `tests/test_server.py::HeadRequestTest` | 5 | `HEAD` never settles a payment, and mirrors `GET`'s status on the page, the assets, the health check and a missing path |
| `tests/test_server.py::DeliverSettledTest` | 3 | a reverted pending transaction releases its quote; a mined one without the `Charged` event keeps it reserved; a mined one with the event delivers and replays |
| `tests/test_server.py::VerifyLogFilterTest` | 3 | only `Charged` events emitted by this tab are reported; two charges in one transaction each get their own `FeePaid` |
| `tests/test_server.py::ReceiptSplitTest` | 3 | the receipt header states the split the chain applied (fee, merchant net), a tab without a fee reports none, and the stored on-chain receipt is read back |
| `tests/test_server.py::TabEndpointTest` | 3 | a chain that cannot answer is a 503 rather than a crash; a non-address and an empty address are refused |
| `tests/test_server.py::RateLimitTest` | 2 | the challenge window refills, and the public-buy budget is separate from it |
| `tests/test_server.py::DemoGuardTest` | 2 | owner actions need the demo token, buying does not, and demo mode off refuses everything |
| `tests/test_server.py::LabPlanTest` | 9 | the policy lab's scenario selection over a recorded tree: the deepest live sub-session is asked for a healthy charge, one base unit past its cap for the per-charge refusal, an exhausted budget gets its own question, the identity question appears only when the gate is on, a quiet tab still offers the unknown-session proof, and every scenario is a valid uint128 charge on a uint16 session |
| `tests/test_server.py::PreviewAnswerTest` | 3 | one free preview: a refusal from an ancestor is named **as the ancestor** (while the signing session stays live), a refusal on the session itself is not called an ancestor, and out-of-range session ids, a zero amount, a bad payee and an amount over uint128 are refused before any chain call |
| `tests/test_server.py::LabEndpointTest` | 3 | `/api/lab` answers with the split, the block it was asked at and the mined proof link; `/api/preview` refuses malformed input with a 400 before reading the chain and answers a valid probe with the code and the named session |
| `tests/test_server.py::VerifyReceiptTest` | 2 | a malformed hash is refused before any RPC; the hash must be a full transaction hash |
| `tests/test_server.py::RefreshGuardTest` | 2 | a stale tab snapshot is rebuilt in the background, and only one rebuild runs at a time |
| `tests/test_server.py::SettledPurchaseTest` | 2 | a store that cannot be written refuses before any charge; one charge survives a failed data read and still recovers its data |
| `tests/test_server.py::BroadcastRecordingTest` | 2 | the signed transaction hash is recorded even when the send raises |
| `tests/test_server.py::TabViewConcurrencyTest` | 1 | concurrent reads of one tab share a single build |
| `sdk/test_client.py` | 28 | the client signs exactly what the merchant verifies (tab, chain, payee, amount, order id, memo); a missing tab, a foreign tab, another chain, a past or far-future deadline and a price over the local ceiling are refused before signing; `discover_session` picks the newest **live** session and refuses a dead one; header lookup is case-insensitive; `quote()` reports the split; a lost response hands back the order id and URL, a settled charge whose data never arrived is an `IncompleteDelivery` rather than a purchase, and `recover()` finishes it |
| `sdk/test_merchant.py` | 37 | the middleware over real HTTP with a fake chain: the challenge carries everything a buyer needs; the client's own SDK pays it; a settled body is re-served to the same session only with a fresh proof; another session, a stale proof and a handler error page are refused; a non-JSON body keeps its content type; the same order is settled once under two concurrent payments; **a re-download cannot unlock a second route, including one at exactly the same price**; `write()` and yields keep their order; a handler header never duplicates the middleware's own; an unknown settlement keeps the order reserved |
| `tests/test_audit.py` | 11 | the ledger is a pure function: rows sort by block, the fee joins by transaction hash, decimals never round, a missing fee row is flagged, the per-session subtotals and the totals reconcile |
| `tests/test_export_contract.py` | 13 | `/api/export` is a contract: the served schema validates a real payload, the totals are the sums, every row balances, the per-session subtotals reconcile, the CSV header and row order are the contract's, a comma in a label cannot shatter a row, an empty tab is still valid, and `/api/export/contract` answers without touching the chain |
| `tests/test_policies.py` | 13 | the session templates: a child is never wider, longer-lived or richer than its parent, the CLI names the exact field that breaks, and the six-decimal amounts round-trip |

```bash
make test-py                     # 219 passed
python3 tests/test_server.py     # 117 passed
python3 tests/test_audit.py      # 11 passed
python3 tests/test_export_contract.py  # 13 passed
python3 tests/test_policies.py   # 13 passed
python3 sdk/test_client.py       # 28 passed
python3 sdk/test_merchant.py     # 37 passed
```

## The third review round's findings, and the tests that hold them shut

| finding | fix | tests |
|---|---|---|
| A buyer who paid for resource A could re-download resource B with the same order id (fatal where two routes cost the same: the chain record was matched by amount alone) | the `Charge` memo is `keccak256(path)`, signed by the session key and emitted in `Charged`; a recovery reads it back from the chain (located through the settlement timestamp, since public RPCs cap `eth_getLogs` ranges) and refuses a mismatch with 403 | `RedownloadResourceBindingTest` (6), `test_a_re_download_cannot_unlock_a_second_route_at_the_same_price`, `test_a_re_download_without_a_memo_or_a_record_is_refused` |
| The WSGI shim reordered `write()` output ahead of every yielded chunk, and let a handler's header duplicate the middleware's own | one ordered buffer for both; one line per header name except `set-cookie` | `test_write_and_yields_keep_the_order_the_application_sent_them`, `test_a_handler_header_never_becomes_a_duplicate_of_the_middlewares_own` |
| `/api/export` had a shape but no contract | `server/audit.EXPORT_SCHEMA`, served at `/api/export/contract`, with the CSV columns, the status codes and the invariants written down | `tests/test_export_contract.py` (13) |
| Test counts drifted between README, this file, the demo script and the video card | one figure everywhere (305 = 86 + 219), and `make test-py` runs all six off-chain suites instead of two | this file, `README.md`, `docs/DEMO_SCRIPT.md` |

## Adversarial run (not `forge test`, but part of the evidence)

`ops/adversarial_run.py` sends charges that a rogue key signed and that the contract refuses, so the
refusal is a mined transaction rather than a local check:

| attempt | contract error | gas | tx |
|---|---|---|---|
| child session signs 0.25 against a 0.10 per-charge cap | `PerChargeCapExceeded(7, 250000, 100000)` | 59,034 | `0x02aec10b5e64a937…` |
| root session pays a registered agent outside its allowlist | `PayeeNotAllowed(6, 0x…bEEf)` | 56,612 | `0x78204b177b7b5a85…` |
| root session pays an address the payee registry does not know | `PayeeNotRegistered(0x…dEaD)` | 49,636 | `0xab8c8d162022bfab…` |
| child keeps spending after the parent is revoked | `SessionInactive(6)` | 68,257 | `0x73d2300f8f4f12aa…` |

Full log: `evidence/ADVERSARIAL_RUN.md`.
