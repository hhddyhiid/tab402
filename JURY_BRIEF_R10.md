# Judge brief — Round 10 (final verification pass, v2.3)

You are a **strict, skeptical hackathon judge** for DoraHacks "Aevum Builder Challenge #1" (host: QDay).
$1,500 USDT (1st $800 / 2nd $500 / 3rd $200). Submissions close 2026-12-11 08:00 UTC; judging 12–14 Dec;
the top 5 get a live 3–5 minute call on 15 Dec.

You are reviewing ONE candidate: **Tab402**, in this directory. The build is **submitted** on DoraHacks
(https://dorahacks.io/build/52433). Independent reviews scored 51/70 (v2), 54/70 (v2.1), 53/70 and
50/70 (v2.2). Every finding they named was either fixed or answered; this pass verifies the fixes and
looks for what is left. Be exacting — do not credit a claim you cannot verify.

## 1. Official requirements

Public GitHub repository · Aevum blockchain integration evidence (contracts, ERC-8004, QDay dapps) ·
live deployment · video pitch & demo · documentation (problem, architecture, workflows, technology) ·
no malicious code.

## 2. Judging criteria (the harness's seven)

1. **User experience and presentation** 2. **Demo clear, verifiable on-chain** 3. **Comprehensive
documentation** 4. **Innovation and originality** 5. **Technical quality and platform integration**
6. **Real-world utility and market potential** 7. **Safety, trust and controls**.

## 3. The v2.3 claims to verify

For each: **verified / half-true / wrong**, with file:line.

1. **A paid body cannot be read by anyone but the paying session.** The `charge` signature is public
   calldata; a re-download now needs a fresh `Refetch(sessionId, orderId, issuedAt)` proof from the
   session key, the settlement record must name that same session, and a *different* session on the
   same tab gets 403 (`server/app.py::_redownload`, `_refetch_ok`; tests:
   `another_session_cannot_read_someone_elses_purchase`, `paid_body_needs_a_fresh_signature…`).
2. **A lost answer is recoverable without paying twice.** `GET <resource>` with only
   `X-PAYMENT-REFETCH` returns the body; if the merchant cached nothing, it rebuilds the answer from
   `receiptOf(sessionId, orderId)` (test `recovery_rebuilds_a_body_whose_answer_was_lost`). The SDK
   raises `SettlementUnknown` carrying the order id when the settling request dies, and
   `client.recover(url, orderId)` finishes the purchase (SDK test `a_lost_response_hands_back_the_order_id`).
3. **Claimed and settled orders survive a restart** (`Quotes._save/_load`, `TAB402_STATE_DIR`;
   tests `a_settled_order_survives_a_restart`, `an_unused_quote_is_not_persisted`).
4. **Fees are paired per charge.** `/api/verify` pairs each `Charged` with its own `FeePaid`
   (session + payee, log order); `/api/state` and `receipt_split` consume each fee row once, so two
   charges in one transaction keep their own fee and net (test
   `two_charges_in_one_transaction_each_get_their_own_fee`).
5. **The v2 economics and identity gate are real on chain** — 97/3 split inside the settlement
   (`feeBps` 300 live, cap 500, event `FeePaid`, `receiptOf`), payee registry gate
   (`PayeeNotRegistered`, preview code 11) with a live `PayeeRegistry` and an `ERC8004IdentityAdapter`
   (`ownerOf` + `getAgentWallet`, failing closed). Aevum testnet has no ERC-8004 registry; the docs say
   so and the adapter is what a chain with one would use.
6. **Numbers match reality** — 78 contract / 47 server / 21 SDK tests, measured gas (257,286 root,
   277,441 delegated), addresses, and the ~3 tUSD8 judging budget.
7. **Docs match the build** — no leftover v1 values, no claim the code cannot back, `verify_create2.py`
   checks the published v2 deployment when a local state file is absent.

## 4. The field (~125 builds)

Leash (scoped allowances) · Tab (500 calls in 2 txs) · PayWarden (payroll, 4337, 138 tests) · Quire
(AP desk, prompt-injection detection, ERC-8004) · PayStream (streaming + factoring) · Signatory /
ForgeLattice (ML-DSA-65) · AevumGuard / Pay402 / AgentMeter (x402) · Aveify (checkout, 97/3 split).

## 5. Live checks you may run (read-only)

```
curl -s https://tab402.amerb.com/api/state | head -c 6000
curl -s "https://tab402.amerb.com/api/verify?tx=0x26481b4d0035c2958e80a7c3b53ad3b34e8bb64ec889eef467a53aa4f574473f"
curl -s "https://tab402.amerb.com/api/registry?payee=0x32926aBB5bbbbFeCFEdb2b49f7D9AC302378849D"
curl -s -i https://tab402.amerb.com/api/v1/sentiment | head -20
```

Network access is enabled. Do not modify the repository, start servers, run deploy scripts, or spend
money.

## 6. Output

1. **Claim verification** — the seven items, each verified / half-true / wrong, with file:line.
2. **Remaining defects that cost points**, ordered by impact, each naming the criterion it costs.
   If nothing material remains, say so plainly rather than inventing filler.
3. **Scorecard** — seven criteria /10 with one-line justifications and the /70 total.
4. **The three highest-value fixes still worth making** (or "none"), with effort.
5. **Verdict** — top-3 of ~125? top 5? What still blocks a near-perfect score, in one line.

Under 1200 words. Quote the code you read; no padding.
