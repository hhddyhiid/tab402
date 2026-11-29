# Tab402 — spending tabs for AI agents

**A stablecoin account you can hand to an AI agent without handing it your money.**

> A boss funds one tab → a director agent gets a capped budget → the director hands a smaller budget
> to a helper agent. Nobody can overspend what they were given, nobody can pay outside the allowlist,
> and one switch cuts the whole tree — enforced by the contract, not by the agents' good behaviour.

Tab402 lets a user deposit tUSD8 once into a `SpendTab` contract and give an agent a *scoped
session key* instead of the balance. Every payment the agent makes is an EIP-712 signed
"charge" that the contract checks against the session's policy — per-charge cap, per-window
budget, lifetime budget, expiry and payee allowlist — before a single token moves. A session can
delegate a narrower sub-session to another agent, and a child can never outspend the key that
delegated to it. The owner can revoke any session instantly; unspent money is always withdrawable.

The merchant side is an **x402-style pay-per-request API**: an unpaid call returns
`402 Payment Required` with the accepted terms, the agent answers with a signed charge, the
merchant relays it on chain (so the agent needs no gas) and returns the data with a receipt.
The three paid resources sell **real chain analytics**, not placeholder data: tUSD8 flow over recent
blocks, the network's settlement cadence plus this tab's own charges, and the paying session's
budget runway at its current burn rate — a judge can compare them against the explorer.

Built for the **Aevum Builder Challenge #1** (QDay, stablecoin payments on Aevum testnet, tUSD8).

| | |
|---|---|
| **Live demo** | <https://tab402.amerb.com> — dashboard + 402 merchant API on chain 44005, funded and live; anyone can press "Agent A / Agent B", the owner switches need the demo token |
| **Demo video** (2:34, 1080p, captioned) | <https://tab402.amerb.com/demo.mp4> · [`docs/tab402-demo.mp4`](docs/tab402-demo.mp4) |
| **Python SDK** | `Tab402Client(private_key, tab_address, session_id=None).fetch(url)` — it finds the key's live session — [§5](#python-sdk) |
| **Repository** | <https://github.com/hhddyhiid/tab402> |

---

## 1. Live on QDay Aevum testnet (chain 44005)

Everything below is real: real tUSD8, real transactions, real explorer pages. This deployment is
the reviewed build described in [`docs/AUDIT_REPORT.md`](docs/AUDIT_REPORT.md).

