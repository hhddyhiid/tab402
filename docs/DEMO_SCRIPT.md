# Tab402 — 3-minute demo (script and recorded run)

The recorded video is [`tab402-demo.mp4`](tab402-demo.mp4) (3:00, 1920×1080, captioned, no narration).
The live dashboard it was recorded from is <https://tab402.amerb.com>.

Demo Day gives the top projects a 3–5 minute call. This is the run sheet: what to show, in what
order, and the line to say. Every number below comes from chain 44005, so the same flow reproduces
on the live testnet.

**Lead with the tree, not the caps.** Dozens of submissions already sell "capped, expiring,
revocable session keys". The one thing almost none of them does is a budget an agent can
*sub-delegate* while the contract still bounds it — that is the first 40 seconds.

## Prep

| What | How |
|---|---|
| Dashboard | <https://tab402.amerb.com> — buys are open to any visitor; the owner buttons need `?token=…` (`secrets/public-demo.json` on the host) |
| Owner actions | open the URL with `?token=<DEMO_ADMIN_TOKEN>`; the page keeps it in `sessionStorage` and strips it from the address bar |
| Explorer | <https://explorer-test.qday.info/address/0x64b6549d64De6B51CC75948932135f9C4203E4AD> |
| Local fallback | `make serve` (merchant API + dashboard on `http://127.0.0.1:8402` with `.env.testnet`) |

The live tab holds a fresh root session (agent A) and one delegated child (agent B); the child's
per-charge cap (0.25) is deliberately below the 0.35 forecast price so the refusal beat reproduces.
`ops/top_up.py` re-issues both sessions, so the ids in the video (#8 / #9) differ from the ids live
today (#10 / #11) — the dashboard names whichever pair is current.

## Beats (as recorded)

**0:00 — title (9 s).** "Give an AI agent a budget, not your wallet."

**0:00 before anything else, if the judge has no wallet:** open <https://tab402.amerb.com/#lab-heading>.
Five cards ask the live contract what it would do — a real settlement, a per-charge refusal, an
unregistered payee, a sub-agent under a revoked ancestor, and a session that was never issued — and each
answer carries a mined transaction where the same thing happened. Thirty seconds, no wallet, no gas.

**0:09 — the dashboard, live (7 s).**
> "Everything here is chain 44005, read from the tab contract: balance, what this tab has paid, and
> how many charges settled."

**0:16 — the tree (24 s).** Point at the session cards.
> "The root session is agent A's budget: 0.50 per charge, 2.00 per hour, 5.00 lifetime. Session 9
> is a narrower budget A delegated to agent B — 0.25 per charge, 1.20 lifetime, same merchant only.
> A child can never outspend its parent: settlement walks the whole chain and debits every level."

**0:40 — agent B pays (20 s).** Press **Agent B** on *Settlement health* (0.20).
> "1 — the call gets 402 with the merchant's terms: 0.20 tUSD8, one order id, a deadline.
> 2 — the agent reads its remaining budget. 3 — it signs an EIP-712 charge; the key never leaves the
> agent. 4 — the merchant relays settlement, so the agent needs no gas. 5 — receipt: tx hash, the
> gross charge, the 3% fee, what the merchant netted, and the data comes back with it."

**1:00 — both bars moved (8 s).** Scroll back to the sessions.
> "B spent its own budget and A's window was debited in the same settlement. That is the delegation
> guarantee, enforced on chain."

**1:10 — a refusal (12 s).** Press **Agent B** on *Budget runway* (0.35 against a 0.25 cap).
> "Refused before signing, with the session named — no transaction, no gas."

**1:22 — revoke (8 s).** Press **Revoke root session #8** (the newest live root at recording time).
> "One flag, constant gas, no scanning of children. B and every future sub-agent under it are dead."

**1:32 — the contract says no (10 s).** Press **Agent B** on any resource.
> "The tab itself refuses: session revoked. That is the whole guarantee — revocation needs no
> cooperation from the agent and no cache to expire."

**1:43 — economics (14 s).**
> "The split is live, not a slide: `feeBps` is 300 on chain, the fee comes out of the same
> transaction that pays the merchant, and the tab's own fee-earned figure is read from its `FeePaid`
> events. 97% merchant, 3% facilitator — ~$0.0077 on a $0.25 call against a card's $0.30 fixed fee."

**1:56 — payee identity (12 s).** Scroll to *Payee identity*, paste an address the registry does not
list (agent A's own address works as the example).
> "v2 adds the other half of the risk: who the tab is allowed to pay. This lookup is the same
> `isRegistered` the contract calls at charge time — an unregistered address is refused with preview
> code 11, so a compromised agent cannot redirect a payment to itself. The adapter in the repo reads
> an ERC-8004 identity registry (`ownerOf` + `getAgentWallet`) without changing the tab."

**1:57 — close (15 s).** The SDK card.
> "Three lines in Python and any agent can pay for an API call. 86 contract tests, 133 off-chain
> tests, five `Charged` and five `FeePaid` settlements plus four mined refusals on chain 44005."

## Backup evidence if the live dashboard misbehaves

1. `evidence/ONCHAIN_RUN.md` — the recorded main run, every explorer link.
2. `evidence/ADVERSARIAL_RUN.md` — the three refusals the contract made on chain (`status 0`).
3. `evidence/ui-dashboard.png`, `evidence/ui-payment-flow.png` — the live deployment, captured by
   `ops/capture_ui.py`.
4. `python3 ops/demo.py` — the whole flow on a local Aevum fork in under a minute, no faucet.
5. `cd contracts && forge test` — 86 tests, three of them forking live Aevum state.

## Questions to have answers for

* **How is this different from Leash / PayWarden / Pay402?** Those are single-level allowances.
  Tab402's session tree is enforced at settlement over the whole ancestry, and refusals name the
  level that refused. Show the child's charge and the parent's bar moving — not the cap table.
* **Why not just a smart account?** The session key may be an EOA *or* any ERC-1271 wallet (Safe,
  4337 account, a post-quantum wallet) — both paths are tested — and the tab stays a plain contract
  so any script or server can be the agent without a bundler.
* **Why one transaction per call when payment channels batch (e.g. "Tab")?** Per-call finality and a
  per-call audit trail at ~0.00014 tQDAY paid by the merchant, and no channel state to close. A
  batch settler can sit on top of the tab later — the tab is the policy layer, not the settlement
  layer.
* **What if the session key leaks?** The attacker inherits a capped, expiring, revocable allowance
  and cannot withdraw the balance; revoking the root kills the subtree in one transaction.
* **Who is the customer, and what do you charge?** The merchant that sells API calls to agents: it
  already charges a spread per call and pays the gas. The tab takes 3% of every settlement for the
  facilitator that relays and verifies — live on chain (`feeBps = 300`), capped at 5%. It is the
  owner's setting: `feeBps = 0` switches it off, and if the merchant is its own facilitator the fee
  simply lands in the merchant's own address (so its net cost is the gas).
* **What about ERC-8004?** The tab verifies payees against a registry; the adapter that reads an
  ERC-8004 identity registry (`ownerOf`, `getAgentWallet`) ships in this repo and is unit-tested
  against a spec-shaped mock. Aevum testnet has no ERC-8004 registry deployed, so the live tab points
  at `PayeeRegistry` — one `setPayeeRegistry` call moves it when one exists. ERC-1271 still means a
  session key can be a post-quantum wallet today.
