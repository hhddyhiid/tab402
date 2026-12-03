# Tab402 — architecture

## 1. Actors and trust boundary

| Actor | Holds | Can do | Cannot do |
|---|---|---|---|
| Owner (user) | tUSD8, owner key | deposit, withdraw, open root sessions, edit allowlists, revoke anything | spend another user's tab |
| Agent session key | only its private key | sign `Charge` for its own session (and open children if allowed) | move funds outside its policy, touch the tab balance, change its own caps |
| Merchant | relayer key + gas | submit signed charges, price its own resources, refuse to settle | change an amount, a payee or a deadline inside a signature |
| Payee registry (owner-curated, or an ERC-8004 adapter) | a list of agent addresses | decide which payees the tab may pay at all | move funds, change a policy, bypass an allowlist |
| Contract | the tUSD8 balance | enforce policy, move funds on a passing charge | be upgraded, paused or drained by anyone else |

The trust boundary is the contract. The merchant and the agent's local guard are conveniences
that only reproduce the contract's decision.

## 2. Payment sequence (x402-style)

```
Agent                                Merchant API                      SpendTab (chain)
  │  GET /api/v1/forecast                 │                                  │
  │──────────────────────────────────────>│                                  │
  │  402 { accepts:[{payTo, amount,       │  price from the merchant's list   │
  │        orderId, expiresIn, asset}] }  │                                  │
  │<──────────────────────────────────────│                                  │
  │  remaining(1) / preview(1,...)        │                                  │  (read)
  │───────────────────────────────────────────────────────────────────────────>
  │  0.95 window left, 0.50 per charge    │                                  │
  │<───────────────────────────────────────────────────────────────────────────
  │  sign EIP-712 Charge(sessionId, payee, amount, orderId, deadline, memo)    │
  │  GET /api/v1/forecast   X-PAYMENT: <base64 payload + signature>           │
  │──────────────────────────────────────>│                                  │
  │                                       │ 1. amount == list price?         │
  │                                       │ 2. payee == merchant?            │
  │                                       │ 3. deadline sane?                │
  │                                       │ 4. orderId issued here, for THIS │
  │                                       │    resource, still unused?       │
  │                                       │ 5. memo == keccak(resource)?     │
  │                                       │ 6. recover signer == session key │
  │                                       │ 7. preview() == ok               │
  │                                       │──────── charge(...) ────────────>│
  │                                       │                                  │ checks the
  │                                       │                                  │ whole chain
  │                                       │                                  │ of sessions,
  │                                       │<──────── Charged event ──────────│ transfers
  │  200 { data } + X-PAYMENT-RESPONSE    │                                  │
  │<──────────────────────────────────────│                                  │
```

Notes:

* The merchant never accepts an amount from the client. It looks the price up itself and rejects
  anything else before calling the chain, which is what stops a "pay 0.000001" griefing attempt.
* The **merchant** issues the `orderId` in the 402 challenge and remembers which resource it was
  quoted for; the agent must echo it. A payment therefore cannot be moved to another endpoint, and
  an order id the merchant never issued is refused before any chain call.
* `memo` must equal `keccak256(resource path)` and is part of the EIP-712 signature, so the
  receipt proves what the payment bought and the relayer cannot rewrite that tag.
* The agent needs no tQDAY for purchases. It needs a little only if it opens a sub-session, which
  is an administrative transaction it signs itself.

### The same sequence from a browser wallet

The challenge carries the `Charge` type, the domain, the `memo`, the `orderId` and a `deadline`, so a
page with an injected wallet signs it with `eth_signTypedData_v4` — no keccak in JavaScript, no key
on the server, no gas for the visitor:

| Step | Call | Who signs |
|---|---|---|
| 1 | `POST /demo/session {"address": "0x…"}` — the demo owner opens a 0.30 tUSD8 root session for that wallet (rate limited, refused below the floor kept for the demo buttons) | the demo owner key, on the server |
| 2 | `GET /api/v1/sentiment` — 402 with `accepts[0].{payTo, amount, orderId, memo, deadline, eip712}` | nobody |
| 3 | the wallet signs `Charge` from that challenge | the visitor's wallet |
| 4 | `GET /api/v1/sentiment` with `X-PAYMENT: base64({sessionId, payTo, amount, orderId, deadline, memo, signature})` | the merchant relays it and pays the gas |

