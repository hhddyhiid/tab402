# Tab402 — spending tabs for AI agents

**A stablecoin account you can hand to an AI agent without handing it your money.**

> A boss funds one tab → a director agent gets a capped budget → the director hands a smaller budget
> to a helper agent. Nobody can overspend what they were given, nobody can pay a payee the operator
> has not verified, and one switch cuts the whole tree — enforced by the contract, not by the agents'
> good behaviour. Every settled charge is split inside the contract (97% merchant / 3% facilitator),
> so the tab itself earns.

Tab402 lets a user deposit tUSD8 once into a `SpendTab` contract and give an agent a *scoped
session key* instead of the balance. Every payment the agent makes is an EIP-712 signed
"charge" that the contract checks against the session's policy — per-charge cap, per-window
budget, lifetime budget, expiry, a payee allowlist, **an optional payee identity registry, and an
optional on-chain price list** (a merchant cannot charge a price it never published, and one payment
cannot be moved to another resource) —
before a single token moves. A session can delegate a narrower sub-session to another agent, and a
child can never outspend the key that delegated to it. The owner can revoke any session instantly;
unspent money is always withdrawable.

The merchant side is an **x402-style pay-per-request API**: an unpaid call returns
`402 Payment Required` with the accepted terms, the agent answers with a signed charge, the
merchant relays it on chain (so the agent needs no gas) and returns the data with a receipt. The
price itself is contract state: the merchant publishes `priceOf(payee, keccak256(path))` on the tab,
the buyer reads it there before signing, and the contract settles only at exactly that amount. The
three paid resources sell **real chain analytics**, not placeholder data: tUSD8 flow over recent
blocks, the network's settlement cadence plus this tab's own charges, and the paying session's
budget runway at its current burn rate — a judge can compare them against the explorer.

Built for the **Aevum Builder Challenge #1** (QDay, stablecoin payments on Aevum testnet, tUSD8).

| | |
|---|---|
| **Live demo** | <https://tab402.amerb.com> — dashboard + on-chain price list + 402 merchant API on chain 44005, funded and live; anyone can press "Agent A / Agent B", the owner switches need the demo token |
| **Demo video** (3:43, 1080p, captioned, no narration — it opens with a 46-second one-take live payment) | <https://tab402.amerb.com/demo-v3.mp4> · [`docs/tab402-demo.mp4`](docs/tab402-demo.mp4) |
| **Python SDK** | `Tab402Client(private_key, tab_address, session_id=None).fetch(url)` — it finds the key's live session and quotes the fee split before signing — [§5](#python-sdk) |
| **Repository** | <https://github.com/hhddyhiid/tab402> |
| **One page for a reviewer** | [`JUDGE.md`](JUDGE.md) — the seven criteria, each pointing at the evidence |

---

## 1. Live on QDay Aevum testnet (chain 44005)

Everything below is real: real tUSD8, real transactions, real explorer pages. This deployment is
the reviewed build described in [`docs/AUDIT_REPORT.md`](docs/AUDIT_REPORT.md).

