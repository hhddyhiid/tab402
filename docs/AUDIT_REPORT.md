# Tab402 — security review and post-review hardening

**Date:** 2026-11-29
**Scope:** `contracts/src/SpendTab.sol`, `contracts/src/SpendTabFactory.sol`, `server/app.py`,
`agent/agent.py`, `lib/tab402.py`, `web/*`, plus the documentation and on-chain evidence.
**How it was produced:** this is an AI-assisted review, not a third-party audit firm's report.
Several frontier models were pointed at the repository with different briefs and their findings
were treated as hypotheses: a finding entered this document only when the code showed it or a
Foundry test reproduced it. What a reader should take from it is the reproduction and the fix, not
the reviewer's name.

**Result in one line:** no way was found to move funds outside a session's policy, to replay a
settlement, to forge a charge, to take more than the capped fee, or to pay an address the operator
did not verify. Twelve contract issues (four of them able to hurt an owner who
trusted a session key) and twenty-four off-chain issues were reproduced, fixed and re-verified; the
residual risks are listed in §5. The fixed build is what is deployed on QDay Aevum testnet and
what every command in this repository points at.

---

## 1. How the review was run

| Round | Reviewer | What it covered | Outcome |
|---|---|---|---|
| 1 | Independent AI review (assistant API), adversarial brief | `SpendTab` + factory: session keys, relayer, ordering, timing | 11 findings, no over-spend path |
| 2 | Independent AI review (coding agent), second opinion | the same contracts, different brief | 11 findings, 3 ranked High, converged with round 1 on the same three |
| 3 | Independent AI review (assistant API) | merchant server, agent client, EIP-712 helper | 10 findings (T01–T10) |
| 4 | Independent AI review (second route) | same off-chain scope, different brief | 10 findings, same core list |
| 5 | Independent AI review (coding agent) | front-end design pass (XSS surface, layout, a11y) | design plan, implemented in round 6 |
| 6 | Independent AI review (coding agent) | front-end rebuild of `web/` | new dashboard, reviewed and patched by hand |
| 7 | Independent AI review (assistant API) | verification of the rewritten contract | two fixes flagged incomplete → fixed |
| 8 | Independent AI review (assistant API) | final verification pass on the deployed source | verdict recorded; two gaps closed afterwards |
| 9 | Mock judging: three independent AI reviews with a judge brief + self-review | a ranking pass against the other submissions in the field | ranking estimate, gap list, and the fixes below |
| — | Self-review | every claim below reproduced locally before being acted on | see §2–§4 |

Every external report was treated as a hypothesis, and where a reviewer was wrong §4 says so.
The mock-judging round is what produced the two server fixes in §3 (T11, T12), the ERC-1271 test,
and the adversarial on-chain run (`evidence/ADVERSARIAL_RUN.md`).

## 2. Contract findings

Severity is my assessment after reproduction, not the reviewer's label. "Fixed" means the change
is in this build and pinned by a test.

### 2.1 Structural issues (fixed)

| # | Severity | Issue | How it was verified | Fix |
|---|---|---|---|---|
| A1 | **High** | `revokeSession` scanned every session id (`for uint16 i = 1; i <= lastSessionId; ++i`) to deactivate direct children. A key handed `allowDelegate` could open thousands of children, after which every revocation — including of unrelated sessions — cost more than a block gas limit; at 65 535 sessions the `uint16` increment itself would revert and ids would stop advancing | probe: revoke cost 4 428 gas with 1 session, 278 173 gas with 121 | revocation is constant cost: one flag, one event. Descendants are refused at charge time by the ancestor walk, and `status()`/`preview()` name the session that refused. `testRevocationCostDoesNotGrowWithSessions` |
| A2 | **High** | `openSession` never checked that the delegating session was active or unexpired, so a revoked (compromised) key could keep creating children — and that was also the cheapest way to trigger A1 | `testRevokedSessionCannotDelegate`, `testExpiredSessionCannotDelegate` (both failed on v1) | `openSession` requires the whole ancestor chain to be live (`_requireLiveChain`), records `depth`, and refuses to create a session below `MAX_DEPTH` |
| A3 | **High** | A session could not be opened with a payee allowlist, so the owner had to send `openSession` and then `setPayeeAllowed`, leaving a window in which a session it did not trust could pay anyone | reasoning verified against the code path; the window is one block per transaction | `openSession(key, parent, policy, address[] allowPayees)` applies the list atomically; `testOpenSessionWithInitialAllowlist` |
| A4 | **High** (round 7) | A2's first fix only checked the *immediate* parent, so a delegating child under a revoked root could still open sessions | round-7 verification; `testDescendantOfRevokedChainCannotDelegate` | the whole chain is checked |

