# Tab402 — 3-minute demo script

Demo Day gives the top five projects a 3–5 minute video call. This is the run sheet: what to
show, in what order, and the line to say. Every number below is from the recorded runs in
`evidence/`, so the same flow reproduces on the live testnet.

**Lead with the tree, not the caps.** Thirty of the ~125 submissions already sell "capped,
expiring, revocable session keys". The one thing none of them does is a budget that an agent can
sub-delegate and that the contract still bounds — that is the first 40 seconds.

Prep: `make serve` (merchant API + dashboard on `http://127.0.0.1:8402`) with `.env.testnet`
loaded, explorer open on the tab address, and the agent terminal beside it.

---

**0:00 — the problem, in one move (15 s)**

> "When an orchestrator agent hires sub-agents to buy data across several APIs, a flat spending
> limit does not help: the orchestrator cannot hand a slice of its own budget to a helper without
> losing control of it. Tab402 makes the budget delegable — and the contract, not the client,
> keeps the child inside the parent."

**0:15 — the tree (30 s)**

Point at the session cards: session 1 (root, agent A) and session 2 (child, agent B), with the
parent arrow and the two budget bars.

> "The owner deposits tUSD8 into one SpendTab and gives agent A a session. A opens a narrower child
> for B: 0.20 per charge instead of 0.50, 0.40 lifetime instead of 2.00, same merchant only.
> When B pays, *both* bars drop — settlement walks the whole ancestry and debits every level."

**0:45 — a paid call, with the delegation visible (40 s)**

Press **Agent B buys sentiment** (0.20). Read the stepper as it fills:

> "1 — the call gets 402 with the merchant's terms: 0.20 tUSD8, one order id, a deadline.
> 2 — the agent reads its remaining budget from the chain.
> 3 — it signs an EIP-712 charge; the key never leaves the agent.
> 4 — the merchant relays it, so the agent needs no gas and no tQDAY.
> 5 — receipt: tx hash, and the data comes back with it."

Point at session 1's bar: it moved too. Open the tx in the explorer beside it.

**1:25 — the caps bite, and the contract is what bites (35 s)**

Press **Agent B buys market-signal** (0.25 > its 0.20 cap).

> "Refused before signing, with the id of the level that refused — no transaction, no gas."

Then show the adversarial run: a rogue key that *ignores* the guard and has the merchant relay the
charge anyway is still refused by the contract, with a mined, reverted transaction and a named
error — `PerChargeCapExceeded(4, 250000, 100000)` — and the same for a non-allowlisted payee
(`PayeeNotAllowed`) and for spending after a revoke (`SessionInactive(3)`).

**2:00 — revocation cuts the subtree (30 s)**

Press **Revoke root session**, then have agent B try to pay.

> "One flag, constant gas, no scanning of children. B is refused because its chain contains an
> inactive session, and `status()` names session 1 as the one that killed it. No cooperation from
> the agent, no waiting for a cache."

**2:30 — exit (20 s)**

Press **Withdraw** (it takes the whole remaining balance).

> "Unspent money is never locked: the owner withdraws it at any moment, with sessions still live."

**2:50 — close (20 s)**

> "Tab402: 59 tests including fork tests against the real tUSD8, 24 real transactions across the two
> Aevum runs, five `Charged` settlements and three mined refusals. The repo, the addresses and
> every hash are in the README."

---

## Backup evidence if the live dashboard misbehaves

1. `evidence/ONCHAIN_RUN.md` — the recorded main run with every explorer link.
2. `evidence/ADVERSARIAL_RUN.md` — the three refusals the contract made on chain.
3. `python3 ops/demo.py` — reproduces the whole flow on a local fork of Aevum in under a minute,
   no faucet needed.
4. `cd contracts && forge test` — 59 tests, including 3 that fork live Aevum state.

## Questions to have answers for

* **How is this different from Leash / AevumGuard / Pay402?** Those are single-level allowances.
  Tab402's session tree is enforced at settlement over the whole ancestry, and refusals name the
  level that refused. Show session 2's charge and session 1's bar moving — not the cap table.
* **Why not just a smart account?** The session key may be an EOA *or* any ERC-1271 wallet (Safe,
  4337 account, a post-quantum wallet) — both paths are tested — and the tab stays a plain contract
  so any script or server can be the agent without a bundler.
* **What if the session key leaks?** The attacker inherits a capped, expiring, revocable allowance
  and cannot withdraw the balance; revoking the root kills the subtree in one transaction.
* **Why one transaction per call when payment channels batch?** Per-call finality and a per-call
  audit trail, at ~0.00014 tQDAY paid by the merchant. A channel or batch settler can sit on top of
  the tab later — the tab is the policy layer, not the settlement layer.
* **Who is the customer, and what do you charge?** The merchant that sells API calls to agents:
  it already charges a spread per call and pays the gas; a hosted facilitator (settle-and-verify as
  a service) is the later paid tier.
* **What about ERC-8004 / post-quantum?** Not integrated yet and we do not claim it. ERC-1271 means
  the key can be a post-quantum wallet today; ERC-8004 payee identity is the next roadmap item.
