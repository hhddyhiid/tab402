# Tab402 Python SDK

**Pay a per-request API from an AI agent without giving the agent money.**

The agent signs with a *session key*. The money stays in the `SpendTab` contract, which enforces
the per-charge cap, the window budget, the lifetime budget, the expiry, the payee allowlist and the
payee identity registry before a single token moves. The merchant relays the settlement, so the agent needs no gas.

```python
from sdk.tab402_client import Tab402Client

client = Tab402Client(private_key, tab_address)   # 1. the tab and the session key
payment = client.pay("https://tab402.amerb.com/api/v1/market-signal")  # 2. pay + fetch
print(payment.body["data"], payment.receipt.tx_hash)            # 3. the data and its receipt
```

`client.fetch(url)` is the shortest form when only the body matters.

## Install

The SDK uses the repository's three dependencies and nothing else:

```bash
pip install web3==8.0.0 eth-account==0.14.0 eth-abi==6.0.0
```

Keep `sdk/` and `lib/` beside each other (or `pip install -e .` once a package layout lands); the
client imports `lib.tab402` for the EIP-712 helpers and the checked-in ABI.

## What a call does

| Step | Wire | Who enforces it |
|---|---|---|
| 1 | `GET /resource` → `402` + `X-PAYMENT-REQUIRED` (tab, chain, payee, amount, orderId, deadline) | the merchant sets the price |
| 2 | client checks tab / chain / payee / `max_price` **before** signing | the client's own ceiling |
| 3 | client calls the contract's `preview()` and signs only if it says yes | the **contract** — before a signature is spent |
| 3b | client signs the EIP-712 `Charge`, memo = `keccak256(resource path)` | the merchant verifies, then the contract checks again |
| 4 | `GET /resource` + `X-PAYMENT` → `200` + `X-PAYMENT-RESPONSE` | the merchant relays, pays gas, returns the data |
| 5 | receipt: tx hash, gross amount, the tab's fee, the merchant net, order id | `Charged` + `FeePaid` events, and `receiptOf(sessionId, orderId)` on chain |
| 5b | every paid request also carries `X-PAYMENT-REFETCH`: `Refetch(sessionId, orderId, issuedAt)` signed by the session key, so a retry after a lost response can re-download the body while the public charge signature alone cannot | the merchant, which refuses the body without it |

## API

```python
Tab402Client(private_key, tab_address, session_id=None, *,
             network=None, max_price=None, rpc_url=None, chain_id=None, timeout=60)

client.address                  # the session key's address
client.discover_session()       # session id from the key (read-only RPC), if you did not pass one
client.remaining()              # (window left, lifetime left, per-charge left) in base units
client.quote(payee, amount)     # {"code":0,"fee":…,"merchantNet":…} from the contract's previewCharge
client.preflight = True         # default: ask preview() on chain before signing (refuse there)
client.pay(url_or_path)         # -> Payment(body, receipt, amount, resource, steps)
client.fetch(url_or_path)       # -> body dict, or raises
client.try_fetch(url_or_path)   # -> Payment or None (refusal), for an agent loop
client.recover(url_or_path, order_id)  # re-download a body you paid for after a lost response
```

`recover(url, order_id)` is the "my response was lost" path: it signs a fresh `Refetch` proof for
that order and asks the merchant for the same body again, so an agent never pays twice for the same
purchase because a response timed out or its process restarted.

If the charge settled but the merchant could not read the data it owes you, the answer carries the
receipt and no data, and the client raises `DeliveryIncomplete` (with `.order_id`, `.resource` and
`.receipt`) instead of returning an empty body. The money is spent, so the answer is `recover`, not
a second payment: retry `recover(url, order_id)` until the merchant's data source is back.
A merchant that could not even record the order answers 503 with `charged: false`; the client raises
a plain `Tab402Error` there, because nothing was spent and retrying is safe.

`max_price` is in tUSD8 base units (6 decimals); leave it unset and the client uses the session's
own `perChargeCap`, so a hostile merchant cannot quote above the mandate. `PaymentRequired` carries
the refused `terms`, and every step of the exchange is in `Payment.steps` for logging.

## Merchant side

The other half: `sdk/tab402_merchant.py` turns any HTTP route into a paid resource. One WSGI
middleware — Flask, Django, Bottle, or the standard library:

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

