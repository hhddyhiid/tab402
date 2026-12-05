# Tab402 — submission (Aevum Builder Challenge #1)

Deadline: **11 Dec 2026, 16:00 HKT (08:00 UTC)**. Demo Day: 15 Dec 2026, 14:00 HKT.
Prize pool: $1,500 USDT (1st $800 / 2nd $500 / 3rd $200).

Everything the challenge asks for is in this repository and live on chain 44005.

## 1. What the submission needs, and where it is

| Requirement (from the official page) | Status | Where |
|---|---|---|
| Public GitHub repository with clean, readable code | **public** | <https://github.com/hhddyhiid/tab402> |
| Aevum blockchain integration evidence | **done on chain** | factory `0xf912a44d8A765C4136B0bE2547FA6fB1f345A3f3`, tab `0x5fC5AD048bB091A8Ba25110791a78D5Fb30ce6Ff`, registry `0xacB563f05BBC2caE4D237a9027eA75CEed96EF24`; 6 `Charged` + 6 `FeePaid` settlements, 5 mined refusals in `evidence/V3_RUN.md` (price mismatch, unpublished resource, over-cap, tightened cap, revoked ancestor), plus 3 more for the unregistered payee, the unissued session and the sibling overdraw — all in README §1, §1a, §1b and `evidence/v3-run.json` |
| Live deployment / working demo | **live** | <https://tab402.amerb.com> — dashboard and the 402 merchant API against the funded tab; `Dockerfile` packages the same server |
| Project documentation | done | `README.md`, `docs/ARCHITECTURE.md`, `docs/AUDIT_REPORT.md`, `TEST_REPORT.md`, `sdk/README.md` |
| Video pitch and demo (required field) | **recorded** (3:43, 1080p, captioned, no narration) | <https://tab402.amerb.com/demo-v3.mp4> (also [`docs/tab402-demo.mp4`](tab402-demo.mp4)), script in `docs/DEMO_SCRIPT.md` |
| No malicious code | n/a | — |

## 2. Fields to paste into DoraHacks

**Name:** Tab402 — spending tabs for AI agents

**One-liner:** Give an AI agent a budget, not your wallet.

**Short description (≤ 500 chars):**
> Tab402 gives an AI agent a *budget*, not a wallet. The owner deposits tUSD8 once into a `SpendTab`;
> the agent signs EIP-712 charges that the contract checks against per-charge, per-window and
> lifetime caps, expiry, a payee allowlist and a payee identity registry before any token moves.
> Agents can delegate a narrower sub-budget — a child can never outspend its parent, and one
> constant-cost revocation cuts off the whole subtree. Every settlement splits 97/3 between the
> merchant and the tab's facilitator inside the same transaction, and leaves a receipt on chain.
> The merchant relays so the agent needs no gas. Live on QDay Aevum with a three-line buyer SDK and a
> ten-line merchant middleware, 86 contract tests (six of them invariants over a fuzzed handler) and
> 171 off-chain tests (257 in total).

**Tags:** stablecoin payments, AI agents, account abstraction (ERC-1271), ERC-8004, x402-style 402,
facilitator fee, Solidity, QDay, Aevum, developer SDK

**Track / category:** Payments & agentic commerce (as offered by the host)

**Links to fill in:** repository `https://github.com/hhddyhiid/tab402` · live demo
`https://tab402.amerb.com` · video `https://tab402.amerb.com/demo-v3.mp4` (or upload
`docs/tab402-demo.mp4` itself).

## 3. The demo video (3:43)

| Time | What it shows |
|---|---|
| 0:00 | Title: *give an AI agent a budget, not your wallet* |
| 0:06 | The lab with no wallet: seven `previewCharge()` questions to the live contract, each with a mined transaction — including a sibling refused by its parent |
| 0:22 | The delegation tree read from chain: the root session (agent A) and the narrower child it delegated (agent B) |
| 0:30 | Agent B buys a 0.20 call: 402 challenge → policy → signature → relayed settlement → receipt with the 97/3 split |
| 0:47 | `GET /api/export/contract`: the ledger's field names, CSV columns, status codes and invariants |
| 0:53 | `GET /api/export`: 41 charges, gross 7.259000, fee 0.217770, net 7.041230 tUSD8, no unmatched fee rows |
| 1:03 | The same CSV opened as a sheet: one row per charge, totals that are the sums of the rows |
| 1:14 | A policy template refused because it is wider, longer and richer than its parent — each field named |
| 1:25 | The sibling overdraw on the explorer: block 4,720,934, **Failed**, `TotalCapExceeded(17, 100000, 500000)` |
| 1:37 | One payment buys one resource: the SDK's shop, two routes at one price, a 403 on the one not paid for |
| 1:49 | The ten-line merchant integration |
| 1:58 | The live 402 challenge from `/shop/signal` |
| 2:04 | `/api/verify` re-reading the receipt and both events from chain |
| 2:47 | Closing card: 335 tests, live URLs, the on-chain menu, 97/3 |