### 2.2 Correctness issues (fixed)

| # | Severity | Issue | Verification | Fix |
|---|---|---|---|---|
| B1 | Medium | `preview`/`remaining` disagreed with `charge`: zero payee and zero amount passed `preview`, neither looked at the tab balance, `remaining` reported budget for revoked or expired sessions and did not clamp the per-charge figure to the window or lifetime left | `testPreviewMirrorsChargeForZeroInputsAndBalance`, `testRemainingAfterRevocationAndClamping` | result codes 8–11 (zero payee, zero amount, balance, unknown), balance check, clamped `remaining` |
| B2 | Medium | `hasAllowlist` could never be cleared; after removing the last payee a session refused everyone, contradicting the documented "empty list means any payee" | probe returned code 3 for every payee after clearing | `allowlistCount` + explicit `setAllowlistEnabled`; removing the last payee now **fails closed** (see §5.1) |
| B3 | Low | `memo` was emitted but not signed, so the relayer could rewrite the audit tag | `testMemoIsPartOfTheSignature` | `memo` added to `CHARGE_TYPEHASH`; the merchant also requires `memo == keccak256(resource path)` |
| B4 | Low | `deposit` had no reentrancy guard, so a callback token could make the `Deposited` event over-report | code reading | `nonReentrant` added |
| B5 | Low | Revoking a parent left grandchildren flagged `active`, and a delegated key could not revoke a misbehaving child without revoking itself | `testDeepDescendantBlockedByRevokedAncestor` | `status()` walks the chain; an ancestor's key may revoke a descendant |
| B6 | Low | A child could outlive its parent's expiry | `testChildCannotOutliveParentAndParentCanRevokeChild` | rejected with `InvalidPolicy` |
| B7 | Low | A session could be opened at depth 5, where it can never charge | v1 probe: preview code 7 | rejected at open time with `DepthExceeded` |
| B8 | Low | Dead code, a dangling solhint directive, and a factory `createTabFor` only the owner could call (useless for a relayer even though the CREATE2 initcode already binds the owner) | reading | dead code removed; `createTabFor` is open to anyone and the owner is bound by the initcode (`testFactoryRejectsDoubleCreateAndAllowsRelayedCreate`) |

### 2.3 v2 review: fee split, on-chain receipt, payee identity (fixed)

The v2 surface was reviewed with the same rule: a finding enters this report only when the code
shows it or a test reproduces it.

| # | Severity | Issue | Verification | Fix |
|---|---|---|---|---|
| C1 | **High** | `UNKNOWN` and `NOT_REGISTERED` were both result code 11, so `preview()` could not tell "no such session" from "payee not registered" — the two failures a UI must distinguish | `testPreviewCodes` failed on the first cut (12 != 11) | `NOT_REGISTERED = 11`, `UNKNOWN = 12`; both old tests and a new one pin the map |
| C2 | **High** | the registry lookup sat inside the per-level loop of `_applyPolicy`, so a charge to an unregistered payee would have reverted with `PayeeNotRegistered` *after* some levels' checks — and `preview` reported it at a different point than `charge` | code reading + the preview/charge agreement test | the gate is checked once, before any budget is touched, in both paths; a new test asserts preview code 11 and the `PayeeNotRegistered` revert agree |
| C3 | Medium | a fee taken from `amount` while budgets recorded the net would let an agent hide spend from a cap | `testFeeIsCountedGrossAgainstEveryBudget` | caps, windows and `remaining()` all use the gross amount; the merchant receives `amount - fee` |
| C4 | Medium | `setFacilitator` accepted any rate, so an owner (or a compromised owner key) could turn a tab into a 90% fee trap | `testFeeCanBeTurnedOffAndIsCapped` | `MAX_FEE_BPS = 500`, `FeeTooHigh`, and a non-zero fee requires a facilitator address |
| C5 | Medium | `setPayeeRegistry` accepted an EOA: `isRegistered` on an address with no code reverts inside the transfer path, which would brick every charge | `testSetPayeeRegistryRejectsAnEOA` | the setter requires `registry.code.length > 0` (`RegistryNotContract`) |
| C6 | Medium | an ERC-8004 wallet rotation or a burned identity could keep passing if the adapter trusted its own mapping | `testAdapterRequiresOwnedIdentityAndMatchingWallet`, `testAdapterRefusesBurnedIdentity` | the adapter re-reads `ownerOf` **and** `getAgentWallet` on every lookup and fails closed on any registry error (`testAdapterFailsClosedWhenTheRegistryErrors`) |
| C7 | Low | the split emitted only `Charged`, so a fee could not be audited from events alone | `testReceiptIsWrittenOnChain` | `FeePaid(sessionId, payee, merchantAmount, facilitator, fee)` + `receiptOf(sessionId, orderId)`; `/api/verify` cross-checks event, split and stored receipt |
| C8 | Low | `feeFor` rounded down, so a 1-base-unit charge pays 0 fee — worth stating rather than discovering | `testFuzzFeeNeverExceedsAmount` | documented: the fee never exceeds the amount and is zero below `10_000/feeBps` base units |

