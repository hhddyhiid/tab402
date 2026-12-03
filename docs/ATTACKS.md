# Attacks the tab has to survive, and where each one is answered

A spending tab is a small, hostile surface: an agent key that might be stolen, a merchant that might
lie, a merchant that might repeat itself, and a parent key that might be more ambitious than its
budget. This page is the map from each attack to the code path and the test that proves it. It is
written to be read by a judge with the repository open, and every test name below runs in
`forge test` or `python3 -m pytest`.

Nothing here is a third-party audit. It is a list of what we thought of and how we checked it.

## A. The agent key is stolen or prompt-injected

| # | Attack | What stops it | Test |
| --- | --- | --- | --- |
| A1 | The key tries to pay more than its per-charge cap | `PerChargeCapExceeded`, checked before any transfer | `testPerChargeCap` |
| A2 | It pays again and again until the window is empty | `WindowCapExceeded` against a rolling window the owner set | `testWindowCapAndRollover` |
| A3 | It keeps going across windows for ever | `TotalCapExceeded` on the lifetime budget | `testTotalCap` |
| A4 | It pays a merchant nobody approved | `PayeeNotAllowed` when the session has an allowlist | `testPayeeAllowlist` |
| A5 | It pays an address that only *looks* like a registered merchant | The registry gate resolves an identity to a wallet; an EOA cannot be a registry | `testRegistryGateRefusesUnregisteredPayee`, `testSetPayeeRegistryRejectsAnEOA` |
| A6 | It pays a merchant that was later de-registered | `PayeeNotRegistered` at charge time, and `testAdapterRefusesBurnedIdentity` for ERC-8004 | `testChargeHappyPath` (control), `testAdapterRefusesBurnedIdentity` |
| A7 | It hands the same signed charge to a second merchant, or changes the memo | The signature covers payee, amount, order id, deadline **and** memo | `testSignatureDoesNotTransferToAnotherPayee`, `testMemoIsPartOfTheSignature` |
| A8 | It replays a charge it already made | The order id is consumed on chain; a replay reverts | `testChargeReplayReverts` |
| A9 | It signs a charge with a deadline far in the future and uses it later | `ExpiredDeadline` after `deadline`; `expiresAt` ends the session as a whole | `testChargeWithExpiredDeadlineReverts`, `testSessionExpiry` |
| A10 | It signs with a key that is not the session's | `WrongSigner` | `testChargeWithWrongSignerReverts` |
| A11 | It delegates to a fresh key to escape a revocation | A revoked key cannot delegate, and neither can a descendant of a revoked one | `testRevokedSessionCannotDelegate`, `testDescendantOfRevokedChainCannotDelegate` |
| A12 | A child pays after its parent was revoked | Every charge walks the ancestor chain; `SessionInactive` names the ancestor | `testDeepDescendantBlockedByRevokedAncestor`, `testRevokingParentBlocksDirectChildren` |
| A13 | It opens a child wider than itself, then spends through the child | Child caps are checked against the parent at open and at every charge | `testChildCannotBeBroaderThanParent`, `testFuzzChildNeverExceedsParentTotal` |
| A14 | It opens a child that outlives the parent | `expiresAt` of a child may not exceed its parent's | `testChildCannotOutliveParentAndParentCanRevokeChild` |
| A15 | Two siblings each spend within their own cap but together exceed the parent | The parent's budget is debited by both; the second charge is refused and names the parent | `testTwoSiblingsCannotJointlyOverdrawTheParentBudget`, `testChildSpendDebitsParent` |
| A16 | It buries the owner in sessions to make a revocation expensive | Revocation is one flag; the cost does not grow with the tree | `testRevocationCostDoesNotGrowWithSessions` |
| A17 | The key tries owner actions (withdraw, fee, registry, revoke someone else) | `NotOwner` on every owner path | `testWithdrawOnlyOwner`, `testFeeChangeIsOwnerOnly`, `testRegistryIsOwnerOnlyAndCanBeCleared`, `testThirdPartyCannotRevoke` |
| A18 | A contract wallet (ERC-1271) is the session key and signs badly | `SignatureChecker` handles both EOA and ERC-1271; a wrong contract signer still fails | `testContractWalletKeyCanCharge`, `testContractWalletWrongSignerReverts` |