Steps 2–4 are exactly what the Python SDK does; only the signer differs, and the server verifies the
signature against the session key either way. The visitor path is what the top of the live site runs,
and it is covered by `tests/test_server.py::VisitorSessionTest` plus an end-to-end run against chain
44005 (a 0.20 settlement, a per-charge refusal at 0.35, a window refusal on the second 0.20).

## 3. Session state machine

```
                 openSession(key, parent=0, policy, allowees)
   (none) ────────────────────────────────────────► active ── openSession(child) by this key
                                                     │        (parent must be active, unexpired,
                       revokeSession                 │         allowDelegate, below MAX_DEPTH)
                       (owner, the key itself,       ▼
                        or an ancestor's key)     inactive
                                                     │
              any charge whose chain contains an inactive or expired session reverts

   Revocation is constant cost: it flips one flag and emits one event. Descendants keep their
   own flag, but the charge-time chain walk refuses them, and `status(id)` / `preview()` report
   which session in the chain said no. This replaced a v1 loop over every session id, which an
   agent that was handed a delegating key could grow until revocation became unaffordable.
```

Per-session accounting:

```
on charge(sessionId, payee, amount, orderId, deadline, memo, sig):
  assert payee != 0 and amount != 0
  assert deadline >= now
  assert !orderUsed[sessionId][orderId]
  assert isValidSignature(sessions[sessionId].key, digest(sessionId, payee, amount,
                                orderId, deadline, memo), sig)   # EOA or ERC-1271 wallet
  assert payeeRegistry == 0 or payeeRegistry.isRegistered(payee)   # identity gate
  for s in chain(sessionId):                    # s = session .. root, at most MAX_DEPTH
      assert s.active
      assert now <= s.expiresAt
      assert !s.hasAllowlist or payee in s.allowlist
      assert amount <= s.perChargeCap
      if now >= s.windowStart + s.epochLength: reset window
      assert s.windowSpent + amount <= s.windowCap
      assert s.totalSpent  + amount <= s.totalCap
  for s in chain(sessionId): s.windowSpent += amount; s.totalSpent += amount
  orderUsed[sessionId][orderId] = true
  fee = amount * feeBps / 10_000                  # 0 when the tab takes no fee
  receipts[sessionId][orderId] = Receipt(payee, signer, amount, fee, now)
  token.transfer(payee, amount - fee)
  token.transfer(facilitator, fee)                # only when fee > 0
  emit Charged(...); emit FeePaid(sessionId, payee, amount - fee, facilitator, fee)
```

The two passes are deliberate: the first pass is pure checking (and mirrors `preview`, which the
tests assert agrees with `charge` for every failure mode), the second pass only writes.

## 4. Failure modes and what the caller sees