### 2.4 Hardening beyond the findings

* **EIP-1271.** `ECDSA.recover` limited session keys to EOAs; `SignatureChecker.isValidSignatureNow`
  now accepts contract wallets (Safe, smart accounts), which is the realistic holder of an agent key.
* **Bounded initial allowlist** (`MAX_INITIAL_PAYEES = 32`) so one call cannot be made arbitrarily
  expensive.
* **`status(id)`** returns `(live, failingSessionId, code)` so a UI can say *which* session in a
  delegation chain refused, without replaying the whole policy.

## 3. Off-chain findings (server, agent, helper)

Rounds 3 and 4 produced the same core list; where they differed, both are noted.

| # | Severity | Issue | Fix in this build |
|---|---|---|---|
| T01 | High | demo controls (`buy`/`revoke`/`withdraw`, the last two on the owner key) were gated only by an env flag | the server refuses to start with demo mode on a non-loopback address and no `DEMO_ADMIN_TOKEN`; the token is checked on every demo call |
| T02 | High | `_demo_buy` used the request's `Host` header to decide where the agent connects (SSRF, and a signed charge could be sent to an attacker's origin) | the agent always talks to `127.0.0.1:PORT`; redirects are refused outright (`_NoRedirect`), so a signed `X-PAYMENT` can never follow a 302 |
| T03 | High | the agent trusted any challenge price within the session caps and accepted challenges that were not for its tab or chain | `Agent.buy(..., max_price=)` ceiling, and the challenge must carry the agent's chain id, tab address and a 32-byte order id |
| T04 | High | budget/deadline checks ran before the relayer lock; a lost receipt wait looked like a failure | policy, deadline (with a 30 s margin) and the balance are re-checked inside the lock; the broadcast hash is recorded before waiting, and an uncertain broadcast keeps the quote reserved and answers `settlement pending` |
| T05 | High | unbounded handler threads and no read deadline (slow-loris) | `Handler.timeout = 15`, a 16-worker semaphore that answers 503 when full, `daemon_threads`, `request_queue_size` |
| T06 | Medium | a retry after a lost response could pay twice | settled order ids are remembered with their receipt: an identical retry gets the same body and tx hash (HTTP 200) and never reaches the chain |
| T07 | Medium | settlement was accepted on `status == 1` without checking the event | the merchant now requires a `Charged` log in the receipt matching tab, session and order id |
| T08 | Medium | `/api/state` did three RPC calls per session per poll, and concurrent cache misses duplicated log scans | whole-page snapshot cached for 3 s, receipts cached for 5 s behind a single lock |
| T09 | Medium | the agent read unbounded response bodies and did not bound its own work | 1 MiB cap, typed validation of the challenge, transport errors returned as a structured `BuyResult` |
| T10 | Medium | nonce allocation used confirmed state; the RPC URL (which can contain a provider key) was published in `/api/state` | `"pending"` nonce everywhere; the URL is redacted when it carries a key, and errors are trimmed to one bounded line |
| T11 | **High** (round 9) | a settled payment's body was returned from the receipt store **before** the signature was checked. The order id and the resource memo are public (the id is an indexed `Charged` topic), so anyone watching the chain could read the paid data for free with an arbitrary signature string until the quote expired | the cached answer is released only after the recovered signer equals the session key, and only to the exact signature that paid (`Quotes.recall(orderId, resource, signature)`); `ops/demo.py` now sends a mangled-signature replay and expects 402 |
| T12 | **High** (round 9) | after a broadcast whose receipt was lost, the quote stayed `used` with no stored result, so the buyer's retry got "order id already settled" — money spent, data never delivered | the retry looks up the broadcast hash, verifies the matching `Charged` event and delivers the data (`_deliver_settled`); a reverted broadcast releases the quote instead of pretending it is pending |
| T13 | Medium (round 9) | `_has_charged_event` matched session and order id but not the payee or amount, so a receipt for another payee/amount with the same order id would have been accepted | payee topic (ABI-padded) and the amount word are compared too |
| T14 | Medium (round 9) | `revoke`/`withdraw` answered HTTP 200 even when the transaction reverted, and the dashboard printed success; the withdraw button was hard-coded to 1.00 tUSD8 | the endpoints answer 502 on a reverted tx, the dashboard withdraws the live balance, and `withdraw` clamps to what is available |
| T15 | Low (round 9) | a token-protected instance (`DEMO_ADMIN_TOKEN`) had no way to send the header, so its buttons were dead | the page reads `?token=` once, keeps it in `sessionStorage` and sends `X-Demo-Token` |
| T16 | Medium (round 10) | every 402 allocated a quote that lived 240 s; 4 096 unauthenticated requests would fill the store and answer real buyers with 503 | new quotes are limited per address (120/min); a settled or pending quote is kept for an hour so a retry can still be answered |
| T17 | Medium (round 10) | a contract-wallet key could pass the merchant's ERC-1271 pre-check (a `staticcall` from the server) and still revert inside `charge`, burning the relayer's gas | the exact `charge` call is dry-run with `eth_call` before broadcast; a would-revert settlement is refused as `settlement would revert` |
| T18 | Medium (round 11) | the ERC-1271 pre-check accepted *any* return value starting with the 4-byte magic and ran it as an unbounded `eth_call`, while the contract uses OpenZeppelin `SignatureChecker` (32-byte word, `staticcall`); a non-compliant wallet passed the merchant and reverted on chain | the pre-check now requires a full 32-byte word equal to the right-padded magic and caps the call at 100 000 gas (`ERC1271_GAS`); `tests/test_server.py::Erc1271Test` pins the accepted and rejected shapes |
| T19 | Medium (round 11) | a *pending* transaction that mined with `status 0` left its quote `used` with the dead hash, so a retry was answered `settlement pending` forever | `_deliver_settled` releases the quote on a reverted receipt and `Quotes.release` clears the stale tx hash; `tests/test_server.py::DeliverSettledTest` |
| T20 | **High** (round 12) | `lib/tab402.send_native` used `on_broadcast` without declaring it, so `ops/testnet_run.py --fresh` crashed mid-deployment after the second broadcast | the parameter is declared (and passed through), so a fresh deployment runs to the end |
| T21 | **High** (round 12) | a hosted demo behind nginx rate-limited on `client_address` = `127.0.0.1`: one visitor issuing 120 challenges per minute locked every other visitor out, and a rejected `X-PAYMENT` minted a fresh 240 s quote each time | the limiter keys on `CF-Connecting-IP`/`X-Forwarded-For` when the socket is loopback, a refusal after parsing no longer issues a quote, and public demo purchases have their own per-IP budget |
| T22 | Medium (round 12) | `/api/state` and the receipt log were cached with no invalidation, so after a settlement, a revoke or a withdraw the dashboard (and a screenshot) could show the pre-transaction balances next to a receipt | `Chain.invalidate()` drops both caches after every successful charge/revoke/withdraw, and the UI re-polls right after a purchase |
| T23 | Medium (round 12) | the owner controls rendered enabled even when the request carried no demo token, so a visitor's first click was a red 401 with no explanation | `/api/state` reports `demoAuthorized`/`publicBuy`; the page disables and explains the owner switches, while purchases stay open (rate-limited) to any visitor |
| T24 | Medium (round 12) | `Tab402Client` accepted terms with no `tab`, skipped the chain check when `chain_id` was unset, read `X-PAYMENT-RESPONSE` case-sensitively, returned the *oldest* session for a key that owns several (often a revoked one), and fell back to "no ceiling" when the cap read failed | strict terms (tab required, chain taken from the node), case-insensitive headers, newest-live discovery, fail-closed ceiling; 6 new tests cover them |