## B. The merchant is dishonest

| # | Attack | What stops it | Test |
| --- | --- | --- | --- |
| B1 | The merchant quotes a price above the session's cap | The client refuses to sign above its ceiling (the session's own per-charge cap by default) | `test_local_ceiling_refuses_before_signing`, `test_wrong_price_is_refused_by_the_ceiling`, `test_ceiling_read_error_refuses` |
| B2 | The merchant repeats a quote to get a second charge | Order ids are single-use on chain; the merchant's quote store claims one signature once | `testChargeReplayReverts`, `test_a_second_payment_with_the_same_order_settles_once`, `test_two_concurrent_payments_of_one_order_settle_once` |
| B3 | The merchant delivers the body but claims "settlement pending" to get paid twice | The client raises `SettlementUnknown` with the order id and refuses to take a fresh quote | `test_settlement_pending_is_not_a_refusal`, `test_a_lost_response_hands_back_the_order_id`, `test_an_unknown_settlement_outcome_keeps_the_order_reserved` |
| B4 | The merchant serves a settled body to a different session | The cached-body branch checks the paying session; another signer gets 403 | `test_another_session_cannot_re_download_the_body`, `test_another_session_cannot_read_a_settled_body_through_x_payment` |
| B5 | The merchant charges, then the handler fails | The receipt is re-read; the handler is re-run rather than charged again | `test_a_handler_failure_after_settlement_still_returns_the_receipt`, `test_a_handler_error_page_is_not_delivered_as_the_paid_answer` |
| B6 | The merchant's fee is read after the transfer and the read fails | The fee is computed before the send | `test_a_handler_failure_after_settlement_still_returns_the_receipt` (fee path), `tests/test_server.py` |
| B7 | The merchant keeps the paid body for a re-download by the *same* session forever | One re-download per `X-PAYMENT-REFETCH`, bound to the session key and to the resource | `test_a_settled_body_can_be_re_downloaded_with_a_fresh_key_proof`, `test_a_re_download_cannot_unlock_another_route`, `test_a_stale_re_download_proof_is_refused` |
| B8 | A relayer substitutes its own payee | The merchant relays the agent's signature; the payee in it is the merchant's, and the contract checks it | `testSignatureDoesNotTransferToAnotherPayee` |
| B9 | The buyer pays for one resource and re-downloads *another* one — the case where both cost the same, so the amount cannot tell them apart | The `Charge` memo is `keccak256(path)`: the session key signs it, the contract emits it in `Charged`, and a recovery reads it back from the chain before it answers. The local order record names the resource too, and both are checked | `test_a_payment_for_one_resource_cannot_be_redownloaded_as_another`, `test_a_payment_for_one_resource_cannot_be_redownloaded_as_another_without_a_store`, `test_a_re_download_cannot_unlock_a_second_route_at_the_same_price`, `test_a_charge_whose_memo_names_another_path_is_not_delivered`, `test_a_re_download_without_a_memo_or_a_record_is_refused` |
| B10 | An adapter that cannot read logs is used to *guess* what an order bought | With no memo and no order record there is no proof of the resource, so the recovery is refused (403) instead of matched on price | `test_a_re_download_without_a_memo_or_a_record_is_refused`, `test_an_unreadable_log_falls_back_to_the_merchants_own_record` |
| B11 | The merchant's handler writes bytes out of order, or repeats a header, to corrupt the paid answer | `write()` and yielded chunks share one ordered buffer (PEP 3333), and every header but `set-cookie` is sent exactly once | `test_write_and_yields_keep_the_order_the_application_sent_them`, `test_a_handler_header_never_becomes_a_duplicate_of_the_middlewares_own`, `test_duplicate_response_headers_and_write_are_preserved` |

