# Tab402 — spending tabs for AI agents

**A stablecoin account you can hand to an AI agent without handing it your money.**

Tab402 lets a user deposit tUSD8 once into a `SpendTab` contract and give an agent a *scoped
session key* instead of the balance. Every payment the agent makes is an EIP-712 signed
"charge" that the contract checks against the session's policy — per-charge cap, per-window
budget, lifetime budget, expiry and payee allowlist — before a single token moves. A session can
delegate a narrower sub-session to another agent, and a child can never outspend the key that
delegated to it. The owner can revoke any session instantly; unspent money is always withdrawable.

The merchant side is an **x402-style pay-per-request API**: an unpaid call returns
`402 Payment Required` with the accepted terms, the agent answers with a signed charge, the
merchant relays it on chain (so the agent needs no gas) and returns the data with a receipt.

Built for the **Aevum Builder Challenge #1** (QDay, stablecoin payments on Aevum testnet, tUSD8).

---

## 1. Live on QDay Aevum testnet (chain 44005)

Everything below is real: real tUSD8, real transactions, real explorer pages.

| Item | Address |
|---|---|
| `SpendTabFactory` | [`0x02ab78640b6203Bcd9d1b22974c13c38EbBe452e`](https://explorer-test.qday.info/address/0x02ab78640b6203Bcd9d1b22974c13c38EbBe452e) |
| Owner's `SpendTab` (CREATE2) | [`0x238b9Ec92292D89d4b3C9AC7768c24BeC87A4572`](https://explorer-test.qday.info/address/0x238b9Ec92292D89d4b3C9AC7768c24BeC87A4572) |
| tUSD8 (official) | [`0x456569838f1d43009A91ebA4263147Afd7233483`](https://explorer-test.qday.info/address/0x456569838f1d43009A91ebA4263147Afd7233483) |
| Owner | `0xA903d243889f868D39b8C57dE309355F95ee9F11` |
| Agent A (session 1, root) | `0x32926aBB5bbbbFeCFEdb2b49f7D9AC302378849D` |
| Agent B (session 2, delegated by A) | `0xE2C04086a2688bae81f9f528CD273632362130e9` |
| Merchant (relayer + payee) | `0x9fc008E16F826Db6dA94671925C4412231277720` |

### The end-to-end run

| Step | Transaction |
|---|---|
| Faucet: 1 tQDAY (gas) | [`0xf770c056…d2098d17`](https://explorer-test.qday.info/tx/0xf770c056357b42c65ea8a9cdbb7c679b46821f59f033de4193a07612d2098d17) |
| Faucet: 5 tUSD8 | [`0x145ffaa9…5dd88aeb`](https://explorer-test.qday.info/tx/0x145ffaa985f43e2c4abd0ba093767030625200a5b1f4c5311d5316f85dd88aeb) |
| Create the owner's tab (CREATE2) | [`0x1c34ec01…71352082`](https://explorer-test.qday.info/tx/0x1c34ec01d2c0d4e334597238b6ae83d42dcbdcd65d5a685ac5b7866371352082) |
| Fund agent A with 0.05 tQDAY (session admin only) | [`0x4b121f25…b920dad5`](https://explorer-test.qday.info/tx/0x4b121f25de71009553fe07f54df070f3b62f79524eddb5c079836a5db920dad5) |
| Fund the merchant relayer (gas float) | [`0xd116b2b5…022e8a1f`](https://explorer-test.qday.info/tx/0xd116b2b553a7b405f8a36164f5c24e90edc17d318424084c3a74fcf4022e8a1f) |
| Approve 3.00 tUSD8 | [`0x9cdb7ed4…b1e893458`](https://explorer-test.qday.info/tx/0x9cdb7ed4eb7854de09718d4b7228e2c1e1a59f36d7e989d0c861141b1e893458) |
| **Deposit 3.00 tUSD8 into the tab** | [`0x4ae6973a…d2edf60`](https://explorer-test.qday.info/tx/0x4ae6973a2b3919c3e4cd355831e033206da6009ccbfefb5a13135f9a3d2edf60) |
| Open root session for agent A (caps 0.50 / 1.50 / 2.00) | [`0xf95ebc57…d456c3`](https://explorer-test.qday.info/tx/0xf95ebc57e7c576293e76e22ffb118ab272dd71f775f41ce630c6650107d456c3) |
| Agent A delegates a 0.20-per-charge sub-session to agent B | [`0x4f73f812…5d08f2`](https://explorer-test.qday.info/tx/0x4f73f812132928d3d292999eb48355d00cca171ac5503374ae000f461f5d08f2) |
| **Charge** — agent A buys `/api/v1/market-signal` (0.25) | [`0x0a6160c8…b2264`](https://explorer-test.qday.info/tx/0x0a6160c8fa6bf9c505a773a994e44ce013516af87be38e8ef65970d1e6bb2264) |
| **Charge** — agent A buys `/api/v1/sentiment` (0.20) | [`0x74748743…56011b`](https://explorer-test.qday.info/tx/0x747487432575f6a2c738fcc95b43df5ac6d86d17623d7d66c3391b8885d6011b) |
| **Charge** — agent A buys `/api/v1/forecast` (0.35) | [`0x7ecb727d…bd1e61`](https://explorer-test.qday.info/tx/0x7ecb727da637e19133a9b29b7cd1b40c21457cc87e05cf7860a01a20b62d1e61) |
| **Charge** — agent B buys `/api/v1/sentiment` (0.20, debits A's budget too) | [`0x583e1327…b33ca9`](https://explorer-test.qday.info/tx/0x583e1327e7dd4a43d9eac8f84d21e964ec9ba01916e7d85f1f2ae020beb33ca9) |
| **Charge** — replay test, first settlement (0.25) | [`0x6291821f…913ef6`](https://explorer-test.qday.info/tx/0x6291821f1d42635dc6a2c4ee164533e1c349e5935a875136aa31209762913ef6) |
| Owner revokes the root session | [`0xb22af1e3…a4a6490`](https://explorer-test.qday.info/tx/0xb22af1e3761b4bc546d5a6a5d5b507d4243695f20252a0694fcf248ffa4a6490) |
| Owner withdraws 1.00 tUSD8 of unspent budget | [`0x52c6fac0…2e0f8571`](https://explorer-test.qday.info/tx/0x52c6fac0e9053b869fe008581cd5b9c395cbde4317d50403dea2fba52e0f8571) |

Five charges settled on chain: **1.25 tUSD8** reached the merchant, the tab still holds
**0.75 tUSD8**, and the owner has the rest. The refusals in the same run never reached the chain:

| Attempt | Result |
|---|---|
| Agent B buys a 0.25 call (child cap is 0.20) | refused before signing — `amount above the per-charge cap` |
| Same signed payment sent twice | first settles, replay refused — `order already settled` |
| Agent A buys another 0.35 call (window at 1.25 of 1.50) | refused — `window budget exhausted` |
| Agent A buys after the owner revoked | refused — `session revoked (inactive)` |

14 transactions in total, 5 of them `Charged` receipts. Full machine-readable evidence: [`evidence/testnet-run.json`](evidence/testnet-run.json) ·
readable log: [`evidence/ONCHAIN_RUN.md`](evidence/ONCHAIN_RUN.md).

---

## 2. Why this exists

An agent that can call an API also needs to pay for it. Today that means either (a) giving the
agent a funded wallet — one prompt injection and the balance is gone, or (b) a human in the loop
for every call — which defeats the point.

Tab402 makes the *budget* the object instead of the key:

* the agent holds a session key that can only ever produce charges inside its policy;
* the money never leaves the tab until a charge passes every check;
* the user keeps one switch — revoke — that works instantly and needs no cooperation from the
  agent;
* an agent can subcontract part of its budget to another agent and still stay liable for it,
  because the child's charges are bounded by the parent's remaining budget on chain.

## 3. Architecture

```
 owner (user)                 agent A (session 1)             agent B (session 2)
      │                              │                              │
      │ deposit tUSD8                │ sign Charge                  │ sign Charge
      ▼                              │                              │
 ┌─────────────────────────────┐     │                              │
 │ SpendTab (chain 44005)      │◄────┘  EIP-712 signature over       │
 │  balance: tUSD8             │        (sessionId, payee, amount,   │
 │  sessions[1] caps & expiry  │         orderId, deadline)          │
 │  sessions[2] child of 1     │◄─────────────────────────────────── ┘
 │  orderUsed[session][order]  │
 └──────────────┬──────────────┘
                │ charge(...) called by the merchant, who pays the gas
                ▼
 ┌─────────────────────────────┐         ┌──────────────────────────────┐
 │ Merchant API (x402-style)   │◄────────│ Agent budget guard (local)   │
 │ 402 challenge → verify sig  │         │ preview()/remaining() reads  │
 │ preview() → settle → 200    │         │ for a friendly refusal first │
 │ data + X-PAYMENT-RESPONSE   │         └──────────────────────────────┘
 └─────────────────────────────┘
```

**On chain (the trust boundary):** `SpendTab` + `SpendTabFactory`. All policy enforcement,
signature verification, replay protection and fund movement happen here.

**Off chain (convenience only):** the merchant server (price list, 402 challenges, signature
pre-checks, relaying) and the agent's local budget guard. Neither can override the contract;
both only reproduce its answer so the refusal can be explained in plain language.

### The charge

```solidity
Charge(uint256 sessionId, address payee, uint256 amount, bytes32 orderId, uint256 deadline)
```

signed with EIP-712 (`name: "Tab402 SpendTab"`, `version: "1"`, `chainId`, `verifyingContract`).
`orderId` is a random 32-byte value chosen by the buyer; the contract stores it per session, so a
signature can be settled exactly once and never at another payee or amount (both are inside the
signed struct).

### The policy

| Field | Meaning |
|---|---|
| `perChargeCap` | largest amount a single charge may move |
| `windowCap` + `epochLength` | budget inside one rolling window (e.g. 1.50 per hour) |
| `totalCap` | budget over the whole life of the session |
| `expiresAt` | after this timestamp the session is dead |
| `allowDelegate` | may this session open sub-sessions? |
| `label` | free-form purpose tag, emitted with every event |
| payee allowlist (optional) | if set, the session may only pay listed addresses |

`preview(sessionId, payee, amount)` returns a code (0 ok, 1 inactive, 2 expired, 3 payee,
4 per-charge, 5 window, 6 lifetime, 7 depth) pointing at the exact session that refused — which
is what lets the UI say *"agent B is fine, but agent A already spent 1.25 of its 1.50 window"*
instead of "execution reverted".

### Delegation as a budget tree

`openSession(key, parent, policy)` is owner-only for a root session and parent-key-only for a
child. Static checks reject a child broader than its parent (per-charge, window, lifetime), and
`charge` walks the ancestor chain at settlement time, checking and debiting **every** level. So:

* a child's spend consumes the parent's window and lifetime budget;
* revoking a parent deactivates its direct children, and any deeper descendant is still blocked
  because its chain contains an inactive session;
* depth is capped at 4 (`MAX_DEPTH`), so gas stays predictable.

## 4. Security model

| Property | How |
|---|---|
| Agent cannot exceed its mandate | every charge checks per-charge, window and lifetime caps on the whole ancestor chain before transferring |
| Agent cannot drain the tab | funds stay in the contract; only a passing charge moves them, and only to a payee the policy allows |
| Signature cannot be replayed | `orderUsed[sessionId][orderId]`; a second settlement of the same order reverts, and the merchant refuses it before touching the chain |
| Signature cannot be re-targeted | payee, amount, session and deadline are all inside the EIP-712 struct |
| Malleable signatures rejected | OpenZeppelin `ECDSA.recover` |
| Stale quotes rejected | `deadline` (contract) and a 10-minute ceiling (merchant) |
| Revocation is instant and unilateral | owner may revoke any session; the agent may revoke itself if it thinks it is compromised |
| No lock-up | unspent balance is withdrawable at any time, even with live sessions |
| Reentrancy | `ReentrancyGuard` on `charge`, `deposit` and `withdraw`, checks-effects-interactions ordering, `SafeERC20` |
| Fee-on-transfer tokens | `deposit` credits the measured balance delta, not the requested amount |
| No approvals from the tab | the tab holds its own balance and pays with `transfer`, so there is no allowance for a malicious payee to abuse |
| Least privilege off chain | the merchant server holds only the relayer key; the owner key is never on it (`/demo/revoke` is disabled unless `OWNER_KEY` is set locally) |
| Audit trail | `Charged(sessionId, payee, amount, orderId, signer, windowSpent, totalSpent, memo)` plus `SessionOpened`, `SessionRevoked`, `PayeeAllowlisted` |

**Known limits.** The payee list is per session and optional; a session with no allowlist can pay
anyone within its caps. Window accounting is per session and rolls on first use after
`epochLength` (a rolling window, not a calendar day). Session keys are plain EOAs — the design
deliberately does not require ERC-4337 so that any wallet or script can be the agent, and an
Aevum deployment can later swap the key for a smart account without changing the tab.
Contracts are not verified on the Aevum explorer yet (its verifier is offline — QDay's own
starter kit says the same); the exact source and commit are linked in
[`docs/SUBMISSION.md`](docs/SUBMISSION.md).

## 5. Run it

Prerequisites: [Foundry](https://book.getfoundry.sh) and Python 3.10+ with
`web3 eth-account eth-abi`.

```bash
# with make (every target is a one-liner, see Makefile)
make build test demo testnet serve

# without make
cd contracts && forge build && forge test          # compile + 44 tests
python3 ops/demo.py                                # end-to-end run on a local Aevum fork
python3 ops/testnet_run.py                         # deploy to Aevum testnet and run the flow
env $(grep -v '^#' .env.testnet | xargs) python3 server/app.py   # API + dashboard on :8402
```

`ops/testnet_run.py` needs `secrets/deployer.txt` (a funded test key) and writes
`secrets/testnet-keys.json`, `secrets/testnet-state.json` and `.env.testnet`; all three are
git-ignored. `secrets/deployer.txt` here is the throw-away test wallet funded from the QDay
Discord faucet — it controls the deployed tab, so it is never committed either.

The dashboard (`web/`) is a zero-dependency page served by the merchant API: tab balance, the
session tree with live budget bars, the paid catalogue with "agent A buys / agent B buys"
buttons, the step-by-step agent log (including plain-language refusals) and the on-chain
receipts table.

`make demo` writes `evidence/demo-run.json` and `evidence/DEMO_RUN.md`;
`make testnet` writes `evidence/testnet-run.json` and `evidence/ONCHAIN_RUN.md`.

## 6. Tests

```
41 tests passed (unit, boundary, permission, failure-rollback, fuzz with 256 runs each)
 3 tests passed (fork of live Aevum: real tUSD8, real EntryPoint, real chain id)
```

`contracts/test/SpendTab.t.sol` covers deposit/withdraw permissions, every policy limit, window
rollover, replay, signature binding, revocation cascades, delegation limits, the depth cap,
preview-vs-charge agreement, factory determinism and three fuzz invariants (accounting, lifetime
cap, child never exceeds parent). `contracts/test/fork/AevumFork.t.sol` proves the same contracts
work against the **real tUSD8** on Aevum state, including the merchant-relayed gasless path.
See [`TEST_REPORT.md`](TEST_REPORT.md).

## 7. How it maps to the judging criteria

| Criterion | Where it shows |
|---|---|
| 1. UX and presentation | dashboard with budget bars and plain-language refusals; agent log shows every step of a payment |
| 2. Demo and verifiable on-chain activity | 14 real transactions above, 5 `Charged` receipts with explorer links; `evidence/` holds the machine-readable run |
| 3. Documentation | this README, `docs/ARCHITECTURE.md` (sequence + state machine + failure table), `docs/DEMO_SCRIPT.md`, `docs/SUBMISSION.md`, environment spec, deploy block and addresses |
| 4. Innovation | spending *mandates* with hierarchical delegation (agent sub-contracts part of its budget) instead of a plain checkout template |
| 5. Technical quality and platform integration | Solidity 0.8.24 for Aevum's Shanghai EVM, real tUSD8 (6 dp), EIP-712, agentic payment primitive, 44 tests, merchant relayer so the agent needs no gas |
| 6. Real-world utility | metered API billing for agents: the buyer is a program, the seller is an API, the risk is a leaked key — exactly the product shape QDay is building for |
| 7. Safety and controls | caps, expiry, allowlist, instant revocation, least privilege, audit events, no lock-up, documented limits |

## 8. Roadmap

1. Session keys as ERC-4337 smart accounts (EntryPoint v0.7 is already deployed on Aevum) so a
   session can be rotated without a new key file.
2. ERC-8004 agent identity attached to sessions, so a merchant can price by agent reputation.
3. x402 facilitator compatibility: settle through QDay's facilitator instead of the merchant's
   own relayer, keeping this contract as the policy layer.
4. A merchant SDK (Node/Python) that turns any HTTP endpoint into a paid resource in ~10 lines.

## 9. Repository layout

```
contracts/          Foundry project: SpendTab.sol, SpendTabFactory.sol, tests, fork tests
server/             merchant API: 402 challenges, verification, settlement, dashboard API
agent/              agent client: reads the challenge, guards locally, signs, pays
web/                dashboard (no build step)
ops/                demo.py (local fork run), testnet_run.py (live run), fund_fork.py
lib/                shared chain helpers (web3, EIP-712 signing, receipts)
evidence/           recorded runs (json + markdown) for both the fork and the testnet
docs/               architecture, demo script, submission checklist
```

MIT licensed. Built during the Aevum Builder Challenge #1 build window.