The middleware answers `402` with terms, verifies the EIP-712 `Charge` against the session key (EOA
or ERC-1271 contract wallet), asks the contract's `previewCharge` before anything moves, relays
`charge()` and pays the gas, then runs your handler and returns its body with
`X-PAYMENT-RESPONSE`. A settled body is kept for one `X-PAYMENT-REFETCH` re-download by the session
that paid, so a lost response is never a second payment. If the body was never kept (the handler
raised after the charge landed, or the process restarted), the merchant asks the chain's
`receiptOf`: a settled order paid to this merchant by this session re-runs your handler instead of
charging again.

```python
Tab402Merchant(tab, payee_key, *, rpc_url=None, chain=None, store=None, network=…, ttl=240)
merchant.price(path, "0.001")     # chainable; tUSD8 base units if you pass an int
merchant.handles(path)            # is this path priced?
merchant.prices()                 # {path: "0.001"}
merchant.quote(path, session_id)  # ask the contract what it would do — read-only, no payment
merchant.gate(path, headers)      # the decision without the middleware (WSGI, ASGI, http.server)
```

`gate()` returns an `Answer`: a `402` with the terms, a `200` with a cached body, or a `200` with a
`Grant` — the settlement that happened, whose `remember(body)` keeps the body for a re-download.
That is how a streaming handler (or a non-JSON body) is paid for without buffering.

Two hard edges are handled rather than documented away: a settled body is only re-served to the
session that paid (the order id is public chain data, the body is not), and if the chain says an
order settled but no body was kept (the handler raised, or the process restarted) the middleware
re-runs the handler instead of asking the buyer to pay again. If the settlement's outcome is
unknown — the send failed after the broadcast — the claim is kept, so a retry cannot settle the same
order twice; the buyer recovers by order id.

Honest limits: the quote store and body cache are **in-process** (pass a shared `store=` behind
several workers), and the middleware buffers the paid response (1 MiB default) so it can attach the
receipt — a larger or streaming body uses `gate()` directly.

## CLI

```bash
TAB402_SESSION_KEY=0x… TAB_ADDRESS=0x… python3 sdk/tab402_client.py \
    https://tab402.amerb.com/api/v1/market-signal --session 13 --max-price 0.30
```

Exit code `0` paid, `2` refused by the client's own limits (nothing was signed), `1` error.

## Economics

A per-call price has to survive per-call fees. Settlement is one transaction with two transfers, so
the facilitator can take **3%** while the merchant keeps **97%** — no fixed per-transaction fee to
eat a $0.25 call. The split is a contract feature (`feeBps`, capped at 5%): the live tab on Aevum
runs at 300 bps, the merchant receives `amount - fee` in the same transaction, and the receipt the
client gets back carries both numbers (`receipt.fee`, `receipt.merchant_amount`). `client.quote(payee,
amount)` shows the split before anything is signed.

## Tests

```bash
python3 -m pytest sdk/test_client.py sdk/test_merchant.py -q   # or run either file directly
```

`sdk/test_client.py` (28) runs a fake merchant over real HTTP and verifies the client's signature
the same way the merchant does. `sdk/test_merchant.py` (31) runs the **real middleware** behind a
real WSGI server and pays it with the **real client**: the 402 terms, a wrong key, a tampered
amount, an invented order id, the contract's refusal passed through, one settlement per order under
concurrency, the re-download proof, and a handler that fails after the charge (the buyer gets the
receipt, not a free body). Neither needs a chain, a network beyond localhost, or a funded key.


## The CLI

Same client, one command per action, no script needed:

```bash
python3 sdk/tab402_cli.py lab                      # ask the live contract what it would refuse
python3 sdk/tab402_cli.py state                    # balances, fee split, sessions, receipts
python3 sdk/tab402_cli.py tree --tab 0x64b6…E4AD  # the delegation tree
python3 sdk/tab402_cli.py preview --session 11 --amount 0.3
python3 sdk/tab402_cli.py pay --key $SESSION_KEY --tab $TAB --resource /api/v1/sentiment
```

Read-only commands need no key and no gas. Note for script authors: the deployment sits behind
Cloudflare, which refuses the stock `Python-urllib/3.x` user agent (error 1010) - send a real client
name, as the SDK and the CLI do.