## C. The contract's own arithmetic

| # | Attack | What stops it | Test |
| --- | --- | --- | --- |
| C1 | A charge of zero, or to the zero address | `ZeroAmount` / `ZeroPayee` | `testChargeZeroAmountAndZeroPayeeRevert` |
| C2 | The tab pays out more than it holds | `InsufficientTabBalance` | `testInsufficientTabBalance` |
| C3 | The fee is charged twice on a delegated charge | The fee is taken once, at settlement, and counted gross against every budget | `testFeeIsChargedOnceForADelegatedCharge`, `testFeeIsCountedGrossAgainstEveryBudget` |
| C4 | The fee is raised to 100% | `feeBps` is capped at the constructor's maximum | `testFeeCanBeTurnedOffAndIsCapped` |
| C5 | The owner withdraws the deposit while sessions are live | `balance` is the free amount; a session can only spend what is left | `testWithdrawMoreThanBalanceReverts` |
| C6 | Some sequence of the above in a random order | A fuzzed handler over the whole state machine | `testHandlerSettlesDelegatesAndFreezes`, `testFuzzChargeAccounting`, `testFuzzLifetimeCapHolds` |
| C7 | `preview` says yes and `charge` says no (or the reverse) | A differential test asks both for every limit | `testPreviewAgreesWithChargeForEveryLimit` |

## D. The price list (v3: the merchant is not trusted with the price either)

| # | Attack | What stops it | Test |
| --- | --- | --- | --- |
| D1 | The merchant quotes 0.30 and settles 0.35 | The contract compares `amount` with `priceOf(payee, memo)` and reverts `PriceMismatch` | `Tab402V3Test.testChargeAboveThePublishedPriceIsRefused`, `testChargeBelowThePublishedPriceIsRefusedToo` |
| D2 | The merchant charges for a resource it never published | `ResourceNotPriced` before any budget is touched | `testChargeForAnUnpublishedResourceIsRefused` |
| D3 | It withdraws an entry, then charges the old price | A deactivated entry stops settling; `quote` answers 13 | `testAWithdrawnEntryClosesTheResource` |
| D4 | It reprices between the quote and the settlement | The old amount is now a mismatch; the buyer's client checks `priceOf` before it signs | `testRepricingAppliesToTheNextChargeImmediately`, `sdk/test_client.py::MenuTest` |
| D5 | It moves a payment for resource A to resource B at the same price | The resource key is the signed `memo`, and it must be on the menu | `testPaymentCannotBeMovedToAnotherResourceAtTheSamePrice` |
| D6 | A vendor understates its price to look cheap and charges more later | Only the payee (or the tab's owner) writes the entry, and a charge settles only at it | `testOnlyThePayeeOrTheOwnerWritesAnEntry` |
| D7 | The operator's own server drifts from the chain's menu | `/api/menu` marks `matches`, and the challenge answers `503` instead of taking an order | `tests/test_server.py::MenuTest.test_a_price_that_does_not_match_the_chain_is_never_quoted`, `sdk/test_merchant.py::MenuTest.test_an_unpublished_route_is_not_sold` |
| D8 | The owner wants to slow a live agent without revoking it | `tightenSession` can only narrow caps or expiry | `testTightenSessionNarrowsLiveCaps`, `testTightenCanOnlyNarrow` |

## D. What this list does not cover

- **The chain itself.** Aevum testnet is the venue; reorgs deeper than the RPC's finality are out of
  scope, and so is a compromised RPC.
- **The merchant's own key.** A merchant that signs a false receipt with its key is a merchant
  problem; the tab's receipt (`receiptOf`) is the on-chain record to compare against.
- **The session key's stored location.** How an agent keeps its key is the integrator's problem; the
  design assumes it may leak, and bounds the damage.
- **A malicious `SpendTabFactory`.** The factory is ours and verified by CREATE2; a user who deploys
  their own factory trusts their own factory.
