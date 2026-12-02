# Tab402 — 2:15 demo (script and recorded run)

The recorded video is [`tab402-demo.mp4`](tab402-demo.mp4) (2:15, 1920×1080, captioned, no narration).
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

## Beats (as recorded, 2:15)

**0:00 — title (6 s).** "Give an AI agent a budget, not your wallet."

**0:07 — the lab, no wallet (37 s).** The first screen asks the live contract, not the viewer:
five `previewCharge()` questions against the tab's current session tree. Show the per-charge
refusal, then the revoked-ancestor card: the refusal names the ancestor while the child's own
permit is still live. End on the mined transaction under each card.

**0:44 — the tree (16 s).** Agent A's root session and the narrower one it delegated to agent B;
the child's window and lifetime budgets are the ones the contract enforces at settlement.

**1:00 — one real payment (20 s).** Agent B buys the 0.20 settlement-health call: 402 challenge,
policy check, EIP-712 signature, the merchant relays settlement, the receipt states the tx, the
gross charge, the 3% fee and the merchant net.

**1:20 — closing card (15 s).** The three-line SDK and the counts. The recorded card says 86
contract + 133 off-chain (219); the repository is now at 86 + 161 (247) after the merchant SDK, so
re-record the card if the video is refreshed.

