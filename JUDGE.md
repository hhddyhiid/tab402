# Tab402 in one page — for a reviewer with ten minutes

**What it is.** A stablecoin account for AI agents: the owner funds one tab, hands an agent a
*scoped session key*, and the contract — not the agent, not the merchant — decides what each payment
may do. An agent can sub-contract part of its budget to another agent, and the child can never
outspend the parent. The merchant publishes its price **on chain**, so a charge settles only for a
published resource at exactly its published price.

**Live, on chain 44005.** <https://tab402.amerb.com> · tab
[`0x5fC5…e6Ff`](https://explorer-test.qday.info/address/0x5fC5AD048bB091A8Ba25110791a78D5Fb30ce6Ff) ·
demo video 3:43 <https://tab402.amerb.com/demo-v3.mp4> · repo
<https://github.com/hhddyhiid/tab402>

| criterion | what to look at | where |
|---|---|---|
| **UX / presentation** | a page that asks the live contract nine questions (no wallet, no gas, no test tokens) and pairs each answer with a mined transaction; a price-list panel read from the tab; a delegation tree with live budget bars | <https://tab402.amerb.com/#lab-heading> · `web/` |
| **Demo & verifiable on-chain activity** | 15 settled charges at `PROOF.md`'s block-4,947,875 snapshot (3.002 tUSD8 gross, 0.0901 fee; three more since the demo take, and `/api/export` is the running total) and 9 mined `status 0` refusals, every one linked to the explorer; any hash can be re-read with `ops/verify_chain.py` (stdlib only) or `/api/verify`, and a refusal can be replayed and decoded to the contract's own error | `evidence/PROOF.md` · `evidence/V3_RUN.md` |
| **Documentation** | README (architecture, security table, economics, what changed and why), `docs/ARCHITECTURE.md`, `docs/AUDIT_REPORT.md`, `TEST_REPORT.md` (every test named) | `README.md` · `docs/` |
| **Innovation** | (1) a budget tree enforced at settlement: a child's charge is checked against every ancestor; (2) **an on-chain price list**: the resource key and the exact amount are contract state, so a merchant cannot quote one price and settle another; (3) a 3% facilitator fee split inside the same transfer | `contracts/src/SpendTab.sol` · `testChargeAboveThePublishedPriceIsRefused` · [§1a](README.md#1a-the-price-list-is-on-chain--and-so-is-the-resource) |
| **Technical quality & integration** | EIP-712 charges, ERC-1271 keys, an ERC-8004 identity adapter, on-chain receipts; a buyer SDK (3 lines) and a merchant SDK (10 lines, live at `/shop`); **335 tests** — 105 contract (6 invariants over a fuzzed handler, 19 for the price list) + 230 off-chain; CI green on every push; a fresh clone re-run recorded in `evidence/REPRODUCE.md` | `TEST_REPORT.md` · `.github/workflows/ci.yml` |
| **Real-world utility** | metered API billing for agents where the buyer is a program and the risk is a leaked key; the ledger an accountant can take away (`/api/export` CSV/JSON + a published schema); the fee is revenue on chain, not a slide | `server/audit.py` · `/api/export/contract` |
| **Safety & controls** | per-charge / window / lifetime caps, expiry, payee allowlist, payee identity registry, **price gate**, instant revocation, `tightenSession` (the owner's brake), audit events + on-chain receipts; 36 risks mapped to the test that answers each | `docs/ATTACKS.md` |

**The honest limits.** Everything is on a testnet; nobody pays real money through it yet. The
contract verifies *who* was paid, *how much* and *for which resource key* — it cannot see whether the
merchant delivered good data. The payee registry on this deployment is the operator-curated
`PayeeRegistry`, not a decentralised ERC-8004 registry (the adapter ships and is tested). Depth is
capped at 4, where a settlement measures 237k gas for a 0.20 tUSD8 charge (`evidence/DEPTH_GAS.md`).

**Four commands prove it without trusting me.**

```bash
python3 ops/smoke_public.py       # the live deployment, read-only: page, chain state, menu, a 402, the lab
python3 ops/verify_chain.py       # every hash below, re-read from chain; each refusal replayed to its error
cd contracts && forge test        # 102 unit/fuzz/invariant tests here, 3 more against the live fork
python3 sdk/test_client.py        # the buyer SDK against a merchant it can check
```

`ops/smoke.py --buy` adds a real settlement; it needs a funded session key from `.env.example`.
