"""Tab402 merchant SDK — turn any HTTP route into a paid resource, in ten lines.

A buyer already has a three-line client (`Tab402Client`). A seller had nothing: becoming a
"Tab402 resource" meant copying the reference merchant. This is the merchant half, packaged as
one WSGI middleware that works with Flask, Django, Bottle, or plain `wsgiref`.

```python
from flask import Flask, jsonify
from sdk.tab402_merchant import Tab402Merchant, Tab402Middleware

app = Flask(__name__)
tab = Tab402Merchant(tab=TAB, payee_key=os.environ["MERCHANT_KEY"], rpc_url=RPC)

@app.get("/quote")
def quote():
    return jsonify(pair="TUSD8/USDT", price="1.0000")

tab.price("/quote", "0.001")                          # this route now costs 0.001 tUSD8
app.wsgi_app = Tab402Middleware(app.wsgi_app, tab)    # ← the whole merchant side
```

What the two lines buy:

| step | who does it | what happens |
|---|---|---|
| 1 | middleware | a request without payment gets `402` + `X-PAYMENT-REQUIRED` (price, tab, payee, order id, deadline, memo, EIP-712 template) |
| 2 | buyer's client | signs the EIP-712 `Charge` with its **session key** — no money, no gas on that side |
| 3 | middleware | checks the terms are its own, recovers the session key (EOA or ERC-1271), and asks the contract's `previewCharge` **before** anything moves |
| 4 | middleware | relays `charge()` and pays the gas; the tab pays the merchant and the facilitator in the same transaction |
| 5 | middleware | calls your handler, returns the body with `X-PAYMENT-RESPONSE` (tx hash, split, order id) |
| 6 | middleware | keeps the paid body for one `X-PAYMENT-REFETCH` re-download by the same session key, so a lost response is never a second payment |

The merchant never trusts the client with money rules: the amount is the server's catalogue price,
the order id must be one this merchant issued for this resource, and the per-charge / window /
lifetime / ancestor-cascade checks are the **contract's** (`previewCharge`). This module only
carries the answer.

Honest limits, stated here rather than discovered in production:

* the quote store and the paid-body cache are **in-process**. One process is fine; behind several
  workers, pass `store=` a shared implementation (`QuoteStore` is the interface).
* the middleware buffers the paid response (default 1 MiB) so it can attach the receipt and keep a
  re-downloadable copy. A streaming resource needs the core API (`gate()` + `grant.remember()`)
  rather than the middleware.
* a settled charge whose handler then fails answers `200` with the receipt and `dataUnavailable`,
  the same contract the buyer's SDK already understands (`DeliveryIncomplete` → `recover()`).

Read-only, no key: `Tab402Merchant.quote(path, session_id)` shows what the contract would say.
"""

from __future__ import annotations

import base64
import json
import secrets
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Mapping

from eth_account import Account
from eth_account.messages import encode_typed_data

from lib import tab402

DEFAULT_TTL = 240          # a quote is good for four minutes
MIN_DEADLINE = 15          # refuse a charge whose deadline is already this close
MAX_DEADLINE = 600         # …and one more than ten minutes out
REFETCH_TTL = 300          # a re-download proof must be fresh
MAX_PAYMENT_HEADER = 8192
NETWORK = "qday-aevum-44005"
# `preview` answers a code; a merchant's log should read like the chain, so name the error too
ERROR_NAME = {
    1: "SessionInactive", 2: "SessionExpired", 3: "PayeeNotAllowed", 4: "PerChargeCapExceeded",
    5: "WindowCapExceeded", 6: "TotalCapExceeded", 7: "DepthExceeded", 8: "ZeroAddress",
    9: "ZeroAmount", 10: "InsufficientBalance", 11: "PayeeNotRegistered", 12: "UnknownSession",
}


class Refused(Exception):
    """The merchant will not settle this request; `reason` is what the buyer sees."""

    def __init__(self, reason: str, detail: str = "", status: int = 402):
        super().__init__(reason)
        self.reason = reason
        self.detail = detail
        self.status = status


def _now() -> int:
    return int(time.time())


def _parse_amount(value: Any) -> int:
    """'0.002' → 2000 base units (tUSD8 has 6 decimals); an int is taken as base units."""
    if isinstance(value, int):
        return value
    return tab402.parse(str(value))


def _kei(path: str) -> bytes:
    return tab402.resource_memo(path)


def typed_digest(data: dict) -> bytes:
    """The 32-byte EIP-712 digest a wallet signs, from a `full_message` typed-data dict.

    `SignableMessage.body` is *not* that digest: it is the encoded body, and eth_account signs
    `keccak(0x19 ‖ version ‖ header ‖ body)`. ERC-1271 wallets are asked about the digest, so a
    contract session key would reject every `Refetch` proof if this module passed `.body`.
    """
    from eth_utils import keccak

    message = encode_typed_data(full_message=data)
    return keccak(b"\x19" + message.version + (message.header or b"") + message.body)


# ---------------------------------------------------------------------------
# quote store
# ---------------------------------------------------------------------------
@dataclass
class Entry:
    resource: str
    price: int
    expires_at: int
    claimed: bool = False
    settled: dict | None = None      # the receipt
    body: dict | None = None         # the paid answer, kept for a re-download
    session_id: int | None = None