| Item | Address |
|---|---|
| `SpendTabFactory` | [`0xf912a44d8A765C4136B0bE2547FA6fB1f345A3f3`](https://explorer-test.qday.info/address/0xf912a44d8A765C4136B0bE2547FA6fB1f345A3f3) |
| Owner's `SpendTab` (CREATE2, **v3**) | [`0x5fC5AD048bB091A8Ba25110791a78D5Fb30ce6Ff`](https://explorer-test.qday.info/address/0x5fC5AD048bB091A8Ba25110791a78D5Fb30ce6Ff) |
| `PayeeRegistry` (payee identity gate) | [`0xacB563f05BBC2caE4D237a9027eA75CEed96EF24`](https://explorer-test.qday.info/address/0xacB563f05BBC2caE4D237a9027eA75CEed96EF24) |
| Facilitator / fee collector (3%) | [`0xdF84dAFd7a574472223Efd84C2D64B0c0be83e28`](https://explorer-test.qday.info/address/0xdF84dAFd7a574472223Efd84C2D64B0c0be83e28) |
| tUSD8 (official) | [`0x456569838f1d43009A91ebA4263147Afd7233483`](https://explorer-test.qday.info/address/0x456569838f1d43009A91ebA4263147Afd7233483) |
| Owner | `0xA903d243889f868D39b8C57dE309355F95ee9F11` |
| Agent A (root session #3, 30 days) | `0x32926aBB5bbbbFeCFEdb2b49f7D9AC302378849D` |
| Agent B (session #4, delegated by A, 28 days) | `0xE2C04086a2688bae81f9f528CD273632362130e9` |
| Merchant (relayer + payee) | `0x9fc008E16F826Db6dA94671925C4412231277720` |

The tab held **2.59 tUSD8** at deployment (deposit `0xc808…a887`, plus a 1.50 top-up `0xe81d…cfd78`
on 4 Dec) and the public Buy button spends it back down; `/api/state` shows the live figure. the public Buy button spends it back down, so the balance on chain is the authority
on how much budget is left (`/api/state` and the dashboard show the current figure). The fee is a
**3% (300 bps)** facilitator fee set on chain, the registry gates payees, and the **price list is
enforced** (`priceListEnforced() == true`). The pair above is the live one for the 12–14 Dec judging
window; the earlier v3 pair (#1/#2) was revoked on purpose to prove the cascade, and the v2
deployment (`0x64b6…E4AD`, 2 Dec) is still on chain as history. Older ids stay on chain (revoked,
exhausted or blocked) and appear under "History — N closed sessions".

### Deployment of the v3 stack

| Step | Transaction |
|---|---|
| Deploy `PayeeRegistry` | [`0x4772c347…acc2c6`](https://explorer-test.qday.info/tx/0x4772c347176225f6051d36e079eb4219e04f27f68aeaed4612ab093414acc2c6) |
| Register the merchant as a payee (with a metadata hash) | [`0x269e837a…f43d17`](https://explorer-test.qday.info/tx/0x269e837ad4c2d133357c67817ec5b07d8e639669c58c288c9c702c1468f43d17) |
| Deploy `SpendTabFactory` (wrapping the v3 `SpendTab`) | [`0x06b16891…e5b69a8bdc`](https://explorer-test.qday.info/tx/0x06b168910e3b7b03d738e52169704908dedf074c4b7ba0408308e5d4b69a8bdc) |
| Create the owner's tab (CREATE2) | [`0x2890950a…f48464`](https://explorer-test.qday.info/tx/0x2890950a33e18d96a30fda96bb9cc9dbc28181e29e67d93fb6669910b0f48464) |
| **Set the 3% facilitator fee** → `0xdF84…3e28` | [`0xbf9c2285…e2ac1f`](https://explorer-test.qday.info/tx/0xbf9c22851843b2b5439dbc69dfbda49a803821795e8165465b4c888d55e2ac1f) |
| **Point the tab at the payee registry** | [`0x66e26083…d69e7`](https://explorer-test.qday.info/tx/0x66e260832e23fa21e8971d9af88c75b75fba72762d279d29306fa2fcf39d69e7) |
| **Merchant publishes `/api/v1/market-signal` at 0.25** | [`0xd9a2b447…a2fffb`](https://explorer-test.qday.info/tx/0xd9a2b447ebd9873d9d775b4e0b4f2e7e8a0bdc23acc8f10b589486044ca2fffb) |
| Merchant publishes `/api/v1/sentiment` at 0.20 and `/api/v1/forecast` at 0.35 | [`0x92bb924d…30c16b`](https://explorer-test.qday.info/tx/0x92bb924ddfb008665dc066591955f06b2043e63de48feb7bf800d9603f30c16b) · [`0x954cb798…3018c5`](https://explorer-test.qday.info/tx/0x954cb7985d3dd4bd21991f6427bccf1c9599092f63adebf94a97ba81133018c5) |
| Merchant publishes the two shop routes at 0.001 | [`0x9e39b46b…a24a22`](https://explorer-test.qday.info/tx/0x9e39b46bb6f425e074e1ed5f813e70f6ed8d367efc186a65e3cf5b0f93a24a22) · [`0xcb223da8…50a221`](https://explorer-test.qday.info/tx/0xcb223da8cf66204878688dbbb4ad496a8e5787f5d5444d24848919827c50a221) |
| **Owner enforces the published menu** | [`0xb8fd92fe…337341`](https://explorer-test.qday.info/tx/0xb8fd92fe45f1c4a3c5eafa3b0891d3d6615e178520710a3ad47795ea31337341) |
| Approve 2.59 tUSD8 | [`0x9876ecc5…6b4510`](https://explorer-test.qday.info/tx/0x9876ecc5513aa22daff6dac9406f5a2e06da34c90597e464bf5c9fd6fc6b4510) |
| **Deposit 2.59 tUSD8 into the tab** | [`0xc808e4d4…2da887`](https://explorer-test.qday.info/tx/0xc808e4d4f295ca9f5cf1ff92479f603dceaf0b267c12b34555f0e06faa2da887) |
| Open root session #1 for agent A (0.50 per charge / 1.50 per hour / 5.00 lifetime, allowlisted to the merchant) | [`0x21c63106…9c7ce4`](https://explorer-test.qday.info/tx/0x21c63106b6c64cbc6ef22918686ee945c8a5adecf292a464124db080659c7ce4) |
| Agent A delegates sub-session #2 to agent B | [`0x03f33c36…bbbf75`](https://explorer-test.qday.info/tx/0x03f33c36ce2478b112f14e6d81db48dfe7070de6181e3be67956e910cfbbbf75) |

### The end-to-end run

| Step | Transaction |
|---|---|
| **Charge** — agent A buys `/api/v1/market-signal` at its published 0.25 (→ merchant 0.2425, fee 0.0075) | [`0x0d211445…d9db3ef`](https://explorer-test.qday.info/tx/0x0d2114455550f10ff3a5c2130a351615a3f05f5ebfc007692f395b345d9db3ef) |
| **Charge** — agent A buys `/api/v1/sentiment` at 0.20 (→ 0.194 / 0.006) | [`0x989cdf52…efd3d7b2`](https://explorer-test.qday.info/tx/0x989cdf521a7cce8d76db5a0d7d75ddb25d140fb3f3db706d6d769711efd3d7b2) |
| **Charge** — agent A buys `/api/v1/forecast` at 0.35 (→ 0.3395 / 0.0105) | [`0x5839c5e3…a65cbd5cbc4`](https://explorer-test.qday.info/tx/0x5839c5e30e95d626acc6d1d345cb7fb94a110e3c121953297e021a65cbd5cbc4) |
| **Charge** — agent B buys `/api/v1/sentiment` at 0.20 (debits A's budget too) | [`0xd95596fe…6a350527`](https://explorer-test.qday.info/tx/0xd95596fe55e14ae7c43575dd20f05a53508ab47f369827199e3980446a350527) |
| **Charge** — agent A buys `/shop/quote` at 0.001 through the merchant SDK's own shop | [`0xf1f3dfb5…15dad2eb`](https://explorer-test.qday.info/tx/0xf1f3dfb53c83e2dda032bae5336a6c988c8f64242a5e5649ae776af315dad2eb) |
| Owner tightens agent B's per-charge cap to 0.05 without revoking it | [`0x70233315…665b381f`](https://explorer-test.qday.info/tx/0x702333156bccfe7e81ba2a21db7b905dc8c2887b1e2ce5721ffc3a02665b381f) |
| Owner revokes the root session (constant cost) | [`0xce839582…a8e71370bd`](https://explorer-test.qday.info/tx/0xce83958274eebb4dca0c4da794895a2b38133beeecc4ee030b563ae9e71370bd) |

Five charges settled on chain: **1.001 tUSD8 gross** left the tab — **0.970970 to the merchant and
0.030030 to the fee collector**. The five refusals in the same run are mined transactions with
`status 0`, each refused by the contract for a different reason:

| Attempt | Contract error | Transaction |
|---|---|---|
| agent A offers 0.30 for a resource published at 0.25 | `PriceMismatch(0x9fc0…7720, keccak("/api/v1/market-signal"), 300000, 250000)` | [`0x2ce2655a…bd97e3c1`](https://explorer-test.qday.info/tx/0x2ce2655a725d1d3e7d2f7e77bb4ee34c0b0143b8282e989cd708a275bd97e3c1) |
| agent A pays 0.10 for `/api/v1/not-on-the-menu`, a path with no price | `ResourceNotPriced(0x9fc0…7720, …)` | [`0x3c9f4930…461e9e94ba`](https://explorer-test.qday.info/tx/0x3c9f4930d7708ec4034e7433db4167f4d926aca7fd59522caec8ea461e9e94ba) |
| agent B offers 0.35 for the 0.25 resource | `PriceMismatch(…)` — the price gate runs before the caps | [`0xaeb38ec7…0720ab5191`](https://explorer-test.qday.info/tx/0xaeb38ec704b18f70c318f621e2d121be8dedfada9a98212d2aac490720ab5191) |
| agent B buys at the published price after its cap was cut to 0.05 | `PerChargeCapExceeded(2, 200000, 50000)` | [`0x07a6c9a0…a60520b11f9`](https://explorer-test.qday.info/tx/0x07a6c9a0c8af9405ca2bad2395bcc91f9bd552d254c9126a216baa60520b11f9) |
| agent B buys after the owner revoked the root | `PerChargeCapExceeded(2, 200000, 50000)` — the cap that was cut a moment earlier is checked at B before the ancestor's inactive flag; the revocation cascade itself is the `SessionInactive(5)` refusal further down | [`0x864e79aa…b0c8e8d1177`](https://explorer-test.qday.info/tx/0x864e79aab18cd911af7f0fd7d9dd7f495ff2c932b19f5c712ad45b0c8e8d1177) |

Full machine-readable evidence: [`evidence/PROOF.md`](evidence/PROOF.md) — every hash above (and every
settlement on the tab) with its block, status and the error the contract raised on replay, re-checkable
with one command: `python3 ops/verify_chain.py` (standard library only, no key).

Full machine-readable evidence: [`evidence/testnet-run.json`](evidence/testnet-run.json) ·
readable log: [`evidence/ONCHAIN_RUN.md`](evidence/ONCHAIN_RUN.md) ·
deployment transactions recovered from chain: [`evidence/deploy-txs.json`](evidence/deploy-txs.json).

### 1a. The price list is on chain — and so is the resource

`SpendTab` v3 adds one object to the tab: a **menu**. A payee publishes what it charges for a
resource key, the owner can enforce the menu for the whole tab, and from then on `charge` settles
only if the signed `memo` is one of those resources **and** the amount is exactly its published
price:

```solidity
struct Price { uint128 amount; bool active; uint64 updatedAt; }
mapping(address => mapping(bytes32 => Price)) private _prices;   // payee => keccak256(path) => price
bool public priceListEnforced;                                    // owner's switch
function setPrice(address payee, bytes32 resource, uint128 amount, bool active) external;
function quote(uint16 sessionId, address payee, uint128 amount, bytes32 resource)
    external view returns (uint8 code, uint16 failingSessionId, uint256 gross, uint256 fee,
                           uint256 merchantNet, uint128 published, bool enforced);
```

Three things follow, and each has a mined transaction above:

* **A merchant cannot bait-and-switch.** The buyer reads `priceOf` (or `quote`) before signing; a
  challenge that understates or overstates the published price is refused with `PriceMismatch`, and
  the client (`Tab402Client`) will not even sign one — it compares the challenge with the tab and
  raises `PriceMismatch` naming both numbers.
* **"One payment buys one resource" is enforced, not promised.** The `memo` is the resource key, and
  the contract only accepts a key that exists on that payee's menu — so a payment cannot be pointed
  at a different endpoint, even one at the same price (`ResourceNotPriced` / `BadSignature`).
* **A price change is immediate and visible.** Repricing is a transaction; the old price stops
  settling on the next block, and `/api/menu` shows the tab's numbers next to the server's, marking
  any drift. The merchant refuses to quote a route whose price is not the published one, so a stale
  menu can never take a payment it cannot settle.

The menu the live deployment publishes (read it yourself at
<https://tab402.amerb.com/api/menu>):

| resource | price | published at |
|---|---:|---|
| `/api/v1/market-signal` | 0.25 tUSD8 | [`0xd9a2b447…`](https://explorer-test.qday.info/tx/0xd9a2b447ebd9873d9d775b4e0b4f2e7e8a0bdc23acc8f10b589486044ca2fffb) |
| `/api/v1/sentiment` | 0.20 tUSD8 | [`0x92bb924d…`](https://explorer-test.qday.info/tx/0x92bb924ddfb008665dc066591955f06b2043e63de48feb7bf800d9603f30c16b) |
| `/api/v1/forecast` | 0.35 tUSD8 | [`0x954cb798…`](https://explorer-test.qday.info/tx/0x954cb7985d3dd4bd21991f6427bccf1c9599092f63adebf94a97ba81133018c5) |
| `/shop/quote`, `/shop/signal` | 0.001 tUSD8 each | [`0x9e39b46b…`](https://explorer-test.qday.info/tx/0x9e39b46bb6f425e074e1ed5f813e70f6ed8d367efc186a65e3cf5b0f93a24a22) · [`0xcb223da8…`](https://explorer-test.qday.info/tx/0xcb223da8cf66204878688dbbb4ad496a8e5787f5d5444d24848919827c50a221) |

### 1b. Refusals a rogue key cannot talk its way out of

The run above is the polite path: the agent checks first and does not sign. A judge should not have
to take that on trust, so the refusals are also mined as `status 0` transactions by relaying a charge
the contract must reject. Three of them are not about price at all, and each is a different guard:

| rogue attempt | contract error | transaction |
|---|---|---|
| agent A pays an address the **payee registry does not know** (price and memo valid) | `PayeeNotRegistered(0x…dEaD)` | [`0xb90c52e2…19740120`](https://explorer-test.qday.info/tx/0xb90c52e2df961acc9dc7886cf8e8cbd5effdb08a56e35def22ccd2b919740120) |
| someone presents session 65535, which this tab never issued | `UnknownSession(65535)` | [`0x689ee09d…9613b8fcc`](https://explorer-test.qday.info/tx/0x689ee09dded2a184b7ae6819ffe4154e791832ce32d3b4f40b5c1e69613b8fcc) |
| **two sub-agents spend their parent's shared budget**: 0.20 + 0.25 of a 0.50 parent, then 0.20 more from the child that still has 0.25 of its own | `TotalCapExceeded(7, 200000, 500000)` — named on the **parent** | [`0x4507a927…7d0a4b90`](https://explorer-test.qday.info/tx/0x4507a9277ca012d990e63be5055f970db14c4f8b8868b32e841b97837d0a4b90) |
| a sub-agent whose **parent was revoked** (and whose own row is untouched) spends its own budget | `SessionInactive(5)` — named on the parent | [`0xa36ce5be…9cd2d0`](https://explorer-test.qday.info/tx/0xa36ce5be468268f57af49aa9004b158f8c8549058559e62eadc221b32a9cd2d0) |

The tree case is the one no other build in this field has: the paying child clears its per-charge
cap, its own window and its own lifetime budget, and the refusal still comes from the level above it.
`ops/deploy_v3.py` reproduces the whole sequence from a clean deployment in one command, and
`GET /api/lab` re-asks the same question against the live tree on every page load.

### The dashboard

![Tab402 dashboard](evidence/ui-dashboard.png)

Both screenshots are of the **live deployment** (<https://tab402.amerb.com>) on chain 44005, taken by
`ops/capture_ui.py` — the payment screenshot is a real settlement, not a mock.

Sessions show what is *left* (newest first), a revoked session names the session in its chain that
refused it, every purchase animates through the five stages of the payment, and the receipt states
the gross charge, the 3% fee and what the merchant actually netted:

![Payment flow](evidence/ui-payment-flow.png)

### Ask the contract (no wallet, no gas)

The most interesting claim is that a sub-agent can never outspend the agent that hired it, and it is
enforced by `SpendTab`, not by the merchant. So the page lets a reader check it against the live
contract without a wallet, a session key or any gas: **<https://tab402.amerb.com/#lab-heading>**.

`GET /api/lab` picks the cards the tab's *real* session tree and price list can support right now,
then asks `quote()` about each — a free `eth_call` that runs the same checks, in the same order, as a
real `charge`, **including the published price** — and returns the refusal code and the session in
the chain that refuses it. Every question is a real resource at its published price, so the answer is
never "this amount is not a price". Under each answer it shows a mined transaction where the same
*kind* of refusal actually happened:

| asked | the contract answers |
|---|---|
| a live sub-agent buys a priced resource | `0` — accepted: 0.194 to the merchant, 0.006 to the facilitator |
| the same session offers **one base unit more** than the published price | `14` — `PriceMismatch`, with the published price in the answer ([mined](https://explorer-test.qday.info/tx/0x2ce2655a725d1d3e7d2f7e77bb4ee34c0b0143b8282e989cd708a275bd97e3c1)) |
| it pays a real price for a **path the merchant never published** | `13` — `ResourceNotPriced` ([mined](https://explorer-test.qday.info/tx/0x3c9f4930d7708ec4034e7433db4167f4d926aca7fd59522caec8ea461e9e94ba)) |
| **two sub-agents have spent 0.45 of their parent's 0.50**, and one asks to buy 0.20 more | `6` — the refusal names the **parent**, though the asking sub-agent clears its own caps ([mined status 0](https://explorer-test.qday.info/tx/0x4507a9277ca012d990e63be5055f970db14c4f8b8868b32e841b97837d0a4b90)) |
| a session is asked for a resource above its per-charge cap | `4` — `PerChargeCapExceeded` |
| a session that is out of its own window budget asks again | `5` — `WindowCapExceeded`, named on itself |
| it pays an address the registry does not own | `11` — `PayeeNotRegistered` |
| a sub-agent whose *parent* was revoked spends its own untouched budget | `1` — `SessionInactive`, named on the ancestor |
| someone presents session 65535, which was never issued | `12` — unknown session, no zero-cap fallback |

Any charge can be probed by hand — `GET /api/preview?session=3&amount=0.25&resource=/api/v1/market-signal`
— and the page has the same form. Nothing is signed, nothing is spent, and the answer comes from the
contract rather than from this server's opinion.

### The owner console (browser + wallet, no key on the server)

The owner console sits below the lab and the three-step tour. It is read-only until you press a button:

- **Inspect any tab, one click.** `GET /api/tab?address=0x…` reads the tab straight from chain 44005 —
  owner, token, balance, `feeBps`, facilitator, payee registry, and every session with its caps, the
  budget left in this window and over its life, expiry, allowlist and live/blocked status. The page
  draws those sessions as the delegation tree they are, parents above children, and refreshes the
  reading when you reload it. The live demo tab is inspected on first load.
- **Connect a wallet.** With MetaMask (or any injected EIP-1193 wallet) the page asks for the account,
  offers to add/switch to chain 44005, and asks `SpendTabFactory` which tab belongs to that address —
  `tabOf(owner)`, or the deterministic `computeTabAddress(owner)` before it exists. If the tab does not
  exist yet, one transaction (`createTab()`) creates it.
- **Owner actions are signed by your wallet, not by this server.** When the connected account is the
  inspected tab's owner, the tree offers `revokeSession(id)` on any live session and `withdraw(balance)`
  to pull the unspent budget back. The page builds the calldata (`0xf079c5b3…`, `0x2e1a7d4d…`) and hands
  it to `eth_sendTransaction`; the server never sees a key and cannot move the money.
- **Read-only without a wallet.** Everything above works with no wallet installed: the inspector reads
  the chain server-side, and `HEAD /` now answers 200 like `GET /` (it used to answer 501, which made
  link checkers report the site as offline).

```
$ curl -s 'https://tab402.amerb.com/api/tab?address=0x5fC5AD048bB091A8Ba25110791a78D5Fb30ce6Ff' | head -c 400
{"address":"0x5fC5AD048bB091A8Ba25110791a78D5Fb30ce6Ff","owner":"0xA903…9F11","balance":1893200,
 "feeBps":300,"facilitator":"0xdF84…3e28","payeeRegistry":"0xacB5…EF24","sessionCount":9, …}
```

Concurrent viewers share one chain read (single-flight, 20 s reuse, stale-but-servable for 5 min), so
inspecting a tab does not fan out into one RPC burst per visitor.

### Try it as the agent (a session for your own wallet, signed in your own wallet)

Below the lab is a three-step tour that needs no test tokens, no gas and no key of ours. It is the whole product in one screen:

1. **Connect a wallet.** Any injected EIP-1193 wallet; the page adds chain 44005 so the signature is
   made on the right network.
2. **Get a session of your own.** `POST /demo/session {"address": "0x…"}` has the demo owner open a
   root session **for that wallet**: 0.30 tUSD8 per charge, 0.30 per hour, 0.30 lifetime, two hours,
   this merchant only (`openSession` on chain, rate limited per visitor, refused below the floor kept
   for the demo buttons). The session appears in the tree below, read from the contract.
3. **Spend it, and watch it refuse.** Each resource button asks for the resource, receives the 402
   challenge, and signs the EIP-712 `Charge` **in your wallet** (`eth_signTypedData_v4`); the merchant
   relays it and pays the gas. Sentiment (0.20) settles. The forecast (0.35) is refused by the
   per-charge cap, and a second 0.20 is refused by the window budget — in the contract's own words.

The challenge therefore carries everything a wallet needs, so a browser needs no hashing library of
its own:

```json
{ "accepts": [{ "payTo": "0x9fc0…7720", "maxAmountRequired": "200000", "orderId": "0x…",
                "memo": "0x…", "deadline": 1790000000,
                "eip712": { "domain": {"name":"Tab402 SpendTab","version":"1","chainId":44005,
                                       "verifyingContract":"0x5fC5…e6Ff"},
                            "types": {"Charge": [ … six fields … ]}, "primaryType": "Charge" } }] }
```

The same payload works from Python (`sdk/`) and from a wallet; both are verified against the session
key by `Account.recover_message` and then by `SignatureChecker` on chain.

### The ledger an accountant can take away

`GET /api/export?address=0x…&format=csv` turns any tab into an accounting record: one row per
settled charge, joined to its `FeePaid` event by transaction hash, with the gross, the 3% fee, the
net, the order id, the memo, the signer and an explorer link. `format=json` adds the session tree,
per-session totals and the tab's own caps.

```
$ curl -s 'https://tab402.amerb.com/api/export?address=0x5fC5…e6Ff&format=csv' | head -3
block,tx,session,payee,gross_tusd8,fee_tusd8,net_tusd8,order_id,memo,signer,explorer
9488678,0x8bbb…6bd,15,0x9fc0…7720,0.001000,0.000030,0.000970,0x8bbb…,0x6b65…,0x2546…,https://explorer-test.qday.info/tx/0x8bbb…
```

The owner console has the same thing behind two links, **Download the ledger (CSV)** and **JSON**.
It is built from chain, not from the merchant's cache, and a charge whose fee row is missing is
exported with a zero fee and listed in `unmatchedFee` rather than dropped — an export that hides a
gap is worse than no export. `server/audit.py` is a pure function over (snapshot, charges, fees) so
the joining and the decimal formatting are tested without an RPC (`tests/test_audit.py`, 11 tests).

The shape is a **contract**, not a convention: `GET /api/export/contract` serves the JSON Schema
(`server/audit.EXPORT_SCHEMA`) with the field names and types, the CSV column order, the status codes
(`200` ledger, `400` bad address/format/range, `404` no tab there, `429` rate limit, `503` chain
unreadable) and the invariants — totals are the sums of the rows, `net = gross - fee` per row, and
every charge appears exactly once. `tests/test_export_contract.py` (13 tests) validates real payloads
against that schema, so a renamed field fails the suite instead of silently breaking someone's
spreadsheet.

```
$ curl -s https://tab402.amerb.com/api/export/contract | head -20
{ "name": "tab402.audit-export", "version": "1.0",
  "csvColumns": ["block","tx","session","payee","gross_tusd8","fee_tusd8","net_tusd8",
                 "order_id","memo","signer","explorer"], "decimals": 6, "schema": { … } }
```

### Start from a policy, not a blank form

`policies/` holds five reviewable session templates — a research agent, the narrower sub-agent it
hires, a CI bot, a support agent and a payroll run — with caps sized so a looping or prompt-injected
agent runs out before it does damage. `python3 sdk/tab402_cli.py policy-show research-child
--parent 17 --parent-doc research-agent` prints exactly what `openSession` will receive and refuses
to build a child that is broader or longer-lived than its parent, naming the field that is too big.
See [`docs/POLICY_TEMPLATES.md`](docs/POLICY_TEMPLATES.md).

### Verify it without trusting the merchant

<https://tab402.amerb.com/api/verify?tx=0x9177>/… — paste any hash from this README, the video or the
explorer into that box. `GET /api/verify?tx=<hash>` re-reads the transaction from chain 44005,
decodes its `Charged` events (chain, block, status, `from`/`to`, gas, session, amount, order id,
signer) **and** its `FeePaid` events, then re-reads the receipt the tab stored
(`receiptOf(sessionId, orderId)`) and returns all three side by side. Nothing comes from the
merchant's cache.

`GET /api/registry?payee=<address>` asks the payee registry the same question the contract asks at
charge time, so an address can be checked without sending a transaction:

```
$ curl -s 'https://tab402.amerb.com/api/registry?payee=0x9fc008E16F826Db6dA94671925C4412231277720'
{"payee":"0x9fc008E16F826Db6dA94671925C4412231277720","registered":true,"enforced":true,
 "registry":"0xacB563f05BBC2caE4D237a9027eA75CEed96EF24", …}
```

## 2. Why this exists

An agent that can call an API also needs to pay for it. Today that means either (a) giving the
agent a funded wallet — one prompt injection and the balance is gone, or (b) a human in the loop
for every call — which defeats the point.

Tab402 makes the *budget* the object instead of the key:

* the agent holds a session key that can only ever produce charges inside its policy;
* the money never leaves the tab until a charge passes every check;
* the payee is verified: with a registry set, the tab pays **only** addresses the operator has
  registered as agents, so a compromised agent cannot redirect money to its own address;
* the user keeps one switch — revoke — that works instantly and needs no cooperation from the
  agent;
* an agent can subcontract part of its budget to another agent and still stay liable for it,
  because the child's charges are bounded by the parent's remaining budget on chain;
* the operator earns: a 3% facilitator fee is split out of every settlement, in the same
  transaction, capped at 5% and switchable off.

## 3. Architecture

```
 owner (user)                 agent A (session 10)              agent B (session 11)
      │                              │                              │
      │ deposit tUSD8                │ sign Charge                  │ sign Charge
      ▼                              │                              │
 ┌─────────────────────────────┐     │                              │
 │ SpendTab (chain 44005)      │◄────┘  EIP-712 signature over       │
 │  balance: tUSD8             │        (sessionId, payee, amount,   │
 │  sessions[10] caps & expiry │         orderId, deadline, memo)    │
 │  sessions[11] child of 10   │◄─────────────────────────────────── ┘
 │  orderUsed[session][order]  │
 │  receipts[session][order]   │──► receiptOf(): on-chain proof of a settled charge
 │  feeBps 300 → facilitator   │──► 97/3 split inside the same transfer
 │  payeeRegistry ─────────────┼──► PayeeRegistry / ERC-8004 adapter: is this payee an agent?
 │  prices[payee][resource]    │──► the merchant's published menu: which resource, at what price
 └──────────────┬──────────────┘
                │ charge(...) called by the merchant, who pays the gas
                ▼
 ┌─────────────────────────────┐         ┌──────────────────────────────┐
 │ Merchant API (x402-style)   │◄────────│ Agent budget guard (local)   │
 │ 402 challenge → verify sig  │         │ preview()/previewCharge()    │
 │ preview() → settle → 200    │         │ for a friendly refusal first │
 │ data + X-PAYMENT-RESPONSE   │         └──────────────────────────────┘
 └─────────────────────────────┘
```

**On chain (the trust boundary):** `SpendTab` + `SpendTabFactory`, plus `PayeeRegistry` (or an
`ERC8004IdentityAdapter` pointed at any ERC-8004 identity registry). All policy enforcement,
signature verification, replay protection, payee verification, fee splitting and fund movement
happen here.

**Off chain (convenience only):** the merchant server (price list, 402 challenges, signature
pre-checks, relaying) and the agent's local budget guard. Neither can override the contract;
both only reproduce its answer so the refusal can be explained in plain language.

### The charge

```solidity
Charge(uint256 sessionId, address payee, uint256 amount, bytes32 orderId, uint256 deadline, bytes32 memo)
```

signed with EIP-712 (`name: "Tab402 SpendTab"`, `version: "1"`, `chainId`, `verifyingContract`) by
an EOA or an ERC-1271 contract wallet. `orderId` is issued by the merchant in the 402 challenge and
the contract stores it per session, so a signature can be settled exactly once. `memo` is the
resource key (`keccak256(path)`): it is inside the signature, so a relayer cannot rewrite it, and with
the price list enforced the contract looks it up in the payee's menu — a charge for a resource that
was never published is refused before any budget is touched, and one for a published resource must
carry exactly its published price. On settlement the
contract writes a `Receipt` under `(sessionId, orderId)` — payee, signer, gross, fee, timestamp —
and emits `Charged` and `FeePaid`.

### The policy

| Field | Meaning |
|---|---|
| `perChargeCap` | largest amount a single charge may move |
| `windowCap` + `epochLength` | budget inside one fixed window (e.g. 2.00 per hour); the window opens at `openSession` and resets every `epochLength` |
| `totalCap` | budget over the whole life of the session |
| `expiresAt` | after this timestamp the session is dead |
| `allowDelegate` | may this session open sub-sessions? |
| `label` | free-form purpose tag, emitted with every event |
| payee allowlist (optional) | if set, the session may only pay listed addresses |
| payee registry (tab-wide, optional) | if set, **no** charge may pay an address the registry does not recognise |
| published price (tab-wide, optional) | if enforced, `memo` must be a resource on that payee's menu and `amount` must equal its published price (code `13` not priced, `14` mismatch) |

`preview(sessionId, payee, amount)` returns a code (0 ok, 1 inactive, 2 expired, 3 payee,
4 per-charge, 5 window, 6 lifetime, 7 depth, 8 zero payee, 9 zero amount, 10 tab balance,
11 payee not registered, 12 unknown session, **13 resource not priced**, **14 amount is not the
published price**) pointing at the exact session that refused —
which is what lets the UI say *"agent B is fine, but agent A already spent 1.25 of its 1.50
window"* instead of "execution reverted".

`previewCharge(sessionId, payee, amount)` returns that same code plus **gross, fee and merchant
net**, so an agent can show its user the split before signing anything.

### The fee split

`feeBps` (≤ 500, i.e. 5%) and `facilitator` are set by the owner. On settlement:

```solidity
uint256 fee = feeFor(amount);            // amount * feeBps / 10_000, 0 when unset
token.safeTransfer(payee, amount - fee); // 97% at 300 bps
token.safeTransfer(facilitator, fee);    // 3%
```

The **gross** amount is what counts against every budget, so a fee can never be used to hide spend
from a cap. The fee cannot exceed the payment, the rate is capped in the contract, and setting
`feeBps = 0` turns settlement into a plain transfer again.

### The payee identity gate

`SpendTab` consults one lookup, `isRegistered(address)`, on whatever registry the owner set:

* [`PayeeRegistry`](contracts/src/PayeeRegistry.sol) — the reference implementation live on
  Aevum: an owner-curated set of agent addresses with an optional `metadataHash` per agent.
* [`ERC8004IdentityAdapter`](contracts/src/ERC8004IdentityAdapter.sol) — the bridge to **ERC-8004**.
  It maps a payee wallet to an `agentId`, then asks the identity registry for
  `ownerOf(agentId)` and `getAgentWallet(agentId)`: a payee counts only when the identity NFT is
  still owned (not burned) **and** the registry's published agent wallet is exactly that address.
  A registry that reverts or a rotated wallet therefore fails closed. QDay's Aevum testnet does not
  host an ERC-8004 registry today, which is why the live tab points at `PayeeRegistry`; on a chain
  that has one, deploy the adapter and call `setPayeeRegistry(adapter)` — the tab does not change.

### Delegation as a budget tree

`openSession(key, parent, policy, allowPayees)` is owner-only for a root session and parent-key-only
for a child; the parent (and every ancestor) must be live. Static checks reject a child broader than
its parent (per-charge, window, lifetime, expiry), and `charge` walks the ancestor chain at
settlement time, checking and debiting **every** level. So:

* a child's spend consumes the parent's window and lifetime budget;
* revoking a session is one flag and constant gas; descendants are refused at charge time because
  their chain contains an inactive session, and `status(id)` says which one;
* a delegated key under a revoked or expired ancestor cannot open new sessions;
* depth is capped at 4 (`MAX_DEPTH`); the initial allowlist is capped at 32 entries;
* that walk is linear and cheap: a settlement costs 159k gas at depth 1 and 237k at depth 4 — about
  **27.5k per extra ancestor**, measured by `forge script script/GasByDepth.s.sol` and tabulated in
  [`evidence/DEPTH_GAS.md`](evidence/DEPTH_GAS.md). At a 1 gwei base fee the deepest allowed charge
  is 0.000237 tQDAY against a 0.20 tUSD8 payment, paid by the merchant's relayer, not the agent.

## 4. Security model

Every attack the tab has to survive, with the test that answers it, is mapped in
[`docs/ATTACKS.md`](docs/ATTACKS.md): stolen agent key, dishonest merchant, replay, sibling overdraw,
revocation races, and what the list does not cover.

| Property | How |
|---|---|
| Agent cannot exceed its mandate | every charge checks per-charge, window and lifetime caps on the whole ancestor chain before transferring |
| Agent cannot drain the tab | funds stay in the contract; only a passing charge moves them, and only to a payee the policy allows |
| Agent cannot pay an arbitrary address | with a registry set, `PayeeNotRegistered` is a contract-level refusal; the allowlist still applies on top of it |
| Fee cannot be abused | capped at 500 bps in the contract, charged on the gross amount, and `facilitator` must be non-zero whenever the rate is |
| Signature cannot be replayed | `orderUsed[sessionId][orderId]`; the merchant also issues and remembers each order id and answers an identical retry with the stored receipt instead of charging again |
| A paid body cannot be read by a bystander | the `charge` signature is public calldata, so the merchant never unlocks a stored body on it alone: a retry must also carry `X-PAYMENT-REFETCH`, a short-lived `Refetch(sessionId, orderId, issuedAt)` signature from the session key (EOA or ERC-1271). The SDK and the agent add it automatically |
| One payment buys one resource, not the whole catalogue | the signed memo is `keccak256(path)` and the contract emits it in `Charged`; a re-download answers only for the path that was paid for. The merchant's order record names it (403 when it disagrees), and when that record is gone the `Charged` memo is read back from the chain — so buying A and re-downloading B is refused even when A and B cost exactly the same, and an adapter that cannot show a memo is refused rather than matched by price |
| A payment survives a merchant restart | claimed and settled orders (with their receipts) are written to a small state file (`TAB402_STATE_DIR`, default `.tab402-state/`) **before** the paid data is read, so a restart — or an RPC failure — after settlement still delivers the data and answers a retry. If even that answer is lost, the merchant rebuilds it from `receiptOf` on chain — and only when that receipt names this merchant as the payee, covers the quoted price, and its `Charged` memo names this resource |
| A settlement is never lost to a failing data source | the charge lands, then the data is read: a failing read answers `200` with the receipt, `dataUnavailable` and no cached body, and the same order can be re-downloaded with `X-PAYMENT-REFETCH` until the source recovers — instead of a dropped connection that hides a completed payment |
| The merchant's own bookkeeping cannot silently lose money | a claim that cannot be written to disk is rolled back and refused (503, `charged: false`) **before** any chain call; records written after a charge keep serving from memory, are logged and flagged `durable: false`, reported by `/healthz`; a corrupt state file is kept aside, never overwritten |
| A retry never turns into a second payment | a retry of an order whose transaction is still in flight is answered with `settlement pending` **and the same order id** (a new quote would invite a second payment), the quote stays claimed until the broadcast resolves, and the SDK/agent report `SettlementUnknown` with the URL and order id to recover instead of treating the pending answer as a refusal |
| A merchant cannot charge a price it did not publish | with the list enforced, `charge` looks `memo` up in `prices[payee][resource]` and requires the exact amount; `quote()` returns the published price so a buyer can compare before signing, and the SDK refuses to sign a challenge that disagrees (`PriceMismatch`) |
| A payment cannot be moved to another resource at the same price | the resource key is the signed `memo` and must be on the payee's menu, so two routes at one price are still two different, separately priced resources |
| Signature cannot be re-targeted | payee, amount, session and deadline are all inside the EIP-712 struct |
| Malleable signatures rejected | OpenZeppelin `ECDSA.recover` |
| Stale quotes rejected | `deadline` (contract) and a 10-minute ceiling (merchant) |
| Revocation is instant and unilateral | owner may revoke any session; the agent may revoke itself if it thinks it is compromised |
| No lock-up | unspent balance is withdrawable at any time, even with live sessions |
| Reentrancy | `ReentrancyGuard` on `charge`, `deposit` and `withdraw`, checks-effects-interactions ordering, `SafeERC20` |
| Fee-on-transfer tokens | `deposit` credits the measured balance delta, not the requested amount |
| No approvals from the tab | the tab holds its own balance and pays with `transfer`, so there is no allowance for a malicious payee to abuse |
| Least privilege off chain | a production merchant server holds only the relayer key. The **hosted demo** also holds the owner key so the revoke/withdraw buttons work, and those routes refuse anything without `DEMO_ADMIN_TOKEN`; the server will not start in demo mode with an owner key and no token. Set `DEMO_MODE=0` and drop `OWNER_KEY` to run it the way a merchant would |
| Origin exposure | the public host accepts traffic only through Cloudflare: nginx keys a `geo` map on the socket peer (`$realip_remote_addr`) and answers 403 to anything else, so forging `CF-Connecting-IP` does not pass; the service runs as the unprivileged `tab402` user on loopback |
| Audit trail | `Charged(sessionId, payee, amount, orderId, signer, windowSpent, totalSpent, memo)`, `FeePaid(sessionId, payee, merchantAmount, facilitator, fee)`, `PayeeRegistryUpdated`, `SessionOpened`, `SessionRevoked`, `PayeeAllowlisted`, plus `receiptOf(sessionId, orderId)` |

**Known limits.** The registry gate is only as good as the registry the owner points at: on this
testnet it is the operator-curated `PayeeRegistry`, not a decentralised ERC-8004 registry (the
adapter for one ships here and is unit-tested against a spec-shaped mock). The payee allowlist is
per session and optional. Window accounting is per session, a **fixed window** that opens at the
session's `openSession` timestamp and resets every `epochLength` — two charges around a boundary can
therefore touch `windowCap` twice, still bounded by `totalCap`. Session keys are EOAs by default;
the contract accepts any ERC-1271 wallet (Safe, ERC-4337 account, a post-quantum wallet) as the key
today — see `testContractWalletKeyCanCharge` and the merchant's `isValidSignature` check, which is
gas-bounded and requires the ABI-padded magic like OpenZeppelin's `SignatureChecker` — and the
design deliberately does not require ERC-4337, so any wallet or script can be the agent.
Contracts are not verified on the Aevum explorer yet (its verifier is offline — QDay's own starter
kit says the same); the exact source and commit are linked in
[`docs/SUBMISSION.md`](docs/SUBMISSION.md) and `ops/verify_create2.py` reproduces the deployed
address from this source (`MATCH`).

## 5. Run it

Prerequisites: [Foundry](https://book.getfoundry.sh) and Python 3.10+ with
`web3 eth-account eth-abi`.

```bash
# with make (every target is a one-liner, see Makefile)
make build test demo testnet serve

# without make
cd contracts && forge build && forge test          # compile + 86 tests
python3 ops/demo.py                                # end-to-end run on a local Aevum fork
python3 ops/deploy_v3.py                           # deploy the v3 stack (menu + enforcement) and prove it
python3 ops/smoke_public.py                        # read-only check of the public deployment, no key needed
python3 ops/smoke.py --buy                         # one-process check of a deployment: page, API, menu, a real payment
python3 ops/adversarial_run.py                     # rogue keys, refused on chain (see §1b)
python3 ops/top_up.py                              # rotate sessions / top up without redeploying
python3 ops/verify_create2.py                      # deployed tab == this source?
env $(grep -v '^#' .env.testnet | xargs) python3 server/app.py   # API + dashboard on :8402
```

### One command (the CLI)

`sdk/tab402_cli.py` wraps the same reads and payments for a terminal, which is how a judge or a
developer usually pokes at a deployment first:

```bash
python3 sdk/tab402_cli.py lab                      # what the live contract would accept or refuse
python3 sdk/tab402_cli.py state                    # balances, fee, every session, receipts
python3 sdk/tab402_cli.py tree --tab 0x5fC5…e6Ff  # the delegation tree, parents above children
python3 sdk/tab402_cli.py preview --session 11 --amount 0.3
python3 sdk/tab402_cli.py verify --tx 0x2648…473f  # re-read one payment from its receipt
```

`pay` and `recover` take a session key and do the same signed flow as the SDK:

```bash
python3 sdk/tab402_cli.py pay --key 0x… --tab 0x… --session 11 --resource /api/v1/sentiment
python3 sdk/tab402_cli.py recover --key 0x… --tab 0x… --session 11 --resource … --order 0x…
```

### Python SDK

Any agent framework that already talks to an EVM chain can pay a Tab402 resource in three lines:

```python
from sdk.tab402_client import Tab402Client

client = Tab402Client(private_key, tab_address)   # finds this key's live session
quote = client.quote(payee, 250_000)               # {"code": 0, "fee": 7500, "merchantNet": 242500, …}
body = client.fetch("https://tab402.amerb.com/api/v1/market-signal")   # pays, returns the data
```

`client.pay(url)` also returns the receipt and every step of the exchange (including the fee split
the contract will apply); `client.recover(url, order_id)` re-downloads a body after a lost response
without paying again; `DeliveryIncomplete` tells you a charge settled but its data did not arrive
(recover it, do not pay again); `max_price` is a local ceiling checked before anything is signed, and
`PaymentRequired` carries the refused terms. See [`sdk/README.md`](sdk/README.md).

### Sell: turn any route into a paid resource (ten lines)

The client above had no counterpart: a merchant became a Tab402 resource by copying the reference
server. `sdk/tab402_merchant.py` is that counterpart — one WSGI middleware that works under Flask,
Django, Bottle or the standard library:

```python
from flask import Flask, jsonify
from sdk.tab402_merchant import Tab402Merchant, Tab402Middleware

app = Flask(__name__)
tab = Tab402Merchant(tab=TAB, payee_key=os.environ["MERCHANT_KEY"], rpc_url=RPC)

@app.get("/quote")
def quote():
    return jsonify(pair="TUSD8/USDT", price="1.0000")

tab.price("/quote", "0.001")                        # this route now costs 0.001 tUSD8
app.wsgi_app = Tab402Middleware(app.wsgi_app, tab)  # ← the whole merchant side
```

Per request the middleware answers `402` with the terms, verifies the EIP-712 charge against the
session key (EOA or ERC-1271 contract wallet), asks the contract's `previewCharge` **before**
anything moves, relays `charge()` and pays the gas, runs the handler, and returns its body with
`X-PAYMENT-RESPONSE`. A settled body is kept for one `X-PAYMENT-REFETCH` re-download by the same
session key, so a lost response is never a second payment — and when no body was kept (a handler
that raised after the charge, a restart), the merchant re-reads `receiptOf` and re-runs the handler
rather than charging again. The price is the merchant's and the
limits are the contract's — a client cannot talk either down.

`examples/paid_api.py` is the whole thing in one runnable file (a priced `/quote` and `/health`),
and it is **live as a separate service**: <https://tab402.amerb.com/shop/quote> answers `402` with
its own terms, and the operator paid it through the buyer SDK —
[`0x8bbb0223…72436bd`](https://explorer-test.qday.info/tx/0x8bbb0223f6021dda89f736baf83433222ada0636de79384845d1a462f72436bd),
0.001 tUSD8, session #15, memo `keccak("/shop/quote")`. A merchant two files away from its first
settlement.
`sdk/test_merchant.py` runs the middleware behind a real WSGI server and pays it with the real
client: **42 tests**, no chain needed (that is the one piece a merchant already has). See
[`sdk/README.md`](sdk/README.md#merchant-side).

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
nginx server block (Cloudflare-only origin) in front of `127.0.0.1:8402`. `ops/top_up.py` funds the tab
and opens a fresh root + child session pair without redeploying any contract.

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
| `OWNER_KEY` | server (optional) | only for the demo revoke / withdraw buttons and the visitor session (`POST /demo/session`); never needed for payments |
| `DEMO_SESSION_MAX`, `DEMO_SESSION_CAP`, `DEMO_SESSION_FLOOR` | server (optional) | visitor sessions per IP per hour (3), tUSD8 per visitor session (0.30) and the balance below which the demo stops handing them out (0.60) |
| `HOST`, `PORT`, `NETWORK_NAME` | server | bind address, port, label shown in the dashboard |

The fee rate and the registry are **not** environment variables: they are read from the tab
(`feeBps()`, `facilitator()`, `payeeRegistry()`), so the dashboard cannot disagree with the chain.

`ops/testnet_run.py` needs `secrets/deployer.txt` (a funded test key) and writes
`secrets/testnet-keys.json`, `secrets/testnet-state.json` and `.env.testnet`; all three are
git-ignored. `secrets/deployer.txt` here is the throw-away test wallet funded from the QDay
Discord faucet — it controls the deployed tab, so it is never committed either. The fee collector
key is generated into `secrets/testnet-keys.json` on first run.

The dashboard (`web/`) is a zero-dependency page served by the merchant API: tab balance, the
session tree with live budget bars, the paid catalogue with "agent A buys / agent B buys"
buttons, the animated payment stepper (challenge → policy → sign → settle → receipt) with the
plain-language refusal and the on-chain receipt, live **economics** (fee collected, read from
`FeePaid`), the **payee identity** panel with an address lookup against the registry, and the
receipts table with the per-charge split.

`make demo` writes `evidence/demo-run.json` and `evidence/DEMO_RUN.md`;
`make testnet` writes `evidence/testnet-run.json` and `evidence/ONCHAIN_RUN.md`;
`ops/adversarial_run.py` writes `evidence/adversarial-run.json` and `evidence/ADVERSARIAL_RUN.md`;
`ops/capture_ui.py` refreshes the screenshots in `evidence/`. [`evidence/forge-test.log`](evidence/forge-test.log)
is the captured `forge test` output behind the report (the 29 Nov capture shows the 79 tests the
suite had then; the current suite is 86).

## 6. Tests

```
57 tests passed (unit, boundary, permission, failure-rollback, audit regressions, fuzz with 256 runs each)
19 tests passed (the v2 surface: fee split, receipts, previewCharge, registry gate, ERC-8004 adapter)
19 tests passed (the v3 surface: publishing and repricing a menu, the price gate before the caps,
               enforcement on/off, per-payee menus, quote() naming the published price, a fuzz test
               that only the published amount settles, and tightenSession narrowing a live mandate)
 6 invariants passed over a fuzzed handler (64 runs x 64 calls each: ledger, caps, ancestors, revocation, replay, fee split)
 1 scripted test proving that handler settles, delegates and freezes for real
 3 tests passed (fork of live Aevum: real tUSD8, real EntryPoint, real chain id)
120 tests passed (merchant server: quote binding, replay + re-download proof, lost-response recovery, restart durability, settlement-before-delivery, store write failures, pending-tx revert release, ERC-1271, HTTP, verifier, fee pairing, the read-only tab inspector, the visitor session endpoint, the policy lab's menu-aware selection, /api/menu, and the fail-closed challenge on a price the chain does not publish)
11 tests passed (the audit export as a pure function: block order, fee join by transaction hash, six-decimal formatting, the missing-fee row flagged, the subtotals reconciled)
13 tests passed (the `/api/export` contract: the served schema validates a real payload, the totals are the sums, the CSV header and row order are the contract's, an empty tab is still valid, and `/api/export/contract` answers without a chain)
13 tests passed (policy templates: a child is never wider, longer or richer than its parent, and the CLI names the field that breaks)
31 tests passed (Python SDK client: strict terms, live-session discovery, preflight with the resource named, the on-chain menu check before signing, SettlementUnknown and DeliveryIncomplete carrying a recoverable order)
42 tests passed (Python SDK merchant: the 402 terms, EIP-712 and wrong-key refusal, the contract's refusal passed through, one settlement per order under concurrency, a body readable only by the session that paid, re-download proof and the chain rebuild behind it, a re-download that cannot unlock a second route at the same price, `write()` order and duplicate headers, handler failure after a charge, the real client paying the middleware over HTTP, and a route whose price the chain does not publish refused before the order is taken)
```

**105 contract + 230 off-chain (120 server + 11 audit-export + 13 export-contract + 13 policy-template + 31 client SDK + 42 merchant SDK) = 335 tests.**

A fresh clone of this repository was put through the four commands `JUDGE.md` lists and the run is
recorded verbatim in [`evidence/REPRODUCE.md`](evidence/REPRODUCE.md): 12 live checks, 30 on-chain
hashes, 102 contract tests and 230 off-chain tests, 0 failures, with nothing configured.

`tests/test_server.py`, `sdk/test_client.py` and `sdk/test_merchant.py` need no chain and no network
beyond localhost:

```bash
make test-py                         # all six off-chain suites (230)
python3 tests/test_server.py        # merchant: retries, the re-download proof, restarts
python3 tests/test_audit.py         # the ledger as a pure function
python3 tests/test_export_contract.py   # /api/export against its published contract
python3 tests/test_policies.py      # session templates
python3 sdk/test_client.py          # client: strict terms, discovery, what the merchant verifies
python3 sdk/test_merchant.py        # merchant SDK: the same flow as a ten-line integration
```

`contracts/test/SpendTab.t.sol` covers deposit/withdraw permissions, every policy limit, window
rollover, replay, signature binding, revocation cascades, delegation limits, the depth cap,
preview-vs-charge agreement, factory determinism, ERC-1271 contract-wallet keys (accepted with the
wallet's signer, rejected with anyone else's) and three fuzz invariants (accounting, lifetime cap,
child never exceeds parent). `contracts/test/Tab402V2.t.sol` covers the v2 surface: the fee split
paid to merchant and facilitator, the fee counting gross against every budget, one fee per settled
chain, the 5% cap and owner-only setters, the fee fuzz invariant, the on-chain receipt,
`previewCharge`, the registry gate (refused / allowed / cleared, EOA registry rejected), and the
ERC-8004 adapter (owned identity + matching wallet, rotated wallet, burned identity, registry that
reverts, adapter plugged into a live tab). `contracts/test/fork/AevumFork.t.sol` proves the same
contracts work against the **real tUSD8** on Aevum state, including the merchant-relayed gasless
path. See [`TEST_REPORT.md`](TEST_REPORT.md).

### The invariants (not example tests: a fuzzed handler against the whole state machine)

`contracts/test/SpendTabInvariant.t.sol` drives the contract through random, bounded sequences of
the operations a deployment really sees — deposits, withdrawals, root sessions, delegated children,
charges aimed above the caps, an order replayed, revocations, and time moving — and keeps its own
ledger beside the chain's. Six invariants are then checked after every run:

| Invariant | What it rules out |
|---|---|
| `invariant_tokenBalanceMatchesLedger` | money appearing or vanishing: the tab's balance equals deposits − withdrawals − settlements, nothing else |
| `invariant_rootSpendEqualsSettledGross` | double counting: summing root sessions equals summing every settlement, at any depth |
| `invariant_capsAndAncestorsHold` | a session above its per-window or lifetime cap, or a child that outspent the key that delegated to it |
| `invariant_revokedTreeCannotSpend` | a session at or below a revoked one spending another wei |
| `invariant_everyOrderSettlesAtMostOnce` | a signature used twice |
| `invariant_feeSplitAddsUp` | the facilitator holding anything but the fees charged, or payees holding anything but gross − fees |

They bite: mutating `_applyPolicy` so a child's spend is not debited to its ancestors makes
`invariant_capsAndAncestorsHold` and `invariant_rootSpendEqualsSettledGross` fail (and the scripted
test with them), so the suite is not passing vacuously. `make test` runs them in about 3 seconds.

## 7. How it maps to the judging criteria

| Criterion | Where it shows |
|---|---|
| 1. UX and presentation | an **"ask the contract" lab** that needs no wallet at all: the page asks the live contract about six current refusals and pairs each with a mined transaction — including the tree one, two siblings overdrawing their parent; a three-step "try it as the agent" tour that gives the visitor's own wallet a real session and watches the contract refuse an overspend; a dashboard with budget bars and plain-language refusals; a receipt that states gross, fee and merchant net; a payee-registry lookup a visitor can run; the agent log shows every step of a payment |
| 2. Demo and verifiable on-chain activity | the lab's verdicts are re-asked from chain on every visit, so the demo cannot drift from the deployment; 5 settled charges in the main run (1.001 tUSD8 gross, 0.030030 fee) and 15 on the live tab as a whole (3.002 gross, 0.0901 fee), plus the menu, deployment, tighten, revoke and withdraw steps; 9 **mined refusals** (price mismatch, unpublished resource, two over-cap spends, a revoked ancestor, an unregistered payee, an unissued session, a parent's window cap, and the sibling overdraw named on the parent); every hash links to the explorer; `ops/verify_chain.py` re-reads every receipt and replays each refusal to the error the contract raised, and `/api/verify` does the same over HTTP |
| 3. Documentation | this README, `docs/ARCHITECTURE.md` (sequence + state machine + failure table), `docs/AUDIT_REPORT.md`, `docs/DEMO_SCRIPT.md`, `docs/SUBMISSION.md`, the env-var table in §5 and `ops/verify_create2.py` (source ↔ deployment check) |
| 4. Innovation | spending *mandates* with hierarchical delegation (an agent sub-contracts part of its budget, bounded by the parent at settlement time); **a price list that is contract state**, so the resource and the exact amount are enforced on chain rather than asserted by the merchant; an identity-verified payee set; and a facilitator fee split inside the settlement — not a plain checkout template. A ten-line merchant SDK turns an ordinary API into a paid resource |
| 5. Technical quality and platform integration | Solidity 0.8.24 for Aevum's Shanghai EVM, real tUSD8 (6 dp), EIP-712, ERC-1271, an ERC-8004 identity adapter, on-chain receipts and an on-chain menu, merchant relayer so the agent needs no gas, 105 contract tests (six of them invariants over a fuzzed handler) plus 230 off-chain tests (335 in total), and a CI workflow that runs all of them |
| 6. Real-world utility | metered API billing for agents: the buyer is a program, the seller is an API, the risk is a leaked key. The 97/3 split is **live**, not a slide: the collector holds exactly the fees of the recorded run, so the operator's revenue is on chain and auditable. A three-line Python **buyer** SDK lets any agent pay; a merchant-side SDK that turns an endpoint into a paid one is roadmap item 4 (§9) |
| 7. Safety and controls | caps, expiry, allowlist, payee identity registry, instant revocation, least privilege, audit events + on-chain receipts, no lock-up, documented limits; the invariants above assert them over random sequences instead of a few examples; the site never holds a visitor's key |

## 8. Economics: who pays whom

A per-call price has to survive per-call fees. A settled charge is one transaction that moves two
transfers and writes a receipt, so the whole payment costs the gas of a `charge` — **257,286 gas** for
a root session and **277,441** for a delegated one in the recorded runs, about **0.00026–0.00028 tQDAY**
at 1 gwei — instead of a percentage plus a fixed fee.

| Party | Gets | Pays |
|---|---|---|
| Merchant | **97%** of the charge, straight to its address in the settlement transaction | the settlement gas when it relays its own calls |
| Facilitator | **3%** for relaying and verifying the settlement, which is what makes the agent gasless | the gas it would pay to relay — on this deployment the merchant relays itself, so the fee collector is paid without doing that work |
| Owner | everything unspent, withdrawable at any time | tab administration (deposit, open session) |

With that split a $0.25 API call costs about $0.0077 in fees — against a card processor's
$0.30 fixed fee, which is larger than the payment itself. This is not a plan: the live tab has
`feeBps = 300`, the facilitator exists as its own address, `FeePaid` is emitted for every charge,
and the collector's balance equals the sum of those events (see
`evidence/testnet-run.json → flows.v2.fee`). If the merchant is also the facilitator (as on this
deployment) the fee is still taken but lands in its own address, so its net cost is the gas; the
owner can also set `feeBps = 0` and settle with no fee at all.

## 9. Roadmap

1. Session keys as ERC-4337 smart accounts (EntryPoint v0.7 is already deployed on Aevum) so a
   session can be rotated without a new key file.
2. Point the identity gate at a production ERC-8004 identity registry (the adapter is already in
   this repository and tested); add reputation reads so a merchant can price by agent reputation.
3. x402 facilitator compatibility: settle through QDay's facilitator instead of the merchant's
   own relayer, keeping this contract as the policy layer.
4. ~~A merchant SDK that turns any HTTP endpoint into a paid resource in ~10 lines.~~ Done for
   Python/WSGI (`sdk/tab402_merchant.py`); a Node `express` middleware and an ASGI variant are the
   next step.

## 10. Repository layout

```
contracts/          Foundry project: SpendTab.sol, SpendTabFactory.sol, PayeeRegistry.sol,
                    ERC8004IdentityAdapter.sol, tests, fork tests
server/             merchant API: 402 challenges, verification, settlement, dashboard API
agent/              agent client: reads the challenge, guards locally, signs, pays
sdk/                Python SDK: Tab402Client(private_key, tab, session_id).fetch(url) to buy,
                    tab402_merchant.py to sell (ten-line WSGI middleware), and tab402_cli.py
web/                dashboard (no build step)
ops/                demo.py (local fork run), testnet_run.py (live run), adversarial_run.py
                    (rogue keys refused on chain), top_up.py (rotate sessions), verify_create2.py,
                    deploy_public.py, capture_ui.py, record_demo.py
lib/                shared chain helpers (web3, EIP-712 signing, receipts) + the checked-in ABIs
tests/              off-chain tests: merchant quote/replay/ERC-1271 behaviour over real HTTP
evidence/           recorded runs (json + markdown), screenshots, deployment txs, verify output
docs/               architecture, audit report, competitive review, demo script, submission checklist
```

## 11. What changed on 2–3 Dec 2026

1. **The lab ("ask the contract").** The recurring criticism of the first two builds was that a
   judge had to take the page's word for what the contract does: the description had no hashes, the
   owner UI was a script, and "two siblings exhaust the parent" was only a test name. This round
   fixes the third and, more to the point, the problem behind all three — a reader had to trust the
   page. `GET /api/lab` now asks the live contract `previewCharge()` about five scenarios
   picked from the tab's real session tree, names the session in the chain that refuses, and pairs
   each answer with a mined transaction. It needs no wallet, no test tokens and no gas.
2. **A restart no longer looks broken.** The whole-page snapshot is persisted to the state directory
   and reloaded at startup, so a deploy or a crash serves the previous minute's numbers while the
   fresh snapshot builds, instead of making the first visitor wait for a scan of every `Charged` log.
   Cold builds are also single-flight: two requests no longer scan the same logs twice.
3. **Tests: 219.** 13 new off-chain tests cover the lab's selection (which session, how much, which
   refusal), the ancestor naming, the input guards and both endpoints.
4. **A merchant-side SDK.** `sdk/tab402_merchant.py`: price a route, mount one middleware, done.
   The client half already existed; this is the half that makes an integration out of a demo
   merchant. 33 new tests, run against the real client over HTTP.
5. **The sibling proof, mined.** `ops/sibling_run.py` opened a 0.50 parent and two 0.50 siblings,
   settled 0.25 + 0.20, and then had a sibling ask for 0.10 with 0.30 of its own budget left. The
   contract refused it and named the *parent*: `TotalCapExceeded(17, 100000, 500000)`, a status-0
   transaction. The lab now asks that question live and cites that hash.
6. **Tests: 281.** 86 contract + 134 server (110 route tests, 11 audit-export, 13 policy-template) + 61 SDK.

## 12. What changed on 3 Dec 2026 (after the competitive scan)

The five builds the round-13/14 reviewers named as the field's leaders were read in full (PayWarden,
Quire, Leash, Tab, Signatory) and four things they do better were taken, without changing the
contract:

- **An accounting export** (`GET /api/export?address=…&format=csv|json`, `server/audit.py`): one row
  per settled charge joined to its `FeePaid` event, per-session totals, and a CSV an accountant can
  open. Quire ships Xero/QuickBooks exports and a judge remembers them; a payments product without
  a ledger looked unfinished next to it. **11 tests.**
- **Policy templates** (`policies/`, `sdk/tab402_policies.py`): five reviewable session templates
  (research agent, its sub-agent, CI bot, support agent, payroll run) plus a parent/child check that
  names the field a child would exceed. Leash and PayWarden both start the user from a preset; the
  blank form was ours. **13 tests + `python3 sdk/tab402_cli.py policy`.**
- **An attack map** (`docs/ATTACKS.md`): every attack a tab has to survive — stolen key, dishonest
  merchant, replay, sibling overdraw, revocation races — with the code path and the exact test that
  answers it. PayWarden's 71/71 attack table was the clearest piece of trust-building in the field.
- **The budget bar a judge can see**: the inspector already drew each session's remaining window; the
  export links now sit beside it, so "what is left" and "what was actually paid" are one click apart.

Tests after this round: **281** (86 contract + 134 server + 61 SDK), all green — superseded by §13 the
same day.

## 13. What changed on 3 Dec 2026 (third review round: the two findings, and the numbers)

A judge who read the repository line by line (not just the page) named two defects worth 1–1.5 points
each on a 100-point sheet, plus a documentation problem. All three are closed, and the counts this
page prints now come from the suite itself.

1. **A paid order could be re-downloaded as a different resource.** `receiptOf` names the payee, the
   amount and the fee — not the resource — so the recovery path matched a receipt to a route by
   amount alone. When two routes cost the same, that handed the second one's data to whoever paid
   for the first: buy A, wipe the merchant's cache, read B. The `Charge` memo was already
   `keccak256(path)`, signed by the session key and emitted in `Charged`; the fix is to *read it
   back* and refuse a mismatch. A recovery now succeeds only when the chain says the payment was for
   this path (or the merchant's own order record does, and the chain cannot be asked).
   `ReceiptOf`'s `settledAt` locates the block by binary search over headers, so the log query stays
   a few dozen blocks wide — this RPC refuses `eth_getLogs` ranges over 1,000 blocks.
   **Six server tests, three SDK tests**, including the exact shape that used to pass: two routes at
   one price, no cached body, no order record, 403.
2. **The WSGI shim corrupted a paid answer and could duplicate a header.** `write()` output was
   collected separately and sent before every yielded chunk, so a streamed body came out in the
   wrong order; and a handler's `cache-control` survived next to the middleware's own, sending the
   same header twice. One ordered buffer for both kinds of bytes, and one line per header name
   except `set-cookie` (which is a list by design). **Three SDK tests**, two of them written before
   the fix and failing on it.
3. **`/api/export` is now a contract, not just an endpoint.** `server/audit.EXPORT_SCHEMA` is served
   at `GET /api/export/contract`: field names, types, the CSV column order, the status codes and the
   arithmetic invariants (totals are the sums; each row's net is gross minus fee; a charge without a
   fee row is exported with fee 0 and named in `unmatchedFee`). **13 tests** validate real payloads
   against it, including a comma in a label and an empty tab.
4. **One test count, everywhere.** README, `TEST_REPORT.md`, `docs/DEMO_SCRIPT.md`, the video's
   closing card and the DoraHacks description all say one number, and
   `make test-py` now runs all six off-chain suites (it used to run two of them, which is how the
   drift started).

Tests after this round: **305** (86 contract + 219 off-chain), all green.

## 14. What changed on 4 Dec 2026 — v3: the price list is contract state

The one thing this deployment could describe but not enforce was the link between a payment and the
resource it buys: the `memo` was `keccak256(path)` and inside the signature, but the contract stored
it as an opaque tag. A merchant could quote one price and settle another, and "one payment, one
resource" was a merchant-side rule. v3 makes both contract state:

1. **A menu on the tab.** `setPrice(payee, resource, amount)` — the payee speaks for its own prices,
   the owner may correct one — and `priceListEnforced` as the operator's switch. With it on,
   `charge` requires `memo` to be a published resource of that payee and the amount to be exactly its
   price (`ResourceNotPriced`, `PriceMismatch`), before any budget is touched. Codes `13` and `14` in
   `preview`/`quote`, so the refusal can be explained without a wallet.
2. **`quote()`** returns the refusal code, the split **and the published price**, so an agent can
   show its user "the contract charges 0.25 for this, the merchant asked 0.30" and refuse to sign.
   `Tab402Client` does exactly that when a challenge says the price is enforced on chain.
3. **`tightenSession()`** lets the owner cut a live mandate's caps or expiry without revoking it, so
   a runaway agent can be slowed rather than killed — its receipts and remaining budget survive.
4. **The merchant fails closed on drift**: `/api/menu` compares the tab's prices with the server's
   and every card marks `matches`; a route whose price is not the published one answers `503` with
   both numbers instead of taking an order the contract would refuse.
5. **The lab asks real questions.** Every scenario is now a real resource at its published price, so
   the answer is never "that amount is not a price": nine cards, from the accepted purchase to the
   price mismatch, the unpublished resource, the sibling overdraw and the revoked ancestor.

Deployment and proofs: [`evidence/V3_RUN.md`](evidence/V3_RUN.md) · `ops/deploy_v3.py` (one command,
six settlements and eight mined refusals from a clean deployment) · tests **335** (105 contract + 230
off-chain).

## 15. What changed in v2 (29 Nov 2026)

The first submitted build was a working v1. Two gaps decided the v2 work:

1. **No revenue in the contract.** 97/3 was described on the site but not implemented — a judge
   could fairly say the business model was a slide. v2 implements it on chain: `feeBps` (capped at
   5%), `facilitator`, `FeePaid`, the split inside the settlement, a live "fee earned" figure and a
   per-charge fee column in the dashboard.
2. **No payee identity.** Anyone could be paid within the caps. v2 adds the payee registry gate
   (`PayeeNotRegistered`, preview code 11), the `PayeeRegistry` deployed here, and the
   `ERC8004IdentityAdapter` that reads an ERC-8004 identity registry (`ownerOf` +
   `getAgentWallet`) without changing the tab.

Then two review rounds (a clean judge pass with two models) found three more things, all fixed here:
the paid body could be re-downloaded by anyone holding the public `charge` signature (now needs a
fresh `X-PAYMENT-REFETCH` proof from the session key), claimed and settled orders lived only in
memory (now persisted), and `/api/verify` paired a `FeePaid` event with the first charge of the same
session rather than its own (now paired per charge and payee).

Also in v2: `receiptOf(sessionId, orderId)` — a settled charge leaves a receipt on chain, so
`/api/verify` can compare the event, the split and the stored receipt; `previewCharge` for a
split-aware quote; the `UNKNOWN` refusal code moved from 11 to 12 so it no longer collides with
`NOT_REGISTERED`; sessions re-issued with 30-day / 28-day lifetimes so the judging window
(12–14 Dec) is covered; the origin is Cloudflare-only again (the earlier nginx rule had been
overwritten by a redeploy, which is why it is now generated by `ops/deploy_public.py`).

MIT licensed. Built during the Aevum Builder Challenge #1 build window.
