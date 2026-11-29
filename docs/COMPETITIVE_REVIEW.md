# Competitive scan — Aevum Builder Challenge #1 (2026-11-29)

The organizer's build wall (`dorahacks.io/hackathon/qday/build`) is hidden while builds are being
reviewed, so this scan enumerates the public DoraHacks build directory with three searches
(`tUSD8`, `Aevum`, `QDay`) and reads each build's public JSON. Counts are as of 2026-11-29, roughly
twelve days before the 11 Dec deadline.

**125 builds** were found. What the field looks like:

| signal | builds | share |
|---|---|---|
| public GitHub repo | 123 | 98% |
| demo video link | 121 | **97%** |
| live demo URL | 76 | 61% |
| a real transaction hash in the description | 60 | 48% |
| links the Aevum explorer | 57 | 46% |
| states a test count | 25 | 20% |
| talks about invoices | 70 | 56% |
| talks about escrow | 42 | 34% |
| scoped session keys / spend caps | 30 | 24% |
| x402-style 402 payments | 21 | 17% |
| hierarchical delegation | 6 use the word — **none implement a child budget bounded by its parent** | — |

The lesson is not that the field is weak; it is that the *generic* pitch is crowded. Several strong
builds land on ground near Tab402, and each of them does one thing better than we did at the start:

| build | idea | what it does better |
|---|---|---|
| **Leash** | scoped on-chain spend allowances: budget, per-tx cap, vendor allowlist, expiry, one-tx revoke | a public live app plus a machine-readable `proof.json`; the cleanest statement of the allowance idea we also use |
| **Tab** | metered payment channels: 500 paid API calls settled in 2 transactions via off-chain signed vouchers | a far better cost/latency story per call |
| **PayWarden** | agent-run payroll with ERC-4337 scoped session keys, policy caps and soulbound payslips | 138 tests and much deeper ERC-4337 integration |
| **Quire** | accounts-payable desk with on-device WebLLM, document-level prompt-injection detection, ERC-8004 payee registry | the sharpest framing of what an agent must not be allowed to do |
| **PayStream** | streaming payroll + LP invoice factoring + ERC-8004 confirmation of payee + milestone escrow + session keys | breadth and platform-native primitives |
| **Signatory** | batch supplier bills approved with one ML-DSA-65 post-quantum signature, settled through the unmodified QDay Starter Kit Checkout | real post-quantum integration on a post-quantum-branded chain |
| **ForgeLattice Pay** | ML-DSA-65 key commitment and domain-separated authorization for tUSD8 | a purpose-built PQ crypto library |
| **AevumGuard** | on-chain spending firewall for x402 agents, session caps, human approval | a compact, legible "firewall" story |
| **Pay402** | 402 → on-chain policy check → EIP-3009 → relayer, and the agent may refuse | the simplest telling of the same flow |
| **AgentMeter** | x402 pay-per-request with an on-chain receipt proving delivery, npm SDK and a public playground | developer packaging |
| **Aveify** | Stripe-style checkout for stores and agents, 97/3 split, signed webhooks, React/Node SDKs | a business model and distribution — until v2, its 97/3 split was implemented on chain while ours was a slide |
| **AEVUM NEXUS** | a "post-quantum spatial payment OS": 48 functions, 19 events, 7/7 Hardhat tests, an animated node-graph UI | first-glance presentation |

## Where Tab402 actually differs

1. **A budget tree, not a budget.** A session can open a narrower child, a child can open another
   (depth 4), and `charge` checks and debits every ancestor at settlement. A sub-agent cannot
   outspend the agent that hired it, and that is enforced by the contract, not by the client.
   None of the 125 builds does this.
2. **Refusals that name the failing session.** `preview()` returns a code and
   `status()` names *which* session in the chain refused, so the UI can say "agent B is fine, but
   agent A has 0.25 left in its window" instead of "execution reverted".
3. **Constant-cost revocation of a whole subtree.** One flag; descendants are refused at charge
   time because their chain contains an inactive session (30,764 gas in the recorded run).
4. **Evidence a judge can open.** 12 transactions in the main run (deployment, 5 settled charges,
   revoke, withdraw), 4 more in the adversarial run that are *mined refusals*
   (`PerChargeCapExceeded`, `PayeeNotAllowed`, `PayeeNotRegistered`, `SessionInactive`), 79 Foundry
   tests including fork tests against the real tUSD8, and a documented review.
5. **Revenue and identity are on chain, not in the pitch.** Since v2 the tab splits every settlement
   97/3 (`feeBps`, `FeePaid`, a separate facilitator address) and refuses any payee its identity
   registry does not know (`PayeeNotRegistered`, an `ERC8004IdentityAdapter` for a real ERC-8004
   registry). That answers the two strongest competitor claims — Aveify's 97/3 business model and
   Quire's ERC-8004 payee registry — inside the settlement path, where a judge can check them.

## What this changed in the submission

- The pitch moved from "capped, expiring, revocable session keys" (Leash, AevumGuard and Pay402
  already own that sentence) to **hierarchical delegation and cascade revocation**.
- v2 closed the two gaps this scan named as "what they do better": the 97/3 split is now a contract
  feature with a live fee-earned figure, and payee identity is enforced at settlement through a
  registry plus an ERC-8004 adapter.
- We added a public `Dockerfile` and `.env.example` because a judge has to be able to run it.
- Server fixes T11–T15 in [`AUDIT_REPORT.md`](AUDIT_REPORT.md) came out of this scan.
- `ops/adversarial_run.py` now proves on chain what the polite local guard used to assert.
