# Tab402 — submission checklist (Aevum Builder Challenge #1)

Deadline: **11 Dec 2026, 16:00 HKT (08:00 UTC)**. Demo Day: 15 Dec 2026, 14:00 HKT.
Prize pool: $1,500 USDT (1st $800 / 2nd $500 / 3rd $200).

The engineering work is complete; three things remain and they belong to the account holder:
**publishing the repository, recording the demo video, and pressing submit.**

## 1. What the submission needs, and where it is

| Requirement (from the official page) | Status | Where |
|---|---|---|
| Public GitHub repository with clean, readable code | ready to push | this folder |
| Aevum blockchain integration evidence | **done on chain** | factory `0x5dD71BbaFeB36CF99D221303D8509C75735081aC`, tab `0xEcdc7Ccb888E2737a5a2853fa8ddab44B27179a5`, 5 `Charged` settlements plus 3 mined refusals (see README §1 and §1b) |
| Live deployment / working demo | runs locally with `make serve`; a `Dockerfile` packages it | `Dockerfile`, `server/`, `web/` |
| Project documentation | done | `README.md`, `docs/ARCHITECTURE.md`, `docs/AUDIT_REPORT.md`, `docs/COMPETITIVE_REVIEW.md`, `TEST_REPORT.md` |
| Video pitch and demo | **script ready, recording pending** | `docs/DEMO_SCRIPT.md` |
| No malicious code | n/a | — |

## 2. Repository fields to paste into DoraHacks

**Name:** Tab402 — spending tabs for AI agents

**One-liner:** A stablecoin account you can hand to an AI agent without handing it your money.

**Short description (≤ 500 chars):**
> Tab402 gives an AI agent a *budget*, not a wallet. The owner deposits tUSD8 once into a `SpendTab`;
> the agent signs EIP-712 charges that the contract checks against per-charge, per-window and
> lifetime caps, expiry and a payee allowlist before any token moves. Agents can delegate a narrower
> sub-budget to other agents — a child can never outspend its parent, and one constant-cost
> revocation cuts off the whole subtree. The merchant relays settlement so the agent needs no gas.
> Live on QDay Aevum testnet with real tUSD8 and 59 tests.

**Tags:** stablecoin payments, AI agents, account abstraction (ERC-1271), x402-style 402, Solidity,
QDay, Aevum

**Track / category:** Payments & agentic commerce (as offered by the host)

## 3. Publish the repository (the account holder's action)

`secrets/` and `.env*` are excluded by `.gitignore` and must never be committed.

```bash
git log --oneline            # local commits only; no remote yet
git remote add origin git@github.com:<account>/tab402.git
git push -u origin main
```

Before pushing:

```bash
git status --porcelain | grep -E 'secrets/|\.env' || echo "no secrets staged"
```

The owner key in `secrets/deployer.txt` also controls the deployed tab: publishing it would let
anyone withdraw the tab's whole balance and drive a session within its caps. Keep it out of the
repository and out of any screenshot.

`contracts/lib/` (OpenZeppelin + forge-std) is vendored; if you prefer submodules, replace the two
directories with `.gitmodules` entries before the first push.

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

When the verifier returns:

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
explorer in a second window. The five beats that matter, in order:

1. Agent A pays for one API call, the stepper walks challenge → policy → sign → settle → receipt.
2. Agent A delegates 0.20 to agent B; agent B pays and **agent A's bar drops too**.
3. A rogue payment (over-cap, or to a non-allowlisted payee) is refused with the session named.
4. The owner revokes the root; agent B's next payment is refused by the contract.
5. The owner withdraws what is left.

Everything shown must be a live read from chain 44005. The recorded runs in `evidence/` are the
fallback, not the primary material.

## 6. What is still open

1. Public repository creation and push.
2. Video recording.
3. Final submission through the DoraHacks challenge page (DoraHacks' terms require a participant
   under 18 to have a parent or guardian's consent and supervision — that is the account holder's
   step, not part of the repository).
4. Optional but worth it: a public URL for the dashboard against a live funded tab
   (`DEMO_MODE=1` + `DEMO_ADMIN_TOKEN`, see README §5).

## Review

The contracts, merchant server, agent client and dashboard were reviewed by several frontier models
in independent rounds, plus a mock-judging pass against the ~125 other submissions, plus a
self-review round. Every finding was reproduced locally before it was acted on; the fixes are in
this build, which is the deployment listed above. See `docs/AUDIT_REPORT.md` and
`docs/COMPETITIVE_REVIEW.md`.