class QuoteStore:
    """Order ids this merchant issued, and the paid bodies it may re-serve.

    The contract refuses to settle one order id twice, but it does not know which *resource* the
    order was quoted for. Binding the id to its resource here is what stops one payment being
    redeemed for a second endpoint, and what lets a retry after a lost response get its body back.

    In-process by default; subclass (or pass an object with the same methods) for Redis, a database,
    or a multi-worker deployment.
    """

    def __init__(self) -> None:
        self._entries: dict[str, Entry] = {}
        self._lock = threading.Lock()

    def issue(self, resource: str, price: int, ttl: int = DEFAULT_TTL) -> str:
        order = "0x" + secrets.token_bytes(32).hex()
        with self._lock:
            self._prune()
            self._entries[order] = Entry(resource=resource, price=price, expires_at=_now() + ttl)
        return order

    def _prune(self) -> None:
        """Forget old quotes — never one that is mid-settlement: its `remember` is still coming."""
        now = _now()
        for key in [k for k, e in self._entries.items()
                    if e.expires_at + 3600 < now and not e.settled and not e.claimed]:
            self._entries.pop(key, None)

    def get(self, order: str) -> Entry | None:
        with self._lock:
            return self._entries.get(order.lower())

    def check(self, order: str, resource: str, price: int) -> tuple[bool, str]:
        with self._lock:
            e = self._entries.get(order.lower())
            if e is None:
                return False, "order id was not issued by this merchant"
            if e.resource != resource:
                return False, "this order id was quoted for another resource"
            if e.price != price:
                return False, "this order id was quoted at another price"
            if e.settled is not None:
                return False, "order id already settled"
            if e.expires_at < _now():
                return False, "quote expired"
            return True, ""

    def claim(self, order: str, resource: str, price: int, session_id: int | None) -> tuple[bool, str]:
        """Reserve the order for one payment. Atomic: two concurrent retries, one winner."""
        with self._lock:
            e = self._entries.get(order.lower())
            if e is None:
                return False, "order id was not issued by this merchant"
            if e.resource != resource or e.price != price:
                return False, "this order id was quoted for another resource"
            if e.settled is not None:
                return False, "order id already settled"
            if e.claimed:
                return False, "order id is already being settled"
            if e.expires_at < _now():
                return False, "quote expired"
            e.claimed = True
            if session_id is not None:
                e.session_id = int(session_id)
            return True, ""

    def release(self, order: str) -> None:
        """Undo a claim when settlement failed for a reason that is not the buyer's fault."""
        with self._lock:
            e = self._entries.get(order.lower())
            if e is not None and e.settled is None:
                e.claimed = False
                e.session_id = None

    def remember(self, order: str, receipt: dict, body: dict | None, session_id: int,
                 resource: str = "", price: int = 0) -> None:
        """Record a settlement (and its body, when there is one) for a later re-download."""
        with self._lock:
            e = self._entries.get(order.lower())
            if e is None:
                e = self._entries[order.lower()] = Entry(
                    resource=resource, price=price, expires_at=_now() + 86400)
            elif resource and e.resource and e.resource != resource:
                return  # an order is bound to one resource; never widen it
            e.settled = receipt
            if body is not None:
                e.body = body
            e.session_id = int(session_id)

    def recall(self, order: str, resource: str) -> Entry | None:
        with self._lock:
            e = self._entries.get(order.lower())
            if e is None or e.settled is None or e.body is None:
                return None
            if e.resource and e.resource != resource:
                return None
            return e


# ---------------------------------------------------------------------------
# chain adapters
# ---------------------------------------------------------------------------
class Chain:
    """What a merchant needs from the chain — five reads and one write.

    Kept as a tiny interface so the middleware can be tested with no chain at all, and so a
    merchant on another EVM can plug its own node in.
    """

    chain_id: int = 0

    def payee(self) -> str: ...                              # noqa: D401
    def session_key(self, session_id: int) -> str: ...       # noqa: D401
    def preview(self, session_id: int, payee: str, amount: int) -> tuple[int, int]: ...
    def order_used(self, session_id: int, order_id: bytes) -> bool: ...
    def receipt_for(self, session_id: int, order_id: bytes) -> dict | None: ...
    def charge_memo(self, session_id: int, order_id: bytes, settled_at: int = 0) -> str | None:
        """The memo of this order's `Charged` event, when the adapter can read logs.

        Optional on purpose: an adapter that cannot answer it still works, but a re-download whose
        store entry is gone then has no on-chain proof of which resource was bought, so it is
        refused instead of guessed from the amount.
        """
        return None
    def fee_bps(self) -> int: ...
    def settle(self, session_id: int, payee: str, amount: int, order_id: bytes, deadline: int,
               memo: bytes, signature: str) -> dict: ...
    def contract_signature_ok(self, session_id: int, payee: str, amount: int, order_id: bytes,
                              deadline: int, memo: bytes, wallet: str, signature: str) -> bool: ...
    def contract_digest_ok(self, wallet: str, digest: bytes, signature: str) -> bool: ...


