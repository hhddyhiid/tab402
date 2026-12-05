# Tab402 — the 3:43 demo (script and recorded run)

The recorded video is [`tab402-demo.mp4`](tab402-demo.mp4) (3:43, 1920×1080, captioned, no narration).
The live dashboard it was recorded from is <https://tab402.amerb.com>. The file the site serves is
`web/demo-v3.mp4`, reachable as `/demo-v3.mp4` and `/demo.mp4`; the previous 2:57 cut stays on the
host as `web/demo.mp4` behind `/demo-v2.mp4`, so a redeploy is what republishes either one.

The cut opens with a **46-second one take** recorded live against the deployment: the buyer SDK asks
the separate merchant process for `/shop/quote`, gets a real 402, pays 0.001 tUSD8 inside session #3,
receives the paid body, and the same hash is then re-read from chain 44005 with its `Charged` memo
compared to the memo the challenge named. `python3 ops/record_demo_live.py` records it; the run's
commands, output and hash are in `evidence/demo-live-run.json`.

Demo Day gives the top projects a 3–5 minute call. This is the run sheet: what to show, in what
order, and the line to say. Every number below comes from chain 44005, so the same flow reproduces
on the live testnet.

**Lead with the tree, not the caps.** Dozens of submissions already sell "capped, expiring,
revocable session keys". The one thing almost none of them does is a budget an agent can
*sub-delegate* while the contract still bounds it — that is the first twenty seconds.

## Prep

| What | How |
|---|---|
| Dashboard | <https://tab402.amerb.com> — buys are open to any visitor; the owner buttons need `?token=…` (`secrets/public-demo.json` on the host) |
| Owner actions | open the URL with `?token=<DEMO_ADMIN_TOKEN>`; the page keeps it in `sessionStorage` and strips it from the address bar |
| Explorer | <https://explorer-test.qday.info/address/0x5fC5AD048bB091A8Ba25110791a78D5Fb30ce6Ff> |
| Local fallback | `make serve` (merchant API + dashboard on `http://127.0.0.1:8402` with `.env.testnet`) |
| Material | `python3 ops/record_demo_v3.py --prepare` (the CSV + JSON once, the policy CLI, the shop check) then `--record` (drives Chromium, cuts the MP4) |
| Session budget | the demo's agent A/B pair is what the buy buttons spend (this cut: #3 / #4, as `/api/state` reports); `ops/top_up.py --deposit 0.5 --child-total 1.0` opens a fresh pair when the child runs out, then redeploy so the server picks the new ids up |
| The one take | `python3 ops/record_demo_live.py` — runs `ops/shop_probe.py`, `sdk/tab402_client.py` and `ops/verify_chain.py --text` for real while recording; it spends 0.001 tUSD8 and writes `evidence/demo-live-run.json` |

The live tab holds a fresh root session (agent A) and one delegated child (agent B); the child's
per-charge cap is below the forecast price so the refusal beat reproduces. The dashboard names
whichever pair is current (this cut: #3 / #4).

## Beats (as recorded, 3:43)

**0:00 — title (6 s).** "Give an AI agent a budget, not your wallet."

**0:06 — one take, live (46 s).** No cards: a styled terminal window runs three commands against the
deployment while the camera records, and prints their real stdout. `ops/shop_probe.py` gets the real
402 — 0.001000 tUSD8, price enforced on chain (`chain:priceOf`), memo `0xcd56…8893` =
`keccak256("/shop/quote")`. `sdk/tab402_client.py … --session 3` signs the EIP-712 charge, the
merchant relays it, and the paid body comes back with its receipt: tx `0x04f9f6f7…`, fee 0.000030,
merchant net 0.000970. `ops/verify_chain.py --tx … --memo … --text` reads the same hash from chain:
block 4,951,060, status 1, `Charged(session 3, 0.001000, memo = the challenge's memo OK)`,
`FeePaid(0.000970 merchant · 0.000030 facilitator)`.

**0:58 — the lab, no wallet (16 s).** The first screen asks the live contract, not the viewer: seven
`previewCharge()` questions against the tab's current session tree — including the sibling pair that
already spent 0.45 of the parent's 0.50 and is refused by the parent. Each answer carries a mined
transaction.

**1:14 — the tree (8 s).** Agent A's root session and the narrower one it delegated to agent B;
settlement debits every level.

**1:22 — one real payment (17 s).** Agent B buys the 0.20 settlement-health call: 402 challenge,
policy check, EIP-712 signature, the merchant relays settlement, the receipt states the tx, the
gross charge, the 3% fee and the merchant net. The trace under it shows the session budget left.

**1:39 — the ledger is a contract (6 s).** `GET /api/export/contract`: field names, the CSV column
order, the status codes, the invariants.

**1:45 — the ledger, unedited (10 s).** `GET /api/export?format=json`: 41 charges, gross 7.259000,
fee 0.217770, net 7.041230 tUSD8, `unmatchedFee` empty.

**1:55 — the same CSV as a sheet (11 s).** 11 columns, one row per charge, the totals the sums of the
rows. This is the file an accountant opens.

**2:06 — a policy template that refuses (11 s).** `python3 sdk/tab402_cli.py policy-show research-agent
--parent 16 --parent-doc research-child` names every field that is wider, longer or richer than the
parent.

**2:17 — the sibling refusal, mined (12 s).** On the explorer: block 4,720,934, status **Failed**,
revert data `0xfa0f3c69` = `TotalCapExceeded(17, 100000, 500000)` — the contract names the parent
while the asking sibling still holds budget of its own.

**2:29 — one payment buys one resource (11 s).** The SDK's own shop, two routes at one price:
`/shop/signal` paid, re-downloaded (200), and `/shop/quote` refused with the same order id (403).
The binding is the signed `keccak256(path)` memo in the `Charged` event.

**2:41 — the ten-line integration (9 s).** `Tab402Merchant` + one middleware + a three-line handler.

**2:50 — the live 402 (6 s).** `/shop/signal` answers with the challenge: price, memo, deadline and
the EIP-712 shape a wallet needs.

**2:56 — verify without trusting the merchant (10 s).** `/api/verify?tx=…` re-reads the receipt, the
`Charged` and the `FeePaid` events from chain.

**3:33 — closing card (10 s).** 335 tests (105 contract + 230 off-chain), the live URLs, the on-chain price list, the 97/3
split.
