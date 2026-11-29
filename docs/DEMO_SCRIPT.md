# Tab402 — 3-minute demo script

Demo Day gives the top five projects a 3–5 minute video call. This is the run sheet: what to
show, in what order, and the line to say. Every number below is from the recorded run in
`evidence/testnet-run.json`, so the same flow reproduces on the live testnet.

Prep: `make serve` (merchant API + dashboard on `http://127.0.0.1:8402`) with `.env.testnet`
loaded, explorer open on the tab address, and the agent terminal beside it.

---

**0:00 — the problem (15 s)**

> "An AI agent that can call an API also has to be able to pay for it. Today you either give it a
> funded wallet — and one prompt injection drains it — or you approve every call by hand. Tab402
> makes the *budget* the thing you hand over, not the key."

**0:15 — the tab (25 s)**

Show the dashboard top row: **tab balance**, **merchant received**, **charges settled**.

> "The owner deposited 1.75 tUSD8 into one contract. That contract is the account. The agent has no
> wallet, no balance and no gas — only a session key that can produce charges inside a policy."

**0:40 — the policy (30 s)**

Point at session 1's card: per charge 0.50, window 1.50 / hour, lifetime 2.00, expires in 7 days, and the budget bar that shows what is left.

> "Every debit is checked against three caps, an expiry and an optional payee allowlist. All of it
> on chain, before a token moves. Revoking is one transaction and it is immediate — no cooperation
> from the agent, no waiting for a cache to expire."

**1:10 — a paid API call (40 s)**

Press **Agent A buys market-signal**. Read the log out loud as it fills:

> "1 — the call gets 402 with the merchant's terms: 0.25 tUSD8, one order id, a deadline.
> 2 — the agent reads its remaining budget from the chain: 0.50 per charge, 1.50 in the window.
> 3 — it signs an EIP-712 charge. The key never leaves the agent.
> 4 — the merchant checks the price, the payee, the signature and the policy, then settles.
> 5 — receipt: tx hash, and the data comes back with it."

Open the tx in the explorer next to the dashboard receipt row.

**1:50 — the caps actually bite (30 s)**

Press **Agent B buys market-signal** (0.25 > its 0.20 cap), then press **Agent A buys forecast**
until the window refuses.

> "Refused before signing, with a plain-language reason and the id of the level that refused.
> These refusals cost nothing — no transaction, no gas."

**2:20 — delegation (30 s)**

Point at session 2: parent 1, per charge 0.20, lifetime 0.40.

> "Agent A hired agent B and gave it part of its budget — as a child session. B's spend draws down
> A's window and lifetime budget too, so an agent cannot subcontract its way around its own cap.
> Revoking A kills B. That is enforced by walking the ancestry at settlement, not by a dashboard."

**2:50 — revocation and exit (25 s)**

Press **Revoke root session**, then **Agent A buys sentiment** (refused: inactive), then
**Withdraw 1.00 tUSD8**.

> "One transaction freezes every descendant. And the unspent budget is never locked: the owner
> withdraws it whenever they like."

**3:15 — close (15 s)**

> "Tab402: 55 tests, 5 real charges on Aevum testnet, a real merchant relayer so agents need no
> gas, and a spending primitive that any API can adopt in an afternoon. The repo, the addresses
> and every transaction hash are in the README."

---

## Backup evidence if the live dashboard misbehaves

1. `evidence/ONCHAIN_RUN.md` — the recorded run with every explorer link.
2. `python3 ops/demo.py` — reproduces the whole flow on a local fork of Aevum in about 40 seconds,
   no faucet needed.
3. `cd contracts && forge test` — 55 tests, including 3 that fork live Aevum state.

## Questions to have answers for

* **Why not just a smart account?** A session key on a plain contract means any wallet, script or
  server can be the agent. ERC-4337 (EntryPoint v0.7 is already live on Aevum) can host the key
  later without touching the tab.
* **What if the session key leaks?** The attacker inherits a capped, expiring, revocable
  allowance and cannot withdraw the balance; the owner revokes in one transaction.
* **Who pays gas?** The merchant does, as relayer, because it is the party that wants the payment.
  The agent only needs gas to administer its own delegated sessions.
* **What's novel?** Hierarchical mandates: an agent can hand a narrower budget to another agent,
  and the child is bounded by both policies, checked on chain at settlement.