Every payment and refusal in the video is a real chain-44005 interaction. The screenshots in
`evidence/` come from the same live deployment.

## 3b. Verifying it independently

| What to check | How |
|---|---|
| A payment really happened | `GET /api/verify?tx=<hash>` (or the box above the receipt table) — the server re-reads the receipt from chain 44005, decodes the `Charged` **and** `FeePaid` events, re-reads `receiptOf(sessionId, orderId)`, and ignores events from any other contract |
| A stranger can pay | `curl 'https://tab402.amerb.com/demo/buy?agent=b&resource=/api/v1/sentiment'` — no token; `evidence/anonymous-run.json` records a settled purchase and the over-cap refusal next to it |
| The fee is real | the tab's `feeBps()` is 300 and the facilitator's balance equals the sum of its `FeePaid` events (`evidence/testnet-run.json → flows.v2.fee`) |
| The payee gate is real | `GET /api/registry?payee=0x…` returns `registered: true/false`; `evidence/ADVERSARIAL_RUN.md` shows a signed charge to an unregistered address mined with `status 0` |
| The tab matches this source | `python3 ops/verify_create2.py` → `MATCH` (`evidence/verify-create2.txt`) |
| The code passes its tests | `make test-all` — 86 contract tests, 105 server tests, 28 SDK tests |
| The live state | `GET /api/state` — untouched by the dashboard |

## 4. Contract verification

The Aevum explorer's verifier is not working yet (QDay's starter kit documents this). Until it is,
the submission includes the exact source and commit, and the README lists every deployed address.
The CREATE2 address is reproducible from the source, which is the strongest check available today:

```bash
cd contracts && forge build && cd ..
python3 ops/verify_create2.py
# creation code hash: 0xa43b7cb0cdc3daf8aba3679ec25ad7eafe88269056cbf5cd4331e3232adeace2
# computed tab:       0x5fc5ad048bb091a8ba25110791a78d5fb30ce6ff
# deployed tab:       0x5fC5AD048bB091A8Ba25110791a78D5Fb30ce6Ff
# MATCH
```

The full output of the last run is in `evidence/verify-create2.txt`. When the verifier returns:

```bash
cd contracts
forge verify-contract 0x5fC5AD048bB091A8Ba25110791a78D5Fb30ce6Ff src/SpendTab.sol:SpendTab \
  --chain-id 44005 --verifier blockscout --verifier-url https://explorer-test.qday.info/api/ \
  --constructor-args $(cast abi-encode "constructor(address,address)" \
      0x456569838f1d43009A91ebA4263147Afd7233483 \
      0xA903d243889f868D39b8C57dE309355F95ee9F11)
```

## 5. Reproduce it yourself

```bash
make build test          # 86 contract tests (unit, fuzz, invariants)
make test-fork           # 3 fork tests against live Aevum state
make test-py             # 105 merchant-server tests + 28 SDK tests, no chain needed
make demo                # end-to-end run on a local Aevum fork
make serve               # API + dashboard on http://127.0.0.1:8402
docker build -t tab402 . && docker run --rm -p 8402:8402 --env-file .env tab402
```

A judge can also pay the live demo with the SDK:

```bash
TAB402_SESSION_KEY=<any funded session key> TAB_ADDRESS=0x5fC5AD048bB091A8Ba25110791a78D5Fb30ce6Ff \
python3 sdk/tab402_client.py https://tab402.amerb.com/api/v1/sentiment --session 11 --max-price 0.25
```

## 6. Repository hygiene

`secrets/`, `.env*` and `contracts/out/` are git-ignored. The owner key in `secrets/deployer.txt`
controls the deployed tab, so it is never committed and never appears in a screenshot. The fee
collector key is generated into the same git-ignored file. `contracts/lib/` (OpenZeppelin +
forge-std) is vendored so a clone builds without submodule steps; `lib/abi/` holds the checked-in
ABIs so the server runs without a Foundry build.

## Review

The contracts, merchant server, agent client and dashboard went through nine independent review
passes — separate models reading the code, the tests and the live deployment — and a blind comparison
against every other submission in the field. Every finding was reproduced locally before it was acted
on; the fixes are in this build, which is the deployment listed above. See `docs/AUDIT_REPORT.md`.

## What the last review round changed

The previous submitted build was a working v1 that judges scored on substance but flagged two
gaps: the 97/3 split was described but not implemented, and a payee only had to pass the optional
allowlist. v2 implements both on chain (`feeBps`/`facilitator`/`FeePaid`, `PayeeRegistry` +
`ERC8004IdentityAdapter`, `PayeeNotRegistered`), adds the on-chain receipt (`receiptOf`) and
`previewCharge`, and re-issues sessions with 30-day / 28-day lifetimes so the judging window is
covered.