Also added: a start-up preflight (chain id, deployed code at the tab address, token agreement),
8 KiB request-body and `X-PAYMENT` caps, JSON parse guards, `nosniff`/`no-referrer`/self-only CSP,
and `DEMO_MODE=0` now really disables the demo routes.

| T25 | **High** (round 13) | a cold `/api/state` read every session from the chain (16 sessions ≈ 8.8 s) while the dashboard abandoned the request at 7 s, so a freshly started merchant served an empty page | the snapshot is kept 12 s, each session row 30 s, and a mutation rebuilds the snapshot in a background thread; the page also allows 20 s for the first read |
| T26 | Medium (round 13) | `/api/verify` decoded any contract's `Charged`-shaped log and stamped it as this tab's payment | only logs emitted by the tab address are reported, and the route is rate-limited per client |
| T27 | Medium (round 13) | the public demo answered every owner-button click with a bare 401, and an attacker could pick their own rate-limit key with a forged `X-Forwarded-For` | `/api/state` reports `demoAuthorized`/`publicBuy` and the page disables and explains the owner switches; the limiter uses a validated `CF-Connecting-IP`, else the rightmost forwarded entry (the one our proxy appended) |

## 4. Where a reviewer was wrong

Kept for honesty; none of these changed code.

* "`uint16` ids wrap silently" — they do not (Solidity 0.8 checked arithmetic); the real defect was the loop in A1.
* "`ECDSA.recover` accepts malleable signatures" — OpenZeppelin v5 rejects high-`s` and non-65-byte signatures, and replay is keyed on `orderId`.
* "`preview` and `charge` disagree on depth order" — both walk at most `MAX_DEPTH` levels in the same order.
* "`hasAllowlist` should auto-clear" vs "must never auto-clear": resolved by failing closed with an explicit toggle (§5.1).
* "`createTabFor` should stay owner-only" — the CREATE2 initcode already binds `owner`, so an open relayer call cannot squat anyone's address.

