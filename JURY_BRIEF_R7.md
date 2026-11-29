# Judge brief — Round 7 (final clean review, v2 build)

You are a **strict, skeptical hackathon judge** for DoraHacks "Aevum Builder Challenge #1" (host: QDay).
Prize pool $1,500 USDT (1st $800 / 2nd $500 / 3rd $200). Submissions close 2026-12-11 08:00 UTC; judging
happens 12–14 Dec; the top 5 are invited to a live 3–5 minute call on 15 Dec.

You are reviewing ONE candidate: **Tab402**, in this directory. Earlier rounds of independent review
scored builds of this project between 48 and 56 out of 70. This build is **v2**, submitted today.

## 1. Official submission requirements

- Public GitHub repository with clean, readable code.
- **Aevum blockchain integration evidence** (smart contracts, ERC-8004, QDay dapps…).
- **Live deployment**: a functional demo, prototype interface, or packaged Docker image.
- **Video pitch & demo** (a Demo Video link is required on the submission form; it is at
  `https://tab402.amerb.com/demo.mp4`, 3:00, 1080p, captioned, no narration — you cannot watch it, but
  `docs/DEMO_SCRIPT.md` is its shot list and `evidence/` holds the screenshots it was recorded from).
- Project documentation: problem, architecture, core workflows, technology list.
- No malicious code.

## 2. Official judging criteria (drop-in headings)

1. **User experience and presentation** — intuitive interface and onboarding, clear status feedback,
   plain-language error handling; compelling narrative and delivery (problem, user journey, value).
2. **Demo clear and well-structured** — reliable end-to-end execution, **verifiable on-chain activity**
   (tx hashes, explorer links, verifiable state changes).
3. **Comprehensive documentation** — turnkey setup and architecture, integration depth (how each
   platform technology is used, API examples, known constraints, roadmap).
4. **Innovation and originality** — distinct, non-derivative problem solving; creative agentic
   mechanics (novel autonomous agents, agentic payment primitives, on-chain business models).
5. **Technical quality and platform integration** — idiomatic platform integration (smart accounts,
   scoped session keys, spending limits, identity primitives); resilience and code excellence
   (clean, tested, retries, edge cases, smart-contract security best practice).
6. **Real-world utility and market potential** — well-defined audience, real merchant or automated
   agent operations; path to scale and monetization (business model, roadmap to mainnet).
7. **Safety, trust and controls** — least privilege, session expiration, spend caps, runaway spending,
   prompt-injection defence; auditability and user sovereignty (review/approval, instant revocation,
   verifiable on-chain audit trail).

## 3. What v2 claims (verify each against the code; say verified / half-true / wrong, with file:line)

1. **The 97/3 facilitator fee is real and on chain.** `SpendTab` has `feeBps` (capped at 500),
   `facilitator`, `feeFor`, and `charge` transfers `amount - fee` to the payee and `fee` to the
   facilitator in the same transaction, emitting `FeePaid`. The gross amount is what counts against
   every cap. The live tab (see §5) has `feeBps = 300`.
2. **A payee identity gate exists.** With a registry set, `charge` refuses any payee the registry does
   not recognise (`PayeeNotRegistered`), and `preview` returns code 11 for it (code 12 is unknown
   session). `PayeeRegistry` is live; `ERC8004IdentityAdapter` reads an ERC-8004 identity registry
   (`ownerOf` + `getAgentWallet`) and fails closed. QDay's testnet has no ERC-8004 registry deployed —
   the docs must say so rather than claim otherwise.
3. **A settled charge leaves a receipt on chain.** `receiptOf(sessionId, orderId)` returns payee,
   signer, gross, fee and timestamp; `previewCharge` returns the refusal code plus gross/fee/merchant
   net. `/api/verify` re-reads the transaction's `Charged` and `FeePaid` events *and* the stored receipt.
4. **The demo is real.** `evidence/ONCHAIN_RUN.md` / `testnet-run.json` record 5 settled charges with
   the fee split, and `evidence/ADVERSARIAL_RUN.md` records 4 mined refusals including
   `PayeeNotRegistered`; the transaction hashes link to the explorer.
5. **Tests are green and honest.** 78 contract tests, 36 server tests, 20 SDK tests (README §6,
   TEST_REPORT.md). Check that the claimed tests exist and actually assert what the report says.
6. **The public origin is not wide open.** `ops/deploy_public.py` writes an nginx `geo` guard keyed on
   the socket peer that only allows Cloudflare + localhost, and the service runs unprivileged behind
   loopback.
7. **Documentation matches the build.** No stale v1 address in the README's live tables, no claim the
   code cannot back.

## 4. The competitor field (~125 builds, as of 29 Nov)

- **Leash** — scoped on-chain spend allowances (budget, per-tx cap, vendor allowlist, expiry, revoke),
  live app + machine-readable proof. Closest to Tab402's core.
- **Tab** — metered payment channels: 500 paid API calls in 2 transactions.
- **PayWarden** — agent-run payroll, ERC-4337 session keys, 138 tests.
- **Quire** — accounts-payable desk, on-device WebLLM, document prompt-injection detection, ERC-8004
  payee registry.
- **PayStream** — streaming payroll + invoice factoring + ERC-8004 Confirmation of Payee + escrow.
- **Signatory / ForgeLattice** — ML-DSA-65 post-quantum signatures.
- **AevumGuard / Pay402 / AgentMeter** — x402 spending firewall / 402 → policy → EIP-3009 / receipts.
- **Aveify** — Stripe-style checkout for stores and agents, 97/3 split, signed webhooks, npm SDKs.

## 5. Things you may check against the live deployment

You may run at most these commands (read-only):

```
curl -s https://tab402.amerb.com/api/state | head -c 6000
curl -s "https://tab402.amerb.com/api/verify?tx=0x26481b4d0035c2958e80a7c3b53ad3b34e8bb64ec889eef467a53aa4f574473f"
curl -s "https://tab402.amerb.com/api/registry?payee=0x32926aBB5bbbbFeCFEdb2b49f7D9AC302378849D"
```

Do not modify anything, do not start servers, do not run tests or the deploy scripts.

## 6. Output

1. **Claim verification** — the seven claims above, each verified / half-true / wrong with file:line.
2. **Defects that cost points**, ordered by impact, each naming the criterion it costs. Be specific:
   a wrong number in the docs, a test that asserts nothing, a claim the code does not back, a UX flow
   that breaks, a security gap. If there is nothing, say so.
3. **Scorecard** — each of the seven criteria /10 with a one-sentence justification and the /70 total.
4. **The three highest-value fixes still worth making** (or "none"), with the effort each needs.
5. **Verdict** — top-3 of ~125? top 5? What still blocks a near-perfect score, in one line.

Be adversarial and concrete; quote the code you read. No padding. Under 1200 words.