| Item | Address |
|---|---|
| `SpendTabFactory` | [`0x5dD71BbaFeB36CF99D221303D8509C75735081aC`](https://explorer-test.qday.info/address/0x5dD71BbaFeB36CF99D221303D8509C75735081aC) |
| Owner's `SpendTab` (CREATE2) | [`0xEcdc7Ccb888E2737a5a2853fa8ddab44B27179a5`](https://explorer-test.qday.info/address/0xEcdc7Ccb888E2737a5a2853fa8ddab44B27179a5) |
| tUSD8 (official) | [`0x456569838f1d43009A91ebA4263147Afd7233483`](https://explorer-test.qday.info/address/0x456569838f1d43009A91ebA4263147Afd7233483) |
| Owner | `0xA903d243889f868D39b8C57dE309355F95ee9F11` |
| Agent A (session 1, root) | `0x32926aBB5bbbbFeCFEdb2b49f7D9AC302378849D` |
| Agent B (session 2, delegated by A) | `0xE2C04086a2688bae81f9f528CD273632362130e9` |
| Merchant (relayer + payee) | `0x9fc008E16F826Db6dA94671925C4412231277720` |

### The end-to-end run

| Step | Transaction |
|---|---|
| Create the owner's tab (CREATE2) | [`0x60118210…0531b`](https://explorer-test.qday.info/tx/0x60118210d1a08c86b507e6a85402a3fd729c59a9bcc75eb5e62a6d61ba70531b) |
| Fund agent A with 0.05 tQDAY (session admin only) | [`0x1e9c6282…8ada5`](https://explorer-test.qday.info/tx/0x1e9c628217692c6236534abc0fa0659dc91ba8e982fff80fae6793c5d6e8ada5) |
| Fund the merchant relayer (gas float) | [`0xcdeef3e3…a833f3f`](https://explorer-test.qday.info/tx/0xcdeef3e368b87705d46cdbcc780daefb500c1e062f867c5647f219a22a833f3f) |
| Approve 1.75 tUSD8 | [`0x6f588263…d9fd5839`](https://explorer-test.qday.info/tx/0x6f588263e9d0d75c39ee020d9746d4cf3599c0e5417c3992785acc09b9fd5839) |
| **Deposit 1.75 tUSD8 into the tab** | [`0xc49e0982…a894fa668`](https://explorer-test.qday.info/tx/0xc49e0982645b34adbdb3d3a663c14e68a844b6f3a43652a553743a9d894fa668) |
| Open root session for agent A (caps 0.50 / 1.50 / 2.00) | [`0x3590cd8a…ad33e277`](https://explorer-test.qday.info/tx/0x3590cd8af5b57cb86a07f258dca19013cfcfd93ba57e3d442db86662ad33e277) |
| Agent A delegates a 0.20-per-charge sub-session to agent B, allowlisted to the merchant in the same call | [`0xe6672367…39ccafbe`](https://explorer-test.qday.info/tx/0xe667236748017f096bea3c58d1bd227b6b070fa8b4e10ed0969073cd39ccafbe) |
| **Charge** — agent A buys `/api/v1/market-signal` (0.25) | [`0xa44c630f…86402518`](https://explorer-test.qday.info/tx/0xa44c630f9c0657e664e6754a65955ae673ee1dcd7550cb87793dfb9986402518) |
| **Charge** — agent A buys `/api/v1/sentiment` (0.20) | [`0x40026165…e2564662`](https://explorer-test.qday.info/tx/0x40026165fb423bbd8e79de06450d5a469f79d102d69074b54eac5d24e2564662) |
| **Charge** — agent A buys `/api/v1/forecast` (0.35) | [`0xd397cb7e…2ce09d175b`](https://explorer-test.qday.info/tx/0xd397cb7ec8e156c92b15d2fec7a3cee1611a3568ae2cefb868c63e2ce09d175b) |
| **Charge** — agent B buys `/api/v1/sentiment` (0.20, debits A's budget too) | [`0xeae66da7…a259079b9b`](https://explorer-test.qday.info/tx/0xeae66da7b0230d529613c6ff341119ebc10070034c96c397d2ab59a259079b9b) |
| **Charge** — replay test, first settlement (0.25) | [`0x0d66dbb3…98c6e3df`](https://explorer-test.qday.info/tx/0x0d66dbb336edd5cc6cc9436ef0afd32b8649d5562f84dfe31c018dbd98c6e3df) |
| Owner revokes the root session (constant cost) | [`0xed59dd33…d93540d`](https://explorer-test.qday.info/tx/0xed59dd335ef7b419d0c1f5402deab3ce6b0a64e2bb1829bd2263e9d55c93540d) |
| Owner withdraws the 0.50 tUSD8 still unspent | [`0x3fa01dfc…a33c97816`](https://explorer-test.qday.info/tx/0x3fa01dfc3bec40e92bc6f7ba666e1091696e5bfa08cfe546b3efad2a33c97816) |

Five charges settled on chain: **1.25 tUSD8** reached the merchant and the owner withdrew the
**0.50 tUSD8** left in the tab, so nothing is stranded. The refusals in the same run never
reached the chain:

| Attempt | Result |
|---|---|
| Agent B buys a 0.25 call (child cap is 0.20) | refused before signing — `amount above the per-charge cap` |
| Same signed payment sent twice | first settles; the retry returns the same receipt and tx hash, no second charge |
| Agent A buys another 0.35 call (window at 1.25 of 1.50) | refused — `window budget exhausted` |
| Agent A buys after the owner revoked | refused — `session revoked (inactive)` |

14 transactions in total, 5 of them `Charged` receipts. Full machine-readable evidence: [`evidence/testnet-run.json`](evidence/testnet-run.json) ·
readable log: [`evidence/ONCHAIN_RUN.md`](evidence/ONCHAIN_RUN.md).

### 1b. The same refusals, made by the contract (adversarial run)

The run above is the polite path: the agent checks first and does not sign, so those refusals never
reach the chain. A judge should not have to take that on trust, so [`ops/adversarial_run.py`](ops/adversarial_run.py)
plays a **rogue key that ignores its guard** and has the merchant relay the charges anyway. Every
refusal below is a mined transaction with `status 0` and a named contract error:

| rogue attempt | contract error | gas | transaction |
|---|---|---|---|
| agent B signs 0.25 against a 0.10 per-charge cap | `PerChargeCapExceeded(4, 250000, 100000)` | 51,234 | [`0xabd829c8…`](https://explorer-test.qday.info/tx/0xabd829c80f5ccebd3c692d30cf2c6d6293e003784e06b7b37936b7bdf163fea3) |
| agent A pays an address that is not on the allowlist | `PayeeNotAllowed(3, 0x…dEaD)` | 48,815 | [`0x2b441d12…`](https://explorer-test.qday.info/tx/0x2b441d1266d42e77f5b7459068c4af30381b5be3b7c21c9b2f3c9fade3601552) |
| agent B keeps spending after its parent was revoked | `SessionInactive(3)` | 60,472 | [`0x75434909…`](https://explorer-test.qday.info/tx/0x7543490972f98d80ba9311e458d64c244337546e21bc8a8ab88a76ee771d094d) |

The same run opens its root session **with** a payee allowlist (the main run opened one without,
which is the correct criticism of it), proves a legitimate child payment debits both levels
(`root 0.10/0.40`, `child 0.10/0.20`), and shows `status()` naming session 3 as the ancestor that
killed session 4. Readable log: [`evidence/ADVERSARIAL_RUN.md`](evidence/ADVERSARIAL_RUN.md).

### The dashboard

![Tab402 dashboard](evidence/ui-dashboard.png)

Both screenshots are of the **live deployment** (<https://tab402.amerb.com>) on chain 44005, taken by
`ops/capture_ui.py` — the payment screenshot is a real 0.20 tUSD8 settlement, not a mock.

Sessions show what is *left* (newest first), a revoked session names the session in its chain that
refused it, and every purchase animates through the five stages of the payment:

![Payment flow](evidence/ui-payment-flow.png)

### Verify it without trusting the merchant

<https://tab402.amerb.com/api/verify?tx=0x742d99dc749a25695225da855054f97068fdc68dced8aefa6be63ea2085e7085>
re-reads that transaction from chain 44005 and decodes its `Charged` event — chain, block, status,
`from`/`to`, gas, the paying session, the amount, the order id and the signer key. The dashboard has
the same box above the receipt table, so a judge can paste any hash they saw in this README, in the
video, or on the explorer and get the raw chain answer instead of our word for it.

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
Charge(uint256 sessionId, address payee, uint256 amount, bytes32 orderId, uint256 deadline, bytes32 memo)
```

signed with EIP-712 (`name: "Tab402 SpendTab"`, `version: "1"`, `chainId`, `verifyingContract`) by
an EOA or an ERC-1271 contract wallet. `orderId` is issued by the merchant in the 402 challenge and
the contract stores it per session, so a signature can be settled exactly once; `memo` must hash to
the resource the payment is for, so a charge cannot be moved to another endpoint.

### The policy

| Field | Meaning |
|---|---|
| `perChargeCap` | largest amount a single charge may move |
| `windowCap` + `epochLength` | budget inside one fixed window (e.g. 1.50 per hour); the window opens at `openSession` and resets every `epochLength` |
| `totalCap` | budget over the whole life of the session |
| `expiresAt` | after this timestamp the session is dead |
| `allowDelegate` | may this session open sub-sessions? |
| `label` | free-form purpose tag, emitted with every event |
| payee allowlist (optional) | if set, the session may only pay listed addresses |

`preview(sessionId, payee, amount)` returns a code (0 ok, 1 inactive, 2 expired, 3 payee,
4 per-charge, 5 window, 6 lifetime, 7 depth, 8 zero payee, 9 zero amount, 10 tab balance,
11 unknown) pointing at the exact session that refused — which
is what lets the UI say *"agent B is fine, but agent A already spent 1.25 of its 1.50 window"*
instead of "execution reverted".

### Delegation as a budget tree

`openSession(key, parent, policy, allowPayees)` is owner-only for a root session and parent-key-only
for a child; the parent (and every ancestor) must be live. Static checks reject a child broader than
its parent (per-charge, window, lifetime, expiry), and `charge` walks the ancestor chain at
settlement time, checking and debiting **every** level. So:

* a child's spend consumes the parent's window and lifetime budget;
* revoking a session is one flag and constant gas; descendants are refused at charge time because
  their chain contains an inactive session, and `status(id)` says which one;
* a delegated key under a revoked or expired ancestor cannot open new sessions;
* depth is capped at 4 (`MAX_DEPTH`); the initial allowlist is capped at 32 entries.

## 4. Security model

| Property | How |
|---|---|
| Agent cannot exceed its mandate | every charge checks per-charge, window and lifetime caps on the whole ancestor chain before transferring |
| Agent cannot drain the tab | funds stay in the contract; only a passing charge moves them, and only to a payee the policy allows |
| Signature cannot be replayed | `orderUsed[sessionId][orderId]`; the merchant also issues and remembers each order id and answers an identical retry with the stored receipt instead of charging again |
| Signature cannot be re-targeted | payee, amount, session and deadline are all inside the EIP-712 struct |
| Malleable signatures rejected | OpenZeppelin `ECDSA.recover` |
| Stale quotes rejected | `deadline` (contract) and a 10-minute ceiling (merchant) |
| Revocation is instant and unilateral | owner may revoke any session; the agent may revoke itself if it thinks it is compromised |
| No lock-up | unspent balance is withdrawable at any time, even with live sessions |
| Reentrancy | `ReentrancyGuard` on `charge`, `deposit` and `withdraw`, checks-effects-interactions ordering, `SafeERC20` |
| Fee-on-transfer tokens | `deposit` credits the measured balance delta, not the requested amount |
| No approvals from the tab | the tab holds its own balance and pays with `transfer`, so there is no allowance for a malicious payee to abuse |
| Least privilege off chain | a production merchant server holds only the relayer key. The **hosted demo** also holds the owner key so the revoke/withdraw buttons work, and those routes refuse anything without `DEMO_ADMIN_TOKEN`; the server will not start in demo mode with an owner key and no token. Set `DEMO_MODE=0` and drop `OWNER_KEY` to run it the way a merchant would |
| Audit trail | `Charged(sessionId, payee, amount, orderId, signer, windowSpent, totalSpent, memo)` plus `SessionOpened`, `SessionRevoked`, `PayeeAllowlisted` |

**Known limits.** The payee list is per session and optional; a session with no allowlist can pay
anyone within its caps (the main run below opened its root session that way; the adversarial run
opens one properly allowlisted). Window accounting is per session, a **fixed window** that opens
at the session's `openSession` timestamp and resets every `epochLength` — two charges around a
boundary can therefore touch `windowCap` twice, still bounded by `totalCap`. Session keys are EOAs
by default; the contract accepts any ERC-1271 wallet (Safe, ERC-4337 account, a post-quantum
wallet) as the key today — see `testContractWalletKeyCanCharge` and the merchant's
`isValidSignature` check, which is gas-bounded and requires the ABI-padded magic like
OpenZeppelin's `SignatureChecker` — and the design deliberately does not require ERC-4337, so any
wallet or script can be the agent.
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
cd contracts && forge build && forge test          # compile + 59 tests
python3 ops/demo.py                                # end-to-end run on a local Aevum fork
python3 ops/testnet_run.py                         # deploy to Aevum testnet and run the flow
python3 ops/adversarial_run.py                     # rogue keys, refused on chain (see §1b)
env $(grep -v '^#' .env.testnet | xargs) python3 server/app.py   # API + dashboard on :8402
```

### Python SDK

Any agent framework that already talks to an EVM chain can pay a Tab402 resource in three lines:

```python
from sdk.tab402_client import Tab402Client

client = Tab402Client(private_key, tab_address)   # finds this key's live session
body = client.fetch("https://tab402.amerb.com/api/v1/market-signal")   # pays, returns the data
```

`client.pay(url)` also returns the receipt and every step of the exchange; `max_price` is a local
ceiling checked before anything is signed, and `PaymentRequired` carries the refused terms. See
[`sdk/README.md`](sdk/README.md).

### Docker

The merchant API and the dashboard also run as a container, which is enough for the "live
deployment" requirement:

```bash
docker build -t tab402 .
docker run --rm -p 8402:8402 --env-file .env tab402
```

`.env` is copied from [`.env.example`](.env.example): every variable the server and the agent read
is listed there, with the deployed tab as the default. With `DEMO_MODE=1` on a public host,
`DEMO_ADMIN_TOKEN` is **required** — the server refuses to start otherwise, and the dashboard picks
the token up from `?token=...`.

### Deploying it publicly

`ops/deploy_public.py` is what runs <https://tab402.amerb.com>: it uploads `server/ web/ lib/ agent/`
to a host, creates a venv, installs the three dependencies, writes a root-only env file (keys included,
`DEMO_ADMIN_TOKEN` generated once into `secrets/public-demo.json`), and installs a systemd unit plus an
nginx server block in front of `127.0.0.1:8402`. `ops/top_up.py` funds the tab and opens a fresh root +
child session pair without redeploying any contract.

Two operational notes from running it:

* Cloudflare's bot filter answers the bare `Python-urllib` user agent with 403; both the SDK and the agent
  send an identifying `User-Agent`, and any ordinary client (curl, requests, fetch) passes.
* The demo token is what protects the owner buttons (`revoke`, `withdraw`) on a public host — the server
  refuses to start in demo mode on a non-loopback address without one.

### Environment variables

| variable | used by | meaning |
|---|---|---|
| `RPC_URL`, `CHAIN_ID` | server, agent, ops | Aevum testnet endpoint and chain id (44005) |
| `TAB_ADDRESS`, `DEPLOY_BLOCK` | server, agent | the deployed `SpendTab` and the block it was created in |
| `MERCHANT_KEY` | server | relayer key: pays gas, receives the tUSD8 |
| `AGENT_A_KEY` / `AGENT_A_SESSION` | server, agent | agent A's session key and session id |
| `AGENT_B_KEY` / `AGENT_B_SESSION` | server, agent | agent B's (delegated) session key and id |
| `DEMO_MODE`, `DEMO_ADMIN_TOKEN` | server | dashboard buy/revoke/withdraw, and the token a public host requires |
| `OWNER_KEY` | server (optional) | only for the demo revoke / withdraw buttons; never needed for payments |
| `HOST`, `PORT`, `NETWORK_NAME` | server | bind address, port, label shown in the dashboard |

`ops/testnet_run.py` needs `secrets/deployer.txt` (a funded test key) and writes
`secrets/testnet-keys.json`, `secrets/testnet-state.json` and `.env.testnet`; all three are
git-ignored. `secrets/deployer.txt` here is the throw-away test wallet funded from the QDay
Discord faucet — it controls the deployed tab, so it is never committed either.

The dashboard (`web/`) is a zero-dependency page served by the merchant API: tab balance, the
session tree with live budget bars, the paid catalogue with "agent A buys / agent B buys"
buttons, the animated payment stepper (challenge → policy → sign → settle → receipt) with the
plain-language refusal and the on-chain
receipts table.

`make demo` writes `evidence/demo-run.json` and `evidence/DEMO_RUN.md`;
`make testnet` writes `evidence/testnet-run.json` and `evidence/ONCHAIN_RUN.md`;
`ops/adversarial_run.py` writes `evidence/adversarial-run.json` and `evidence/ADVERSARIAL_RUN.md`.

## 6. Tests

```
56 tests passed (unit, boundary, permission, failure-rollback, audit regressions, fuzz with 256 runs each)
 3 tests passed (fork of live Aevum: real tUSD8, real EntryPoint, real chain id)
33 tests passed (merchant server: quote binding, replay, pending-tx revert release, ERC-1271, HTTP, verifier)
19 tests passed (Python SDK: strict terms, live-session discovery, preflight)
```

`tests/test_server.py` and `sdk/test_client.py` need no chain and no network beyond localhost:

```bash
python3 tests/test_server.py        # merchant: why a retry is answered, when a quote is released
python3 sdk/test_client.py          # SDK: strict terms, discovery, what the merchant verifies
```

`contracts/test/SpendTab.t.sol` covers deposit/withdraw permissions, every policy limit, window
rollover, replay, signature binding, revocation cascades, delegation limits, the depth cap,
preview-vs-charge agreement, factory determinism, ERC-1271 contract-wallet keys (accepted with the
wallet's signer, rejected with anyone else's) and three fuzz invariants (accounting, lifetime cap,
child never exceeds parent). `contracts/test/fork/AevumFork.t.sol` proves the same contracts
work against the **real tUSD8** on Aevum state, including the merchant-relayed gasless path.
See [`TEST_REPORT.md`](TEST_REPORT.md).

## 7. How it maps to the judging criteria

| Criterion | Where it shows |
|---|---|
| 1. UX and presentation | dashboard with budget bars and plain-language refusals; agent log shows every step of a payment |
| 2. Demo and verifiable on-chain activity | 14 real transactions in the main run, 5 `Charged` receipts, plus 3 **mined refusals** in the adversarial run (§1b), all with explorer links; `evidence/` holds the machine-readable runs |
| 3. Documentation | this README, `docs/ARCHITECTURE.md` (sequence + state machine + failure table), `docs/AUDIT_REPORT.md`, `docs/COMPETITIVE_REVIEW.md`, `docs/DEMO_SCRIPT.md`, `docs/SUBMISSION.md`, the env-var table in §5 and `ops/verify_create2.py` (source ↔ deployment check) |
| 4. Innovation | spending *mandates* with hierarchical delegation (agent sub-contracts part of its budget) instead of a plain checkout template |
| 5. Technical quality and platform integration | Solidity 0.8.24 for Aevum's Shanghai EVM, real tUSD8 (6 dp), EIP-712, agentic payment primitive, 59 contract tests plus 52 off-chain tests (merchant server + Python SDK), merchant relayer so the agent needs no gas |
| 6. Real-world utility | metered API billing for agents: the buyer is a program, the seller is an API, the risk is a leaked key — exactly the product shape QDay is building for. Economics: the merchant keeps 97% and a facilitator earns 3% for relaying, so a $0.25 call costs ~$0.0077 instead of a card's $0.30 fixed fee; a three-line Python **buyer** SDK lets any agent pay for a resource; a merchant-side SDK that turns an endpoint into a paid one is roadmap item 4 (§9) |
| 7. Safety and controls | caps, expiry, allowlist, instant revocation, least privilege, audit events, no lock-up, documented limits |

## 8. Economics: who pays whom

A per-call price has to survive per-call fees. A settled charge is one token transfer inside one
transaction, so the whole payment costs the gas of a `charge` (~0.00014 tQDAY here) instead of a
percentage plus a fixed fee.

| Party | Gets | Pays |
|---|---|---|
| Merchant | **97%** of the charge, straight to its address in the settlement transaction | the settlement gas when it relays its own calls |
| Facilitator | **3%** for relaying and verifying the settlement, which is what makes the agent gasless | the gas it pays to relay |
| Owner | everything unspent, withdrawable at any time | tab administration (deposit, open session) |

With that split a $0.25 API call costs about $0.0077 in fees — against a card processor's
$0.30 fixed fee, which is larger than the payment itself. A merchant can also act as its own
facilitator and keep 100% net of gas, which is exactly what this testnet deployment does: **v1.2
has no fee in the contract** and each charge pays the merchant in full. The 97/3 split is the
facilitator fee model the mainnet v2 settlement wrapper is designed around, not a claim about the
deployed testnet contract.

## 9. Roadmap

1. Session keys as ERC-4337 smart accounts (EntryPoint v0.7 is already deployed on Aevum) so a
   session can be rotated without a new key file.
2. ERC-8004 agent identity attached to sessions, so a merchant can price by agent reputation.
3. x402 facilitator compatibility: settle through QDay's facilitator instead of the merchant's
   own relayer, keeping this contract as the policy layer.
4. A merchant SDK (Node/Python) that turns any HTTP endpoint into a paid resource in ~10 lines.

## 10. Repository layout

```
contracts/          Foundry project: SpendTab.sol, SpendTabFactory.sol, tests, fork tests
server/             merchant API: 402 challenges, verification, settlement, dashboard API
agent/              agent client: reads the challenge, guards locally, signs, pays
sdk/                Python SDK: Tab402Client(private_key, tab, session_id).fetch(url)
web/                dashboard (no build step)
ops/                demo.py (local fork run), testnet_run.py (live run), adversarial_run.py
                    (rogue keys refused on chain), verify_create2.py (source ↔ deployment)
lib/                shared chain helpers (web3, EIP-712 signing, receipts) + the checked-in ABI
tests/              off-chain tests: merchant quote/replay/ERC-1271 behaviour over real HTTP
evidence/           recorded runs (json + markdown) for both the fork and the testnet
docs/               architecture, audit report, competitive review, demo script, submission checklist
```

MIT licensed. Built during the Aevum Builder Challenge #1 build window.