## 5. Accepted residual risks

1. **An enforced but empty allowlist blocks every payee** (fail closed). Removing the last payee
   keeps the list enforced; `setAllowlistEnabled(id, false)` reopens the session deliberately.
   Fail-closed was chosen over fail-open after two reviewers disagreed about it.
2. **`remaining()` is budget only.** It cannot know the payee, so with an allowlist in force it can
   over-report what is spendable. `preview(id, payee, amount)` is the authoritative check and is
   what both the merchant (twice, once inside the lock) and the agent call before signing. This is
   documented rather than fixed because adding a payee parameter would change the deployed ABI.
3. **Session-id exhaustion.** A live delegating key below `MAX_DEPTH` can, at the cost of gas,
   consume the 65 535 ids and stop new sessions from being opened. Funds stay withdrawable, and the
   owner can deploy a new factory and tab (one tab per owner *per factory*). A wider id type or a
   per-session child quota is the production fix; the trade-off is a storage/ABI change.
4. **Fee-on-transfer and rebasing tokens.** `charge` moves and records `amount`; a fee-taking token
   would pay the merchant less and a sender-fee token would take slightly more from the tab than the
   caps record. tUSD8 is a standard 6-decimal ERC-20 and the contract documents the assumption.
5. **Tumbling windows allow a 2× burst** across an epoch boundary — the documented meaning of a
   fixed window; a sliding window costs per-charge storage.
6. **The owner key is the root of trust.** The demo server holds it locally, which is why the
   loopback default and the demo token exist.
7. **No upgrade path, no rate limiting.** Immutable by design; a public deployment needs a reverse
   proxy in front or the merchant pays gas for failed signature attempts.

## 6. Verification after the fixes

