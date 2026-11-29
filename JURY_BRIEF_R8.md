# Judge brief — Round 8 (final clean review, v2.1)

You are a **strict, skeptical hackathon judge** for DoraHacks "Aevum Builder Challenge #1" (host: QDay).
$1,500 USDT (1st $800 / 2nd $500 / 3rd $200). Submissions close 2026-12-11 08:00 UTC; judging 12–14 Dec;
the top 5 get a live 3–5 minute call on 15 Dec.

You are reviewing ONE candidate: **Tab402**, in this directory. Two independent reviews of the previous
build scored it **51/70** each, with the same three substantive findings; this build fixes them. Your
job is to verify the fixes, find what still costs points, and score it honestly.

## 1. Official requirements

Public GitHub repository · Aevum blockchain integration evidence (contracts, ERC-8004, QDay dapps) ·
live deployment (demo / prototype / Docker) · video pitch & demo · documentation (problem, architecture,
workflows, technology list) · no malicious code.

## 2. Judging criteria (the harness's seven)

1. **User experience and presentation** — intuitive interface/onboarding, clear status feedback,
   plain-language errors; compelling narrative and delivery.
2. **Demo clear and well-structured** — reliable end-to-end execution, **verifiable on-chain activity**.
3. **Comprehensive documentation** — turnkey setup and architecture, integration depth, API examples,
   known constraints, roadmap.
4. **Innovation and originality** — distinct, non-derivative problem solving; agentic mechanics.
5. **Technical quality and platform integration** — idiomatic platform integration (scoped session keys,
   identity primitives); resilience, tests, edge cases, contract security.
6. **Real-world utility and market potential** — audience, workflow fit, monetization, path to scale.
7. **Safety, trust and controls** — least privilege, caps, expiry, runaway spending, prompt injection;
   auditability, revocation, on-chain audit trail.

## 3. What the two previous reviews found, and what this build claims to have fixed

Verify each: **verified / half-true / wrong**, with file:line.

1. **A paid body could be read by anyone holding the public `charge` signature.** Claim: the merchant
   now also requires `X-PAYMENT-REFETCH`, a short-lived EIP-712 `Refetch(sessionId, orderId, issuedAt)`
   signature from the session key (EOA recover or ERC-1271), and refuses the stored body without it.
   (`server/app.py` `_refetch_ok`, `lib/tab402.py` `sign_refetch`, `sdk/tab402_client.py` `_refetch`,
   `agent/agent.py`, tests `PaymentRequestTest`.)
2. **Claimed/settled orders lived only in memory.** Claim: they (and their receipts) are persisted to a
   state file and reloaded at start-up (`Quotes._save/_load`, `TAB402_STATE_DIR`), so a restart after
   settlement can still deliver the data and answer a retry; tests cover restart durability.
3. **`/api/verify` paired a fee with the wrong charge.** Claim: each charge is paired with its own
   `FeePaid` by session **and payee**, in log order (`verify_receipt`), and a test covers two charges in
   one transaction.
4. **The 97/3 fee is real and on chain** — `feeBps` (≤500), `facilitator`, `FeePaid`, the split inside
   the settlement, gross accounting; the live tab runs `feeBps = 300`.
5. **A payee identity gate exists** — `PayeeNotRegistered` / preview code 11, `PayeeRegistry` live,
   `ERC8004IdentityAdapter` reading `ownerOf` + `getAgentWallet`, failing closed. Aevum testnet has no
   ERC-8004 registry; the docs must say so.
6. **On-chain receipts** — `receiptOf(sessionId, orderId)`, `previewCharge`, `/api/verify` re-reading
   `Charged`, `FeePaid` and the stored receipt.
7. **Docs match the build** — addresses, numbers, test counts (78 contract / 42 server / 20 SDK), no
   stale v1 values, no claim the code cannot back.

## 4. The field (~125 builds)

Leash (scoped allowances, live app + proof.json) · Tab (500 calls in 2 txs) · PayWarden (payroll, 4337,
138 tests) · Quire (AP desk, prompt-injection detection, ERC-8004 registry) · PayStream (streaming +
factoring + ERC-8004) · Signatory / ForgeLattice (ML-DSA-65) · AevumGuard / Pay402 / AgentMeter (x402) ·
Aveify (checkout with a 97/3 split).

## 5. Live checks you may run (read-only)

```
curl -s https://tab402.amerb.com/api/state | head -c 6000
curl -s "https://tab402.amerb.com/api/verify?tx=0x26481b4d0035c2958e80a7c3b53ad3b34e8bb64ec889eef467a53aa4f574473f"
curl -s "https://tab402.amerb.com/api/registry?payee=0x32926aBB5bbbbFeCFEdb2b49f7D9AC302378849D"
curl -s -i https://tab402.amerb.com/api/v1/sentiment | head -20
```

Network access is available in this sandbox. Do not modify the repository, start servers, run the
deploy scripts, or spend money.

## 6. Output

1. **Claim verification** — the seven items above, each verified / half-true / wrong, with file:line.
2. **Remaining defects that cost points**, ordered by impact, each naming the criterion it costs. Be
   concrete: a wrong number, a test that asserts nothing, a claim the code does not back, a broken UX
   path, a security gap. If nothing material remains, say so.
3. **Scorecard** — seven criteria /10 with one-line justifications and the /70 total.
4. **The three highest-value fixes still worth making** (or "none"), with effort.
5. **Verdict** — top-3 of ~125? top 5? What still blocks a near-perfect score, in one line.

Under 1200 words. Quote the code you read; no padding.