| Situation | Contract | HTTP | Message the agent/user reads |
|---|---|---|---|
| No payment header | — | 402 | price, payee, order id, expiry |
| Amount ≠ price | `BadSignature` (or merchant refuses earlier) | 402 | "this resource costs 0.35 tUSD8" |
| Replayed order id | `OrderAlreadyUsed` (and the merchant's quote store) | 402 | "quote not usable: order id already settled" |
| Signer is not the session key | `BadSignature` | 402 | "signature is not from the session key" |
| Memo does not commit to the resource | merchant refuses before signing | 402 | "sign the charge with memo = keccak256(resource path)" |
| Per-charge cap exceeded | `PerChargeCapExceeded(id, amount, cap)` | 402 | "session 2: amount above the per-charge cap" |
| Window budget exhausted | `WindowCapExceeded(id, amount, cap)` | 402 | "session 1: window budget exhausted" |
| Lifetime budget exhausted | `TotalCapExceeded(id, amount, cap)` | 402 | "session 1: lifetime budget exhausted" |
| Session expired / revoked | `SessionExpired` / `SessionInactive` | 402 | "session 1: session revoked (inactive)" |
| Payee not in the payee registry | `PayeeNotRegistered(payee)` | 402 | "session 1: payee is not a registered agent in the payee registry" |
| A settled order is re-requested without a fresh signature | — | 402 | "payment already settled — re-download needs a fresh signature (X-PAYMENT-REFETCH)" |
| Tab balance below the amount | `InsufficientBalance` | 402 | "settlement failed" + the revert reason |
| Transaction reverted during settlement | — | 402 | the tx hash for inspection |

`preview()` returns the same outcomes as result codes — 0 ok, 1 inactive, 2 expired, 3 payee
(allowlist), 4 per-charge cap, 5 window cap, 6 lifetime cap, 7 depth, 8 zero payee, 9 zero amount,
10 tab balance, 11 payee not registered, 12 unknown session — with the id of the level that refused, which is how the dashboard
can point at *which* session in a delegation chain ran out. `remaining()` reports zero for a
session whose chain is not fully live and clamps the per-charge figure to what the window,
lifetime budget and tab balance still allow, so an agent never signs a charge that cannot settle.

## 5. Gas and cost shape (Aevum, ~1 gwei)

| Action | Gas | Cost in tQDAY |
|---|---|---|
| Deploy factory | ~1.3 M | ~0.0013 |
| Create tab (CREATE2) | 2,468,998 | ~0.0025 |
| Deposit | ~74 k | ~0.00007 |
| Open session (with allowlist) | ~219 k | ~0.00022 |
| Delegated session | ~229 k | ~0.00023 |
| Charge (merchant pays), fee split included | ~250–280 k (measured: 257,286 for a root-session charge, 277,441 for a delegated one) | ~0.00026–0.00028 |
| Set the fee / point at a registry | ~30–35 k | ~0.00003 |
| Revoke (constant, any subtree) | ~31 k | ~0.00003 |
| Withdraw | 65,975 | ~0.00007 |

The merchant pays the charge gas; the user pays the tab's administration. A thousand agent purchases cost the merchant about 0.26 tQDAY on this testnet — the fee split's
second `transfer` and the receipt write are inside that figure, which is why it is higher than a
plain transfer.

## 5b. The fee split and the payee gate

```
settle(amount):
  fee       = amount * feeBps / 10_000        # feeBps <= 500, set by the owner
  merchant  = amount - fee
  transfer(payee, merchant)
  transfer(facilitator, fee)                  # skipped when fee == 0
  receipt[session][order] = (payee, signer, amount, fee, now)
  emit Charged(...)                           # `amount` is the gross figure budgets see
  emit FeePaid(session, payee, merchant, facilitator, fee)
```

Why this shape:

* **One transaction, two transfers.** The split costs the gas of an extra `transfer`, not of an
  extra settlement, so a 3% fee on a $0.25 call stays cheaper than a card's fixed fee.
* **Gross accounting.** Every cap, window and `remaining()` figure counts the gross amount, so a fee
  can never be used to sneak spend past a limit.
* **Bounded and reversible.** `feeBps > 500` reverts (`FeeTooHigh`); a non-zero fee requires a
  facilitator address; `feeBps = 0` returns settlement to a plain transfer.
* **A receipt on chain.** `receiptOf(sessionId, orderId)` lets anyone — the buyer, the merchant, a
  judge — compare the stored receipt with the `Charged` and `FeePaid` events of the transaction.

The payee gate is deliberately one lookup, `isRegistered(payee)`, so the tab does not depend on any
registry's storage layout:

| Registry | What it answers | Where it runs |
|---|---|---|
| `PayeeRegistry` | owner-curated set + per-agent metadata hash | live on Aevum (this deployment) |
| `ERC8004IdentityAdapter` | `ownerOf(agentId) != 0 && getAgentWallet(agentId) == payee` on an ERC-8004 identity registry | any chain that hosts one; unit-tested against a spec-shaped mock |

An address that is not registered is refused with `PayeeNotRegistered` at charge time and with code
11 from `preview()`, which is what the dashboard's lookup box shows.

## 5c. The price list (v3)

```
 merchant (payee)                      SpendTab                          buyer (agent)
      │ setPrice(payee,             ┌──────────────────────┐
      │   keccak256("/api/x"), 0.25,│ prices[payee][res]   │◄── priceOf / quote (free eth_call)
      │   true) ────────────────────►│ priceListEnforced    │    "this resource costs 0.25"
      │                             └──────────┬───────────┘
 owner ── setPriceListEnforced(true) ──────────┤
                                              │ charge(session, payee, 0.25, order, …, memo=keccak("/api/x"))
                                              │  1. signature over the memo
                                              │  2. payee registry
                                              │  3. prices[payee][memo] == amount   ← v3
                                              │  4. per-charge / window / lifetime on the whole chain
                                              ▼
                                         settlement, receipt, Charged(memo), FeePaid
```

The menu is per payee and per resource key. It is written by the payee (the owner may correct it), and
the owner decides whether the tab enforces it at all; a tab with `priceListEnforced == false` behaves
exactly like v2. `quote()` is the read an agent should use: it answers the refusal code, the split
**and** the published price, so a client can compare a merchant's 402 terms with chain state before
signing and refuse a drift with numbers in the message. `tightenSession()` is the owner's brake: a
live session can have its caps or expiry cut (never widened) without revoking it, so the worker keeps
its receipts and its remaining budget.

## 6. Design decisions and their reasons

* **No ERC-4337 dependency, but ERC-1271 compatible.** Aevum has the canonical EntryPoint v0.7
  deployed, but requiring a bundler would make the agent depend on one more service. `charge`
  verifies through OpenZeppelin `SignatureChecker`, so the session key may be an EOA *or* any
  ERC-1271 contract (Safe, 4337 account, a post-quantum wallet) — `testContractWalletKeyCanCharge`
  proves both paths, and the merchant verifies contract keys with `isValidSignature` too.
* **Funds in the tab, not in the session key.** If the agent leaks its key, the attacker gets a
  capped, expiring, revocable allowance — not a balance.
* **Payee, amount and deadline inside the signature.** A relayer cannot redirect a payment, and a
  merchant cannot decide to charge more than was signed.
* **Merchant-issued order ids.** The 402 challenge carries the order id, the agent must echo it, and
  the merchant keeps the quote so the same id cannot be reused on another endpoint. The contract
  stores it per session, so even a colluding relayer cannot settle it twice.
* **`memo` in the event.** Lets a merchant attach an invoice or request hash and keep the payment
  auditable without storing anything off chain.
* **Per-session windows rather than a global one.** Two agents serving different purposes should
  not eat each other's budget; a delegated child's budget is additionally bounded by its parent.
* **No admin pause.** The owner's only powers are over their own tab. A pause switch would be a
  centralisation risk with no benefit for a self-custodied product.
* **Identity as a pluggable lookup, not a hard dependency.** The tab knows only
  `isRegistered(address)`, so the operator can run its own curated list today (as this deployment
  does) and move to an ERC-8004 identity registry later without redeploying the tab or the sessions.

## 7. Developer integration (the SDK)

Everything in §2 is what the Python SDK does for the caller; an agent framework only writes this:

```python
from sdk.tab402_client import Tab402Client

client = Tab402Client(private_key, tab_address, session_id=12, max_price=500_000)
payment = client.pay("https://tab402.amerb.com/api/v1/market-signal")
payment.receipt.tx_hash, payment.body["data"], payment.steps
```

`Tab402Client` maps to §2 step by step: `_request` does the unpaid `GET`, `_check_terms` refuses a
challenge for another tab/chain/payee or above `max_price` **before** anything is signed, `_sign`
builds the EIP-712 `Charge` with `memo = keccak256(resource path)`, and the paid `GET` returns the
body plus the balance receipt from `X-PAYMENT-RESPONSE`.

| SDK surface | What it does | Failure it prevents |
|---|---|---|
| `max_price` (default: the session's `perChargeCap`) | local ceiling checked before signing | a hostile merchant quoting above the mandate |
| `_check_terms` | tab, chain, payee, 32-byte order id | a signature minted for someone else's tab |
| `discover_session()` | finds the session keyed by this address, read-only | configuring a stale session id |
| `remaining()` | window / lifetime / per-charge left | paying into a refusal, and explaining it first |
| `try_fetch()` | returns `None` on a refusal instead of raising | an agent loop that has to catch exceptions |
| `PaymentRequired.terms` | the refused terms and the server's reason | blind retries |

The same three dependencies (`web3`, `eth-account`, `eth-abi`) are what the agent and the ops
scripts use, so nothing extra is needed in an EVM-capable agent runtime.