| Check | Result |
|---|---|
| `forge test` (unit, boundary, permission, fuzz, v2 fee/registry/adapter, live fork) | **86 passed, 0 failed** (`TEST_REPORT.md`; `evidence/forge-test.log` is the 29 Nov capture, when the suite was 79) |
| Off-chain suites (`tests/test_server.py`, `sdk/test_client.py`) | **88 + 28 passed, 0 failed**, no chain and no network beyond localhost |
| Local fork demo (`ops/demo.py`) | 22 steps, **0 unexpected**: 5 settlements, per-charge refusal, idempotent replay, forged-replay refusal, window refusal, revocation, withdrawal |
| Adversarial run (`ops/adversarial_run.py`) | 15 steps, **4 mined refusals**: `PerChargeCapExceeded(7, 250000, 100000)`, `PayeeNotAllowed(6, 0x…bEEf)`, `PayeeNotRegistered(0x…dEaD)`, `SessionInactive(6)` after the parent was revoked (`evidence/ADVERSARIAL_RUN.md`) |
| Live testnet deployment and flow (`ops/testnet_run.py --fresh`) | 23 steps, **0 unexpected**: 5 `Charged` receipts, 1.25 tUSD8 gross (1.2125 merchant + 0.0375 fee, collector balance equal to the sum of `FeePaid`), registry refusal, 0.50 withdrawn, nothing stranded (`evidence/ONCHAIN_RUN.md`) |
| Source ↔ deployment | the repository compiles to exactly the CREATE2 address deployed by the factory (checked for the deployed build: `keccak(0xff ++ factory ++ salt ++ keccak(initcode))` = the tab address) |
| Event accounting | 5 `Charged`, 2 `SessionOpened`, 1 `SessionRevoked`, 1 `Withdrawn` in the main run (the adversarial run adds 2 opens, 1 revoke and 1 more `Charged`) |
| Dashboard | reviewed against a frozen `/api/state` snapshot in a real browser: sessions (live / delegated / revoked with the refusing ancestor), resources, stepper with a refusal, receipts, owner controls |

## 7. Deployment history

The audit changed the storage layout and the `openSession`/`chargeDigest`/`Charge` signatures, so a
new build cannot be dropped into an older tab. Three builds exist on chain 44005:

| Build | Factory | Tab | Note |
|---|---|---|---|
| v1 (pre-audit) | `0x02ab78640b6203Bcd9d1b22974c13c38EbBe452e` | `0x238b9Ec92292D89d4b3C9AC7768c24BeC87A4572` | the original submission run; superseded |
| v1.1 | `0x09D84edd87A8b528EA7A2016B8eE7AeB0a86277f` | `0xC1Fa4BE4aA3ca323B5A804E556b3098E187363C7` | first fixed build; superseded by round-7 fixes |
| v1.2 | `0x5dD71BbaFeB36CF99D221303D8509C75735081aC` | `0xEcdc7Ccb888E2737a5a2853fa8ddab44B27179a5` | deployed 2026-11-29 03:34 UTC; superseded by v2 (its 2.15 tUSD8 was withdrawn and recycled into the v2 tab) |
| **v3 (this build)** | **`0xf912a44d8A765C4136B0bE2547FA6fB1f345A3f3`** | **`0x5fC5AD048bB091A8Ba25110791a78D5Fb30ce6Ff`** | deployed 2026-12-03 15:30 UTC; adds the on-chain price list (`setPrice`, `priceOf`, `priceListEnforced`, `quote`) and `tightenSession`; `PayeeRegistry` at `0xacB563f05BBC2caE4D237a9027eA75CEed96EF24`; README, SUBMISSION and `evidence/V3_RUN.md` point here |
| v2 | **`0xecC6c2Bfcc589F8F8Dc2dcF1BDE90e796845f446`** | **`0x64b6549d64De6B51CC75948932135f9C4203E4AD`** | deployed 2026-11-29 09:21 UTC; adds `feeBps`/`facilitator`/`FeePaid`/`receiptOf`/`previewCharge` and the payee registry; `PayeeRegistry` at `0xc662A004c9AaaE0cb6a0Aaea1f0e70f0201df65D`; README, SUBMISSION and evidence point here |

Nothing was migrated or destroyed: each older tab is still owned by the same owner key and its
balance was withdrawn in full, so no test tUSD8 is stranded. v2 changed the storage layout again
(new mappings and a receipt struct), which is why it is a fresh factory + tab rather than an
upgrade; the v1.2 tab's remaining 2.15 tUSD8 was withdrawn by its owner and re-deposited into the
v2 tab (tx `0xfa93b3f7…` then `0x5f6b5aed…`).

## 8. Reproducing the review

Every finding below names the test or probe that shows it, so a reader can re-run the review
without any model: `forge test` for the contract claims, `ops/demo.py` for the off-chain flow,
`ops/adversarial_run.py` for the on-chain refusals, and `evidence/http-402-challenge.json` plus
`server/app.py` for the 402 exchange.
