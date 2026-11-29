# Tab402 — submission checklist (Aevum Builder Challenge #1)

Deadline: **11 Dec 2026, 16:00 HKT (08:00 UTC)**. Demo Day: 15 Dec 2026, 14:00 HKT.
Prize pool: $1,500 USDT (1st $800 / 2nd $500 / 3rd $200).

Everything below is prepared. **Nothing has been submitted, registered or published** — the
DoraHacks account, the public repository and the submission itself are the account holder's
decision, and DoraHacks' terms require a minor to participate with a parent or guardian's
permission and direct supervision.

## 1. What the submission needs, and where it is

| Requirement (from the official page) | Status | Where |
|---|---|---|
| Public GitHub repository with clean, readable code | ready to push | this folder (`contracts/`, `server/`, `agent/`, `web/`, `ops/`, `lib/`, `docs/`, `evidence/`) |
| Aevum blockchain integration evidence | **done on chain** | factory `0x5dD71BbaFeB36CF99D221303D8509C75735081aC`, tab `0xEcdc7Ccb888E2737a5a2853fa8ddab44B27179a5`, 5 `Charged` receipts (see README table) |
| Live deployment / working demo | runs locally with `make serve`; full flow reproducible with `make testnet` and `make demo` | `server/`, `web/`, `ops/` |
| Project documentation | done | `README.md`, `docs/ARCHITECTURE.md`, `TEST_REPORT.md` |
| Video pitch and demo | script ready, recording pending | `docs/DEMO_SCRIPT.md` |
| No malicious code | n/a | — |

## 2. Repository fields to paste into DoraHacks

**Name:** Tab402 — spending tabs for AI agents

**One-liner:** A stablecoin account you can hand to an AI agent without handing it your money.

**Short description (≤ 500 chars):**
> Tab402 lets a user deposit tUSD8 once and give an AI agent a capped, expiring, revocable session
> key instead of a wallet. Every payment is an EIP-712 signed charge that the contract checks
> against per-charge, per-window and lifetime limits before any token moves. Agents can delegate a
> narrower budget to other agents, and the merchant relays settlement so the agent needs no gas.
> Live on QDay Aevum testnet with real tUSD8.

**Tags:** stablecoin payments, AI agents, account abstraction, x402, Solidity, QDay, Aevum

**Track / category:** Payments & agentic commerce (as offered by the host)

## 3. Publish the repository (the account holder's action)

The folder contains `secrets/` and `.env.demo`; both are excluded by `.gitignore` and must never
be committed.

A local commit already exists (781 files, no secrets staged):

```bash
cd build/dorahacks-aevum/tab402
git log --oneline            # 7761a1e Tab402: spending tabs for AI agents
git remote add origin git@github.com:<account>/tab402.git
git push -u origin main
```

Before pushing, check:

```bash
git status --porcelain | grep -E 'secrets/|\.env' || echo "no secrets staged"
```

The owner key in `secrets/deployer.txt` also controls the deployed tab; publishing it would let
anyone charge up to the remaining policy caps. Keep it out of the repository.

## 4. Contract verification

The Aevum explorer's verifier is not working yet (QDay's starter kit documents this). Until it
is, the submission includes the exact source and commit, and the README lists every deployed
address. When the verifier returns:

```bash
cd contracts
forge verify-contract 0xEcdc7Ccb888E2737a5a2853fa8ddab44B27179a5 src/SpendTab.sol:SpendTab \
  --chain-id 44005 --verifier blockscout --verifier-url https://explorer-test.qday.info/api/ \
  --constructor-args $(cast abi-encode "constructor(address,address)" \
      0x456569838f1d43009A91ebA4263147Afd7233483 \
      0xA903d243889f868D39b8C57dE309355F95ee9F11)
```

## 5. Recording the demo video

Follow `docs/DEMO_SCRIPT.md` (3:15 of content). Record with the dashboard full-screen and the
explorer in a second window. Everything shown must be a live read from chain 44005 — the recorded
run in `evidence/` is the fallback, not the primary material.

## 6. What is still open

1. Account holder's DoraHacks registration (age verification may apply; parent/guardian consent
   is required by the platform terms for minors).
2. Public repository creation and push.
3. Video recording.
4. Final submission through the DoraHacks challenge page.

The engineering work — contracts, tests, live run, dashboard, agent, merchant API and docs — is
complete and verified on chain.

## Audit

The contracts, merchant server, agent client and dashboard were reviewed by two independent
external models (XingChi `gpt-6.1-sol` and Google `gemini-4-hydrogen-xhigh` via Antigravity) plus
a self-review round. Every finding was reproduced locally before it was acted on; the fixes are in
this build, which is the deployment listed above. See [`AUDIT_REPORT.md`](AUDIT_REPORT.md).
