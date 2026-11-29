# Tab402 — architecture

## 1. Actors and trust boundary

| Actor | Holds | Can do | Cannot do |
|---|---|---|---|
| Owner (user) | tUSD8, owner key | deposit, withdraw, open root sessions, edit allowlists, revoke anything | spend another user's tab |
| Agent session key | only its private key | sign `Charge` for its own session (and open children if allowed) | move funds outside its policy, touch the tab balance, change its own caps |
| Merchant | relayer key + gas | submit signed charges, price its own resources, refuse to settle | change an amount, a payee or a deadline inside a signature |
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
  │  sign EIP-712 Charge(sessionId, payee, amount, orderId, deadline)         │
  │  GET /api/v1/forecast   X-PAYMENT: <base64 payload + signature>           │
  │──────────────────────────────────────>│                                  │
  │                                       │ 1. amount == list price?         │
  │                                       │ 2. payee == merchant?            │
  │                                       │ 3. deadline sane?                │
  │                                       │ 4. orderUsed? (chain read)       │
  │                                       │ 5. recover signer == session key │
  │                                       │ 6. preview() == ok               │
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
* `orderId` is chosen by the buyer and is part of the signature, so it doubles as the receipt
  identifier in both the HTTP response and the on-chain event.
* The agent needs no tQDAY for purchases. It needs a little only if it opens a sub-session, which
  is an administrative transaction it signs itself.

## 3. Session state machine

```
                 openSession(key, parent=0, policy)
   (none) ────────────────────────────────────────► active
                                                     │  ▲
                       revokeSession (owner or key)  │  │  openSession(child) by this key
                                                     ▼  │  (only if allowDelegate)
                                                  inactive
                                                     │
              any charge whose chain contains an inactive session reverts
```

Per-session accounting:

```
on charge(sessionId, payee, amount, orderId, deadline, sig):
  assert deadline >= now
  assert !orderUsed[sessionId][orderId]
  assert recover(digest) == sessions[sessionId].key
  for s in chain(sessionId):                    # s = session .. root, at most MAX_DEPTH
      assert s.active
      assert now <= s.expiresAt
      assert allowlist empty or payee in allowlist
      assert amount <= s.perChargeCap
      if now >= s.windowStart + s.epochLength: reset window
      assert s.windowSpent + amount <= s.windowCap
      assert s.totalSpent  + amount <= s.totalCap
  for s in chain(sessionId): s.windowSpent += amount; s.totalSpent += amount
  orderUsed[sessionId][orderId] = true
  token.transfer(payee, amount)
  emit Charged(...)
```

The two passes are deliberate: the first pass is pure checking (and mirrors `preview`, which the
tests assert agrees with `charge` for every failure mode), the second pass only writes.

## 4. Failure modes and what the caller sees

| Situation | Contract | HTTP | Message the agent/user reads |
|---|---|---|---|
| No payment header | — | 402 | price, payee, order id, expiry |
| Amount ≠ price | `BadSignature` (or merchant refuses earlier) | 402 | "this resource costs 0.35 tUSD8" |
| Replayed order id | `OrderAlreadyUsed` | 402 | "order already settled" |
| Signer is not the session key | `BadSignature` | 402 | "signature is not from the session key" |
| Per-charge cap exceeded | `PerChargeCapExceeded(id, amount, cap)` | 402 | "session 2: amount above the per-charge cap" |
| Window budget exhausted | `WindowCapExceeded(id, amount, cap)` | 402 | "session 1: window budget exhausted" |
| Lifetime budget exhausted | `TotalCapExceeded(id, amount, cap)` | 402 | "session 1: lifetime budget exhausted" |
| Session expired / revoked | `SessionExpired` / `SessionInactive` | 402 | "session 1: session revoked (inactive)" |
| Tab balance below the amount | `InsufficientBalance` | 402 | "settlement failed" + the revert reason |
| Transaction reverted during settlement | — | 402 | the tx hash for inspection |

`preview()` returns the same eight outcomes as result codes with the id of the level that refused,
which is how the dashboard can point at *which* session in a delegation chain ran out.

## 5. Gas and cost shape (Aevum, ~1 gwei)

| Action | Gas | Cost in tQDAY |
|---|---|---|
| Deploy factory | ~1.3 M | ~0.0013 |
| Create tab (CREATE2) | ~2.0 M | ~0.0020 |
| Deposit | ~74 k | ~0.00007 |
| Open session | ~166 k | ~0.00017 |
| Delegated session | ~158 k | ~0.00016 |
| Charge (merchant pays) | ~139 k | ~0.00014 |
| Revoke | ~38 k | ~0.00004 |
| Withdraw | ~54 k | ~0.00005 |

The merchant pays the charge gas; the user pays the tab's administration. A thousand agent
purchases cost the merchant about 0.14 tQDAY on this testnet.

## 6. Design decisions and their reasons

* **No ERC-4337 dependency.** Aevum has the canonical EntryPoint v0.7 deployed, but requiring a
  bundler would make the agent depend on one more service. The tab is a plain contract, so an EOA,
  a script, a server or a smart account can all be a session key. Moving to 4337 later is a
  client-side change, not a contract change.
* **Funds in the tab, not in the session key.** If the agent leaks its key, the attacker gets a
  capped, expiring, revocable allowance — not a balance.
* **Payee, amount and deadline inside the signature.** A relayer cannot redirect a payment, and a
  merchant cannot decide to charge more than was signed.
* **Buyer-chosen order ids.** The agent sets the receipt id, so it can reconcile its own ledger
  without trusting the merchant's numbering.
* **`memo` in the event.** Lets a merchant attach an invoice or request hash and keep the payment
  auditable without storing anything off chain.
* **Per-session windows rather than a global one.** Two agents serving different purposes should
  not eat each other's budget; a delegated child's budget is additionally bounded by its parent.
* **No admin pause.** The owner's only powers are over their own tab. A pause switch would be a
  centralisation risk with no benefit for a self-custodied product.
