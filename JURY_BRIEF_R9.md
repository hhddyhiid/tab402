# Judge brief — Round 9 (final clean review, v2.2)

You are a **strict, skeptical hackathon judge** for DoraHacks "Aevum Builder Challenge #1" (host: QDay).
$1,500 USDT (1st $800 / 2nd $500 / 3rd $200). Submissions close 2026-12-11 08:00 UTC; judging 12–14 Dec;
the top 5 get a live 3–5 minute call on 15 Dec.

You are reviewing ONE candidate: **Tab402**, in this directory. Previous independent reviews of this
project scored **51/70** (v2) and **54/70** (v2.1). This build (v2.2) fixes what the last review found.
Verify the fixes, find what still costs points, and score it honestly.

## 1. Official requirements

Public GitHub repository · Aevum blockchain integration evidence (contracts, ERC-8004, QDay dapps) ·
live deployment (demo / prototype / Docker) · video pitch & demo · documentation (problem, architecture,
workflows, technology list) · no malicious code.

## 2. Judging criteria (the harness's seven)

1. **User experience and presentation** — interface/onboarding, status feedback, plain-language errors;
   narrative and delivery.
2. **Demo clear and well-structured** — reliable end-to-end execution, **verifiable on-chain activity**.
3. **Comprehensive documentation** — turnkey setup, architecture, integration depth, API examples,
   known constraints, roadmap.
4. **Innovation and originality** — distinct, non-derivative problem solving; agentic mechanics.
5. **Technical quality and platform integration** — scoped session keys, identity primitives,
   resilience, tests, edge cases, contract security.
6. **Real-world utility and market potential** — audience, workflow fit, monetization, path to scale.
7. **Safety, trust and controls** — least privilege, caps, expiry, runaway spending, prompt injection;
   auditability, revocation, on-chain audit trail.

## 3. What the last review (54/70) found, and what this build claims to have fixed

Verify each: **verified / half-true / wrong**, with file:line.

1. **The pending-settlement delivery bypassed the re-download proof.** Claim: the "already settled /
   settlement pending" branch now requires the same fresh `Refetch` proof as the cached branch, and the
   proof payload is bound to both the order id and the session id (`server/app.py`, `_refetch_ok`,
   `_paid_resource`; tests in `tests/test_server.py::PaymentRequestTest`).
2. **The ERC-1271 re-download check hashed the digest again.** Claim: it now passes
   `encode_typed_data(...).body` (already the EIP-712 digest) straight to `isValidSignature`
   (`server/app.py::_refetch_ok`).
3. **An agent that lost the response had no way to continue without paying again.** Claim: a settled
   body can be fetched with **only** `X-PAYMENT-REFETCH` (order id + session id + a fresh signature, no
   `X-PAYMENT`), and the SDK exposes `Tab402Client.recover(url, order_id)`. Tests cover recovery,
   a wrong key and an unsettled order.
4. **`/api/state` collapsed two charges in one transaction into one fee row.** Claim: fees are keyed by
   (tx, session, payee) and the dashboard shows each charge's own split.
5. **Doc numbers were stale or wrong.** Claim: measured gas in `docs/ARCHITECTURE.md`, the SDK example's
   ceiling, and the off-chain test counts (78 contract / 45 server / 20 SDK) now match reality.
6. **The v2 features are real** — 97/3 split inside the settlement (`feeBps` ≤ 500, `FeePaid`), payee
   registry gate (`PayeeNotRegistered`, preview code 11) with a live `PayeeRegistry` and an
   `ERC8004IdentityAdapter`, on-chain receipts (`receiptOf`, `previewCharge`), and `/api/verify`
   re-reading `Charged`, `FeePaid` and the stored receipt.
7. **Docs match the build** — addresses, numbers, test counts, no claim the code cannot back. (Known and
   documented: Aevum testnet has no ERC-8004 registry, so the live tab uses `PayeeRegistry`.)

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

Network access is available. Do not modify the repository, start servers, run the deploy scripts, or
spend money.

## 6. Output

1. **Claim verification** — the seven items, each verified / half-true / wrong, with file:line.
2. **Remaining defects that cost points**, ordered by impact, each naming the criterion it costs.
   If nothing material remains, say so plainly.
3. **Scorecard** — seven criteria /10 with one-line justifications and the /70 total.
4. **The three highest-value fixes still worth making** (or "none"), with effort.
5. **Verdict** — top-3 of ~125? top 5? What still blocks a near-perfect score, in one line.

Under 1200 words. Quote the code you read; no padding.
