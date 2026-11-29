# Tab402 — submission (Aevum Builder Challenge #1)

Deadline: **11 Dec 2026, 16:00 HKT (08:00 UTC)**. Demo Day: 15 Dec 2026, 14:00 HKT.
Prize pool: $1,500 USDT (1st $800 / 2nd $500 / 3rd $200).

Everything the challenge asks for is in this repository and live on chain 44005.

## 1. What the submission needs, and where it is

| Requirement (from the official page) | Status | Where |
|---|---|---|
| Public GitHub repository with clean, readable code | **pushed** | <https://github.com/hhddyhiid/tab402> |
| Aevum blockchain integration evidence | **done on chain** | factory `0x5dD71BbaFeB36CF99D221303D8509C75735081aC`, tab `0xEcdc7Ccb888E2737a5a2853fa8ddab44B27179a5`, six `Charged` settlements plus three mined refusals across the two recorded runs (README §1 and §1b) |
| Live deployment / working demo | **live** | <https://tab402.amerb.com> — dashboard and the 402 merchant API against the funded tab; `Dockerfile` packages the same server |
| Project documentation | done | `README.md`, `docs/ARCHITECTURE.md`, `docs/AUDIT_REPORT.md`, `docs/COMPETITIVE_REVIEW.md`, `TEST_REPORT.md`, `sdk/README.md` |
| Video pitch and demo (required field) | **recorded** (2:41, 1080p, captioned) | <https://tab402.amerb.com/demo.mp4> (also [`docs/tab402-demo.mp4`](tab402-demo.mp4)), script in `docs/DEMO_SCRIPT.md` |
| No malicious code | n/a | — |

## 2. Fields to paste into DoraHacks

**Name:** Tab402 — spending tabs for AI agents

**One-liner:** Give an AI agent a budget, not your wallet.

**Short description (≤ 500 chars):**
> Tab402 gives an AI agent a *budget*, not a wallet. The owner deposits tUSD8 once into a `SpendTab`;
> the agent signs EIP-712 charges that the contract checks against per-charge, per-window and
> lifetime caps, expiry and a payee allowlist before any token moves. Agents can delegate a narrower
> sub-budget to other agents — a child can never outspend its parent, and one constant-cost
> revocation cuts off the whole subtree. The merchant relays settlement so the agent needs no gas.
> Live on QDay Aevum with a three-line Python SDK and 59 contract tests plus 52 off-chain tests.

**Tags:** stablecoin payments, AI agents, account abstraction (ERC-1271), x402-style 402, Solidity,
QDay, Aevum, developer SDK

**Track / category:** Payments & agentic commerce (as offered by the host)

**Links to fill in:** repository `https://github.com/hhddyhiid/tab402` · live demo
`https://tab402.amerb.com` · video `https://tab402.amerb.com/demo.mp4` (or upload
`docs/tab402-demo.mp4` itself).

## 3. The demo video (2:37)

| Time | What it shows |
|---|---|
| 0:00 | Title: *give an AI agent a budget, not your wallet* |
| 0:09 | Live dashboard on chain 44005 — balances read from the tab |
| 0:16 | The root session (agent A) and the delegated child (agent B) with their budget bars — ids are re-issued for each demo run |
| 0:40 | Agent B buys a 0.20 tUSD8 call: 402 challenge → policy → signature → relayed settlement → receipt |
| 1:00 | Both bars moved: B spent its budget and A's window was debited |
| 1:10 | Agent B tries a 0.35 call against its 0.20 per-charge cap — refused, with the session named |
| 1:22 | The owner revokes the root in one constant-gas transaction |
| 1:32 | Agent A buys again — the tab itself refuses: session revoked |
| 1:43 | Economics: 97% merchant / 3% facilitator, ~$0.0077 on a $0.25 call |
| 1:55 | Three-line SDK and the repository/live URLs |

Every payment and refusal in the video is a real chain-44005 interaction. The screenshots in
`evidence/` come from the same live deployment.

## 3b. Verifying it independently

| What to check | How |
|---|---|
| A payment really happened | `GET /api/verify?tx=<hash>` (or the box above the receipt table) — the server re-reads the receipt from chain 44005 and decodes the `Charged` event, ignoring events from any other contract |
| A stranger can pay | `curl 'https://tab402.amerb.com/demo/buy?agent=b&resource=/api/v1/sentiment'` — no token; the run in `evidence/anonymous-run.json` shows a settled purchase and the over-cap refusal next to it |
| The tab matches this source | `python3 ops/verify_create2.py` → `MATCH` (`evidence/verify-create2.txt`) |
| The code passes its tests | `make test-all` — 59 contract tests, 33 server tests, 19 SDK tests |
| The live state | `GET /api/state` — untouched by the dashboard |

## 4. Contract verification

The Aevum explorer's verifier is not working yet (QDay's starter kit documents this). Until it is,
the submission includes the exact source and commit, and the README lists every deployed address.
The CREATE2 address is reproducible from the source, which is the strongest check available today:

```bash
cd contracts && forge build && cd ..
python3 ops/verify_create2.py
# creation code hash: 0x861604a4…
# computed tab:       0xecdc7ccb888e2737a5a2853fa8ddab44b27179a5
# deployed tab:       0xEcdc7Ccb888E2737a5a2853fa8ddab44B27179a5
# MATCH
```

The full output of the last run is in `evidence/verify-create2.txt`. When the verifier returns:

```bash
cd contracts
forge verify-contract 0xEcdc7Ccb888E2737a5a2853fa8ddab44B27179a5 src/SpendTab.sol:SpendTab \
  --chain-id 44005 --verifier blockscout --verifier-url https://explorer-test.qday.info/api/ \
  --constructor-args $(cast abi-encode "constructor(address,address)" \
      0x456569838f1d43009A91ebA4263147Afd7233483 \
      0xA903d243889f868D39b8C57dE309355F95ee9F11)
```

## 5. Reproduce it yourself

```bash
make build test          # 56 unit tests
make test-fork           # 3 fork tests against live Aevum state
make test-py             # 33 merchant-server tests + 19 SDK tests, no chain needed
make demo                # end-to-end run on a local Aevum fork
make serve               # API + dashboard on http://127.0.0.1:8402
docker build -t tab402 . && docker run --rm -p 8402:8402 --env-file .env tab402
```

A judge can also pay the live demo with the SDK:

```bash
TAB402_SESSION_KEY=<any funded session key> TAB_ADDRESS=0xEcdc7Ccb…79a5 \
python3 sdk/tab402_client.py https://tab402.amerb.com/api/v1/sentiment --session 34 --max-price 0.25
```

## 6. Repository hygiene

`secrets/`, `.env*` and `contracts/out/` are git-ignored. The owner key in `secrets/deployer.txt`
controls the deployed tab, so it is never committed and never appears in a screenshot.
`contracts/lib/` (OpenZeppelin + forge-std) is vendored so a clone builds without submodule steps.

## Review

The contracts, merchant server, agent client and dashboard went through three independent
AI-assisted review rounds plus a mock-judging pass against the ~125 other submissions and a
self-review round. Every finding was reproduced locally before it was acted on; the fixes are in
this build, which is the deployment listed above. See `docs/AUDIT_REPORT.md` and
`docs/COMPETITIVE_REVIEW.md`.