class LiveChain(Chain):
    """The real one: web3 against the tab, the merchant key relays and pays gas."""

    def __init__(self, tab: str, payee_key: str, rpc_url: str | None = None):
        from web3 import Web3  # local import: tests of the middleware need no node

        self._w3 = tab402.connect(rpc_url)
        self._tab_address = Web3.to_checksum_address(tab)
        self._tab = self._w3.eth.contract(address=self._tab_address, abi=tab402.artifact("SpendTab").abi)
        self._account = Account.from_key(payee_key)
        self._fee: tuple[float, int] = (0.0, 0)
        self._block_stamps: dict[int, int] = {}
        self._memo_cache: dict[tuple[int, bytes], tuple[float, str | None]] = {}
        self._lock = threading.Lock()

    @property
    def chain_id(self) -> int:  # type: ignore[override]
        return int(self._w3.eth.chain_id)

    def payee(self) -> str:
        return self._account.address

    def session_key(self, session_id: int) -> str:
        return tab402.session(self._tab, int(session_id))["key"]

    def preview(self, session_id: int, payee: str, amount: int, resource: str | bytes | None = None) -> tuple[int, int]:
        """The contract's verdict on this exact charge, including the price the tab publishes.

        `resource` is the path (or its 32-byte key): with the price list enforced the tab will not
        settle an amount it cannot match to a published resource, so the merchant must ask with the
        resource it is selling, not with the amount alone.
        """
        if resource is None:
            return tab402.preview(self._tab, int(session_id), payee, int(amount))
        q = tab402.quote(self._tab, int(session_id), payee, int(amount), resource)
        return int(q["code"]), int(q["failing"])

    def published_price(self, resource: str | bytes) -> dict:
        """What the tab says this payee charges for one resource (v3)."""
        return tab402.price_of(self._tab, self._account.address, resource)

    def menu(self, resources: list[str]) -> dict:
        """The payee's own menu as the contract holds it, plus whether the tab enforces it."""
        entries = {r: {**tab402.price_of(self._tab, self._account.address, r), "resource": r} for r in resources}
        enforced = bool(self._tab.functions.priceListEnforced().call())
        return {"payee": self._account.address, "enforced": enforced, "entries": entries}

    def publish(self, prices: dict[str, int], *, gas: int = 200_000) -> list[dict]:
        """Publish (or reprice) this merchant's menu on chain. One transaction per changed resource.

        A merchant that prices routes in code should publish the same numbers here: with the tab's
        price list enforced, the contract settles only at the published price, so a stale menu means
        every payment for that route is refused (fail closed, never overcharged).
        """
        out = []
        for path, price in prices.items():
            current = self.published_price(path)
            if current["active"] and current["amount"] == int(price):
                out.append({"resource": path, "price": int(price), "tx": None, "unchanged": True})
                continue
            tx = tab402.send(
                self._w3, self._account,
                self._tab.functions.setPrice(self._account.address, tab402.resource_memo(path), int(price), True),
                gas=gas,
            )
            h = tx["transactionHash"].to_0x_hex() if hasattr(tx["transactionHash"], "to_0x_hex") else str(tx["transactionHash"])
            out.append({"resource": path, "price": int(price), "tx": h, "block": int(tx["blockNumber"])})
        return out

    def order_used(self, session_id: int, order_id: bytes) -> bool:
        return bool(self._tab.functions.orderUsed(int(session_id), order_id).call())

    def receipt_for(self, session_id: int, order_id: bytes) -> dict | None:
        """The chain's own record of a settlement, or None when the order never settled.

        This is how a merchant that lost its cache (a restart, a failed handler) knows it was paid:
        `receiptOf` is the authority, and it names the payee, the signer and the amount. It does not
        name the resource, so the memo of the `Charged` event is read alongside it — that memo is
        `keccak256(path)`, signed by the session key, which is what binds one payment to one URL.
        """
        try:
            r = self._tab.functions.receiptOf(int(session_id), order_id).call()
        except Exception:
            return None
        amount = int(r[2])
        if amount <= 0:
            return None
        return {"payee": r[0], "signer": r[1], "amount": amount, "fee": int(r[3]),
                "settledAt": int(r[4]),
                "memo": self.charge_memo(session_id, order_id, int(r[4]))}

    def charge_memo(self, session_id: int, order_id: bytes, settled_at: int = 0) -> str | None:
        """The memo the tab emitted for this order in its `Charged` event (`0x…`), or None.

        A merchant compares it with `keccak256(path)` before answering a re-download, so a payment
        for one resource cannot unlock a second one even when the order was never cached.

        The event is located through the settlement timestamp: public RPCs cap `eth_getLogs` at a
        few thousand blocks, so the query is a narrow window around the block that timestamp names.
        """
        start = int(getattr(self, "deploy_block", 0) or 0)
        cache_key = (int(session_id), bytes(order_id))
        cached = self._memo_cache.get(cache_key)
        if cached is not None and time.time() - cached[0] < 3600:
            return cached[1]
        try:
            latest = int(self._w3.eth.block_number)
            anchor = (tab402.block_at_timestamp(self._w3, int(settled_at), start, latest,
                                                self._block_stamps)
                      if settled_at else latest)
        except Exception:
            return None
        span = 24
        for _attempt in range(4):  # halve the window if the node still refuses the range
            try:
                logs = self._tab.events.Charged().get_logs(
                    from_block=max(start, anchor - span), to_block=min(latest, anchor + span),
                    argument_filters={"sessionId": int(session_id), "orderId": order_id},
                )
                break
            except Exception:
                span = max(1, span // 4)
        else:
            return None
        for log in logs or []:
            args = log.get("args") or {}
            try:
                if int(args["sessionId"]) != int(session_id):
                    continue
                if bytes(args["orderId"]) != bytes(order_id):
                    continue
                memo = "0x" + bytes(args["memo"]).hex()
                self._memo_cache[cache_key] = (time.time(), memo)
                return memo
            except Exception:
                continue
        return None

    def fee_bps(self) -> int:
        stamp, value = self._fee
        if time.time() - stamp < 60:
            return value
        value = int(self._tab.functions.feeBps().call())
        self._fee = (time.time(), value)
        return value

    def settle(self, session_id: int, payee: str, amount: int, order_id: bytes, deadline: int,
               memo: bytes, signature: str) -> dict:
        """Dry-run, relay, and turn the receipt into the numbers a buyer can check."""
        fn = self._tab.functions.charge(
            int(session_id), tab402.Web3.to_checksum_address(payee), int(amount),
            order_id, int(deadline), memo, signature,
        )
        try:
            fn.call({"from": self._account.address})  # a revert here costs no gas
        except Exception as exc:
            raise Refused("settlement would revert", str(exc)[:200]) from exc
        fee = self._fee_for(int(amount))  # read before the send: nothing after it may fail
        with self._lock:
            rc = tab402.charge(
                self._w3, self._account, self._tab, int(session_id),
                tab402.Web3.to_checksum_address(payee), int(amount), order_id, int(deadline),
                memo, signature,
            )
        if int(rc["status"]) != 1:
            fee = 0
        return {
            "success": int(rc["status"]) == 1,
            "network": NETWORK,
            "txHash": rc["transactionHash"].to_0x_hex(),
            "blockNumber": int(rc["blockNumber"]),
            "amount": str(int(amount)),
            "asset": "tUSD8",
            "payTo": payee,
            "fee": str(fee),
            "merchantNet": str(int(amount) - fee),
            "orderId": "0x" + bytes(order_id).hex(),
            "sessionId": int(session_id),
            "settledAt": _now(),
            "explorer": tab402.explorer_tx(rc["transactionHash"].to_0x_hex()),
            "_status": int(rc["status"]),
        }

    def _fee_for(self, amount: int) -> int:
        return amount * self.fee_bps() // 10_000

    def contract_signature_ok(self, session_id: int, payee: str, amount: int, order_id: bytes,
                              deadline: int, memo: bytes, wallet: str, signature: str) -> bool:
        try:
            digest = self._tab.functions.chargeDigest(
                int(session_id), tab402.Web3.to_checksum_address(payee), int(amount),
                order_id, int(deadline), memo,
            ).call()
        except Exception:
            return False
        return self.contract_digest_ok(wallet, digest, signature)

    def contract_digest_ok(self, wallet: str, digest: bytes, signature: str) -> bool:
        """ERC-1271: the same check `SpendTab.charge` makes through OpenZeppelin SignatureChecker."""
        from eth_abi import encode as abi_encode

        try:
            raw = bytes.fromhex(signature.removeprefix("0x"))
            selector = self._w3.keccak(text="isValidSignature(bytes32,bytes)")[:4]
            data = selector + abi_encode(["bytes32", "bytes"], [digest, raw])
            out = self._w3.eth.call({"to": tab402.Web3.to_checksum_address(wallet),
                                     "data": data, "gas": 200_000})
        except Exception:
            return False
        return len(out) >= 32 and bytes(out[:32]) == b"\x16\x26\xba\x7e" + b"\x00" * 28


# ---------------------------------------------------------------------------
# the merchant
# ---------------------------------------------------------------------------
@dataclass
class Grant:
    """A settlement that has happened: the handler may now run, and its body is kept."""
    order: str
    receipt: dict
    session_id: int
    merchant: "Tab402Merchant" = field(repr=False)
    path: str = ""

    def remember(self, body: dict | None) -> None:
        price = self.merchant._prices.get(self.path, 0)
        self.merchant.store.remember(self.order, self.receipt, body, self.session_id,
                                     resource=self.path, price=price)

    def headers(self) -> dict:
        return {"X-PAYMENT-RESPONSE": base64.b64encode(json.dumps(self.receipt).encode()).decode()}


@dataclass
class Answer:
    """What `Tab402Merchant.gate()` decides: deliver this, or run the handler for `grant`."""
    status: int
    body: dict
    headers: dict = field(default_factory=dict)
    grant: Grant | None = None


class Tab402Merchant:
    """The merchant side of the protocol: price a route, verify a charge, settle it on chain.

    ```python
    tab = Tab402Merchant(tab=TAB, payee_key=MERCHANT_KEY, rpc_url=RPC)
    tab.price("/quote", "0.001")
    app.wsgi_app = Tab402Middleware(app.wsgi_app, tab)
    ```
    """

    def __init__(self, tab: str, payee_key: str | None = None, *, rpc_url: str | None = None,
                 chain: Chain | None = None, store: QuoteStore | None = None,
                 network: str = NETWORK, ttl: int = DEFAULT_TTL):
        self.tab = tab if tab.startswith("0x") else "0x" + tab
        if chain is None and not payee_key:
            raise ValueError("pass payee_key (the merchant's key) or an explicit chain adapter")
        self.chain = chain if chain is not None else LiveChain(tab=self.tab, payee_key=payee_key or "", rpc_url=rpc_url)
        self.store = store or QuoteStore()
        self.network = network
        self.ttl = ttl
        self._prices: dict[str, int] = {}

    # -- catalogue --------------------------------------------------------
    def price(self, path: str, amount: str | int) -> "Tab402Merchant":
        """Price one route. Chainable: `tab.price("/a", "0.001").price("/b", "0.01")`."""
        self._prices[path] = _parse_amount(amount)
        return self

    def remove(self, path: str) -> None:
        self._prices.pop(path, None)

    def prices(self) -> dict[str, str]:
        return {p: tab402.fmt(v) for p, v in self._prices.items()}

    def handles(self, path: str) -> bool:
        return path in self._prices

    @property
    def payee(self) -> str:
        return self.chain.payee()

    # -- the one entry point ---------------------------------------------
    def gate(self, path: str, headers: Mapping[str, str]) -> Answer:
        """Decide one request. 200 → run the handler (when `grant` is set) or serve `body`.

        `headers` is case-insensitive-ish: `x-payment`, `X-PAYMENT` and the WSGI `HTTP_X_PAYMENT`
        spelling all work, so the same call serves the middleware and a hand-rolled server.
        """
        price = self._prices.get(path)
        if price is None:
            raise KeyError(f"{path} is not a priced resource")
        payment = _header(headers, "X-PAYMENT")
        refetch = _header(headers, "X-PAYMENT-REFETCH")
        try:
            if not payment:
                # Fail closed on a menu the merchant has not published: with the tab's price list
                # enforced, a 402 at an unpublished price would be refunded by the contract, so the
                # merchant refuses to take the order instead of taking money it cannot keep.
                if self._menu_enforced():
                    published = self.chain.published_price(path)
                    if not published["active"] or int(published["amount"]) != int(self._prices[path]):
                        return Answer(status=503, body={
                            "error": "this route's price is not the one published on chain; nothing was charged",
                            "resource": path,
                            "merchantPrice": tab402.fmt(int(self._prices[path])),
                            "chainPrice": tab402.fmt(int(published["amount"])) if published["active"] else "not published",
                            "fix": "publish the menu first: tab.publish({...})",
                        })
                if refetch:
                    return self._redownload(path, refetch)
                return self._challenge(path, "payment required")
            return self._settle(path, price, payment, refetch)
        except Refused as exc:
            try:
                return self._challenge(path, exc.reason, exc.detail, status=exc.status)
            except Exception as inner:  # even the challenge could not be built
                return Answer(status=503, body={"error": "the merchant could not answer",
                                                "detail": str(inner)[:200], "charged": False})
        except Exception as exc:  # an internal failure is never a free resource
            return Answer(status=503, body={
                "error": "the merchant could not check this payment; nothing was charged",
                "detail": str(exc)[:200], "charged": False})

    # -- 402 --------------------------------------------------------------
    def _challenge(self, path: str, reason: str, detail: str = "", *, order_id: str | None = None,
                   status: int = 402) -> Answer:
        price = self._prices[path]
        if order_id is None:
            order_id = self.store.issue(path, price, ttl=self.ttl)
        deadline = _now() + 300
        bps = self._fee_bps()
        fee = price * bps // 10_000
        terms = {
            "x402Version": 1,
            "error": reason,
            "detail": detail,
            "accepts": [{
                "scheme": "tab402-exact",
                "network": self.network,
                "chainId": self.chain.chain_id,
                "tab": self.tab,
                "asset": tab402.TUSD8,
                "assetSymbol": "tUSD8",
                "payTo": self.payee,
                "maxAmountRequired": str(price),
                "resource": path,
                "description": f"{path} — {tab402.fmt(price)} tUSD8 per call",
                "orderId": order_id,
                "expiresIn": self.ttl,
                "feeBps": bps,
                "merchantReceives": str(price - fee),
                "settlement": "merchant relays an EIP-712 Charge signed by your session key",
                "memo": "0x" + _kei(path).hex(),
                "memoNote": "must equal keccak256(resource path); the signature covers it",
                "deadline": deadline,
                # a v3 tab can hold this route's price itself; a client should check it there
                "priceEnforcedOnChain": self._menu_enforced(),
                "priceSource": "chain:priceOf" if self._menu_enforced() else "merchant",
                "eip712": _eip712_template(self.tab, self.chain.chain_id),
            }],
        }
        header = base64.b64encode(json.dumps(terms).encode()).decode()
        return Answer(status=status, body=terms, headers={"X-PAYMENT-REQUIRED": header})

    def _menu_enforced(self) -> bool:
        """Whether the tab enforces its published menu (a v3 tab does; an older one does not)."""
        try:
            return bool(self.chain._tab.functions.priceListEnforced().call())
        except Exception:
            return False

    def _fee_bps(self) -> int:
        try:
            return int(self.chain.fee_bps())
        except Exception:
            return 0

    # -- payment ----------------------------------------------------------
    def _settle(self, path: str, price: int, header: str, refetch: str | None) -> Answer:
        if len(header) > MAX_PAYMENT_HEADER:
            raise Refused("payment header too large", "", status=413)
        try:
            payload = json.loads(base64.b64decode(header))
        except Exception as exc:
            raise Refused("malformed payment", f"X-PAYMENT must be base64 JSON: {exc}") from exc

        try:
            session_id = int(payload["sessionId"])
            payee = tab402.Web3.to_checksum_address(payload["payTo"])
            amount = int(payload["amount"])
            order_id = bytes.fromhex(str(payload["orderId"]).removeprefix("0x"))
            deadline = int(payload["deadline"])
            signature = str(payload["signature"])
            memo = bytes.fromhex(str(payload.get("memo", "0x")).removeprefix("0x"))
            order = "0x" + order_id.hex()
        except Exception as exc:
            raise Refused("malformed payment", f"missing or invalid field: {exc}") from exc

        # 1. the terms are the server's, not the client's
        if payee != self.payee:
            raise Refused("wrong payee", "pay the payee address from this challenge")
        if amount != price:
            raise Refused("wrong amount", f"this resource costs {tab402.fmt(price)} tUSD8")
        if len(order_id) != 32:
            raise Refused("bad order id", "orderId must be 32 bytes", status=400)
        if memo != _kei(path):
            raise Refused("memo does not match", "sign the charge with memo = keccak256(resource path)")
        ok, why = self.store.check(order, path, price)
        if not ok and why != "order id already settled":
            raise Refused("quote not usable", why)

        # 2. the signature must come from the session key
        if not 1 <= session_id <= 65_535:
            raise Refused("bad session id", "sessionId must fit in uint16", status=400)
        try:
            key = self.chain.session_key(session_id)
        except Exception as exc:
            raise Refused("cannot read the session", str(exc)[:160], status=503) from exc
        if not self._signature_ok(session_id, payee, amount, order_id, deadline, memo, key, signature):
            raise Refused("bad signature", "signature is not from the session key")

        # 3. a settled order: same body, but only for a caller that still holds the key
        entry = self.store.recall(order, path)
        if entry is not None:
            if entry.session_id is not None and int(entry.session_id) != session_id:
                # the order id is public (it is an indexed topic in `Charged`); the body is not
                raise Refused("this order was settled by another session",
                              "recover with the session that paid for it", status=403)
            if not self._refetch_ok(refetch, session_id, order_id, key):
                raise Refused("payment already settled — re-download needs a fresh signature",
                              "add X-PAYMENT-REFETCH: base64({issuedAt, signature}) signed by the "
                              "session key over Refetch(sessionId, orderId, issuedAt)",)
            return Answer(status=200, body=entry.body or {}, headers={
                "X-PAYMENT-RESPONSE": base64.b64encode(json.dumps(entry.settled).encode()).decode()})

        # 4. one payment per order id — the contract has the final word
        if deadline <= _now() + MIN_DEADLINE:
            raise Refused("expired quote", "sign a fresh Charge with a later deadline")
        if deadline > _now() + MAX_DEADLINE:
            raise Refused("deadline too far", "deadline must be within 10 minutes")
        try:
            if self.chain.order_used(session_id, order_id):
                raise Refused("order already settled", "each orderId can be paid once")
        except Refused:
            raise
        except Exception as exc:
            raise Refused("cannot read order state", str(exc)[:160], status=503) from exc

        # 5. the contract's policy, not ours
        code, failing = self.chain.preview(session_id, payee, amount, path)
        if code != 0:
            raise Refused("policy refused the charge",
                          f"session {failing}: {ERROR_NAME.get(code, 'Refused')} — "
                          f"{tab402.REASON.get(code, 'refused')}")

        # 6. reserve, then settle. The contract repeats every check inside the transaction.
        claimed, why = self.store.claim(order, path, price, session_id)
        if not claimed:
            raise Refused("quote not usable", why)
        try:
            receipt = self.chain.settle(session_id, payee, amount, order_id, deadline, memo, signature)
        except Exception as exc:
            # The broadcast may have landed even though this call failed (a timeout, an RPC error
            # after the send). The claim stays, so a retry cannot settle the same order twice; the
            # buyer recovers by order id, and a fresh quote is one request away.
            raise Refused(
                "settlement state unknown",
                f"the charge may have landed; do not retry this order id, recover it instead "
                f"({str(exc)[:140]})", status=502) from exc
        if not receipt.get("success", receipt.get("_status", 0) == 1):
            self.store.release(order)  # mined and reverted: nothing moved, the quote is free again
            raise Refused("settlement reverted on chain", receipt.get("txHash", ""))
        receipt.pop("_status", None)
        return Answer(status=200, body={}, headers={"X-PAYMENT-RESPONSE": base64.b64encode(
            json.dumps(receipt).encode()).decode()},
            grant=Grant(order, receipt, session_id, self, path=path))

    def _signature_ok(self, session_id: int, payee: str, amount: int, order_id: bytes, deadline: int,
                      memo: bytes, key: str, signature: str) -> bool:
        data = tab402.typed_data(self.tab, self.chain.chain_id, session_id, payee, amount,
                                 order_id, deadline, memo)
        try:
            signer = Account.recover_message(encode_typed_data(full_message=data), signature=signature)
            if signer and signer.lower() == key.lower():
                return True
        except Exception:
            pass
        # a contract session key (Safe, ERC-4337, PQ wallet) has no EOA to recover
        return self.chain.contract_signature_ok(session_id, payee, amount, order_id, deadline,
                                                memo, key, signature)

    def _refetch_ok(self, header: str | None, session_id: int, order_id: bytes, key: str) -> bool:
        if not header:
            return False
        try:
            payload = json.loads(base64.b64decode(header))
            issued_at = int(payload["issuedAt"])
            signature = str(payload["signature"])
            if payload.get("orderId") and str(payload["orderId"]).lower() != "0x" + order_id.hex():
                return False
            if payload.get("sessionId") is not None and int(payload["sessionId"]) != session_id:
                return False
        except Exception:
            return False
        if abs(_now() - issued_at) > REFETCH_TTL:
            return False
        data = tab402.refetch_typed_data(self.tab, self.chain.chain_id, session_id, order_id, issued_at)
        try:
            signer = Account.recover_message(encode_typed_data(full_message=data), signature=signature)
            if signer and signer.lower() == key.lower():
                return True
        except Exception:
            pass
        return self.chain.contract_digest_ok(key, typed_digest(data), signature)

    def _redownload(self, path: str, header: str) -> Answer:
        """The 'my response was lost' path: same body, no second payment."""
        try:
            payload = json.loads(base64.b64decode(header))
            order = str(payload["orderId"]).lower()
            session_id = int(payload["sessionId"])
            order_id = bytes.fromhex(order.removeprefix("0x"))
        except Exception as exc:
            raise Refused("malformed re-download proof",
                          "X-PAYMENT-REFETCH must be base64 JSON with sessionId, orderId, issuedAt, "
                          "signature", status=400) from exc
        if len(order_id) != 32:
            raise Refused("bad order id", "orderId must be 32 bytes", status=400)
        try:
            key = self.chain.session_key(session_id)
        except Exception as exc:
            raise Refused("cannot read the session", str(exc)[:160], status=503) from exc
        if not self._refetch_ok(header, session_id, order_id, key):
            raise Refused("that proof does not convince the merchant you hold the session key",
                          "sign Refetch(sessionId, orderId, issuedAt) with the session key, within "
                          "5 minutes", status=403)
        entry = self.store.recall(order, path)
        if entry is not None:
            if entry.session_id is not None and int(entry.session_id) != session_id:
                raise Refused("this order was settled by another session",
                              "recover with the session that paid for it", status=403)
            return Answer(status=200, body=entry.body or {}, headers={
                "X-PAYMENT-RESPONSE": base64.b64encode(json.dumps(entry.settled).encode()).decode()})

        # no body in memory: the answer may have been lost after the charge landed (a restart, or a
        # handler that raised). The order record, when it survived, is already the resource binding.
        known = self.store.get(order)
        if known is not None and known.resource and known.resource != path:
            raise Refused("that order was paid for another resource",
                          f"order {order[:12]}… bought {known.resource}; a re-download reads only "
                          f"what was paid for", status=403)
        if known is not None and known.session_id is not None and int(known.session_id) != session_id:
            raise Refused("this order was settled by another session",
                          "recover with the session that paid for it", status=403)

        # The chain knows the payee, the amount — and, in the `Charged` memo, the resource.
        try:
            receipt = self.chain.receipt_for(session_id, order_id)
        except Exception:
            receipt = None
        if receipt is None:
            raise Refused("no settled payment for that order id",
                          "the order must have been settled under this resource")
        if str(receipt.get("payee", "")).lower() != self.payee.lower():
            raise Refused("that order was paid to another merchant", "", status=403)
        # 1. the memo the session key signed and the contract emitted is the real binding: it is
        #    `keccak256(path)`, so a payment for A can never be redeemed for B, whatever B costs.
        memo = receipt.get("memo")
        if memo:
            try:
                paid_memo = bytes.fromhex(str(memo).removeprefix("0x"))
            except ValueError:
                paid_memo = b""
            if paid_memo != _kei(path):
                raise Refused("that order was paid for another resource",
                              "the payment is bound to a different memo, so it bought a different "
                              "path; ask for a fresh 402 for this one", status=403)
        elif known is None or not known.resource:
            # no memo and no order record: nothing proves which resource was bought, and the amount
            # alone is not a proof — two routes can cost the same. Refuse rather than guess.
            raise Refused("this merchant cannot prove which resource that order paid for",
                          "recover needs the order's resource binding; ask for a fresh 402 to pay",
                          status=403)
        # 2. the amount must still cover this route (a receipt cannot be cheaper than the price)
        if int(receipt.get("amount") or 0) < int(self._prices[path]):
            raise Refused("that order was not paid for this resource",
                          f"the receipt shows {tab402.fmt(int(receipt.get('amount') or 0))} tUSD8, "
                          f"this resource costs {tab402.fmt(int(self._prices[path]))}", status=403)
        settled = {"success": True, "network": self.network,
                   "txHash": "", "amount": str(receipt["amount"]), "asset": "tUSD8",
                   "payTo": receipt["payee"], "fee": str(receipt.get("fee", 0)),
                   "merchantNet": str(int(receipt["amount"]) - int(receipt.get("fee", 0))),
                   "orderId": order, "sessionId": session_id,
                   "settledAt": int(receipt.get("settledAt") or 0),
                   "rebuiltFromChain": True}
        return Answer(status=200, body={}, headers={},
                      grant=Grant(order, settled, session_id, self, path=path))

    # -- read-only helpers -------------------------------------------------
    def quote(self, path: str, session_id: int) -> dict:
        """Ask the contract what it would do, without a payment. Handy in a handler's `GET /price`."""
        code, failing = self.chain.preview(session_id, self.payee, self._prices[path], path)
        return {"allowed": code == 0, "code": code, "reason": tab402.REASON.get(code, ""),
                "failingSession": failing, "amount": self._prices[path],
                "publishedOnChain": self.chain.published_price(path)}


# ---------------------------------------------------------------------------
# WSGI middleware
# ---------------------------------------------------------------------------
class Tab402Middleware:
    """WSGI middleware: priced paths are paid for, everything else passes straight through.

    ```python
    app.wsgi_app = Tab402Middleware(app.wsgi_app, tab)
    app.wsgi_app = Tab402Middleware(app.wsgi_app, tab, max_body=4 << 20)  # 4 MiB responses
    ```
    """

    def __init__(self, app: Callable, merchant: Tab402Merchant, *, max_body: int = 1 << 20):
        self.app = app
        self.merchant = merchant
        self.max_body = max_body

    def __call__(self, environ: dict, start_response: Callable) -> Iterable[bytes]:
        path = environ.get("PATH_INFO") or "/"
        if not self.merchant.handles(path):
            return self.app(environ, start_response)

        headers = _wsgi_headers(environ)
        answer = self.merchant.gate(path, headers)

        if answer.grant is not None:
            # the money has moved: the handler runs now, and its body is what was paid for
            try:
                status, inner_headers, body = self._call_app(environ)
                if status >= 400:  # an error page is not the thing that was paid for
                    raise RuntimeError(f"the handler answered {status}")
            except Exception as exc:  # never lose a settled sale to a handler bug
                payload = {"resource": path, "data": None,
                           "dataUnavailable": f"handler failed: {exc}",
                           "receipt": answer.grant.receipt,
                           "retry": "the charge is settled and will not be taken again: GET this "
                                    "resource with X-PAYMENT-REFETCH for the same orderId"}
                return _send(start_response, 200, payload, answer.grant.headers())
            parsed = _as_json(body)
            try:
                if parsed is not None:
                    answer.grant.remember(parsed)
                    payload = parsed
                    if "receipt" not in parsed:
                        payload = {**parsed, "receipt": answer.grant.receipt}
                else:
                    # a non-JSON body is still paid for: record the receipt, keep no body, and let
                    # a re-download re-run the handler (the chain says the order was paid)
                    answer.grant.remember(None)
                    payload = body
            except Exception as exc:  # a store failure must not cost the buyer the answer
                sys.stderr.write(f"[tab402] warn: could not record order {answer.grant.order}: {exc}\n")
                payload = parsed if parsed is not None else body
            keep = [(k, v) for k, v in inner_headers
                    if k.lower() not in ("content-length", "content-type")]
            if parsed is None:  # a non-JSON body keeps the handler's own type
                keep += [(k, v) for k, v in inner_headers if k.lower() == "content-type"]
            keep += list(answer.grant.headers().items())
            return _send(start_response, status, payload, keep)

        return _send(start_response, answer.status, answer.body, answer.headers)

    def _call_app(self, environ: dict) -> tuple[int, list[tuple[str, str]], bytes]:
        """Run the handler and buffer its body, honouring the parts of PEP 3333 that matter here:
        `write()`, duplicate headers, `close()`, and an app that never called `start_response`.

        `write()` and the yielded chunks share one ordered list: the spec says data written through
        `write()` goes out at the moment it is written, before anything yielded after it. Buffering
        them in two lists and concatenating the write list first (the earlier shape of this method)
        silently reordered a streamed body.
        """
        captured: dict = {"pieces": [], "size": 0}

        def collect(status: str, headers: list, exc_info=None) -> Callable:
            if exc_info is not None and captured.get("started") and captured["size"]:
                # the headers are already part of the paid answer: re-raise as PEP 3333 requires
                raise exc_info[1].with_traceback(exc_info[2])
            captured["status"] = int(status.split(" ", 1)[0])
            captured["headers"] = [(str(k), str(v)) for k, v in headers]
            captured["started"] = True
            return _sink  # write(): its bytes belong exactly where it was called

        def _sink(data: bytes) -> None:
            raw = bytes(data)
            captured["pieces"].append(raw)
            captured["size"] += len(raw)
            if captured["size"] > self.max_body:
                raise ValueError(
                    f"a paid response over {self.max_body} bytes needs the core API, not the "
                    "buffering middleware (raise max_body)")

        result = self.app(environ, collect)
        try:
            for chunk in result:
                _sink(chunk)
        finally:
            close = getattr(result, "close", None)
            if callable(close):
                close()
        if "status" not in captured:
            raise RuntimeError("the wrapped app returned without calling start_response")
        return captured["status"], captured.get("headers", []), b"".join(captured["pieces"])


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------
def _header(headers: Mapping[str, str], name: str) -> str:
    want = name.lower().replace("-", "_")
    for key, value in headers.items():
        if str(key).lower().replace("-", "_") in (want, "http_" + want):
            return str(value)
    return ""


def _wsgi_headers(environ: dict) -> dict:
    out = {}
    for key, value in environ.items():
        if key.startswith("HTTP_"):
            out[key] = value
    return out


def _as_json(body: bytes | str | dict) -> dict | None:
    if isinstance(body, dict):
        return body
    try:
        parsed = json.loads(body)
    except Exception:
        return None
    return parsed if isinstance(parsed, dict) else None


def _send(start_response: Callable, status: int, body: Any,
          headers: Mapping[str, str] | list[tuple[str, str]]) -> Iterable[bytes]:
    from http import HTTPStatus

    pairs = list(headers.items()) if isinstance(headers, Mapping) else list(headers)
    # One line per header name, except `set-cookie`, which is a list on purpose. The middleware's
    # own three are the authority: a handler that also sets `cache-control` must not leave a
    # duplicate behind, because a duplicated single-valued header is a protocol error to a strict
    # client (and ambiguous to anything that caches).
    single: dict[str, tuple[str, str]] = {}
    cookies: list[tuple[str, str]] = []
    for key, value in pairs:
        lowered = str(key).lower()
        if lowered == "set-cookie":
            cookies.append((str(key), str(value)))
        else:
            single.setdefault(lowered, (str(key), str(value)))
    if isinstance(body, bytes):
        raw = body
        content_type = single.get("content-type", ("content-type", "application/octet-stream"))[1]
    else:
        raw = json.dumps(body, separators=(",", ":")).encode()
        content_type = "application/json; charset=utf-8"
    out = [("content-type", content_type), ("content-length", str(len(raw))),
           ("cache-control", "no-store")]
    out += [(k, v) for name, (k, v) in single.items()
            if name not in ("content-type", "content-length", "cache-control")]
    out += cookies
    try:
        phrase = HTTPStatus(status).phrase
    except ValueError:
        phrase = "Error"
    start_response(f"{status} {phrase}", out)
    return [raw]


def _eip712_template(tab: str, chain_id: int) -> dict:
    """The exact typed data a client signs, pre-filled — a browser wallet needs no hashing code."""
    return {
        "domain": {"name": "Tab402 SpendTab", "version": "1", "chainId": int(chain_id),
                   "verifyingContract": tab},
        "types": {
            "Charge": [
                {"name": "sessionId", "type": "uint256"},
                {"name": "payee", "type": "address"},
                {"name": "amount", "type": "uint256"},
                {"name": "orderId", "type": "bytes32"},
                {"name": "deadline", "type": "uint256"},
                {"name": "memo", "type": "bytes32"},
            ]
        },
        "primaryType": "Charge",
    }


def serve(app: Callable, merchant: Tab402Merchant, host: str = "127.0.0.1", port: int = 8000) -> None:
    """Handy for the example: `serve(wsgi_app, tab, port=8403)` on the stdlib server."""
    from wsgiref.simple_server import make_server

    with make_server(host, port, Tab402Middleware(app, merchant)) as httpd:
        print(f"paid resource on http://{host}:{port} — {merchant.prices()}")
        httpd.serve_forever()
