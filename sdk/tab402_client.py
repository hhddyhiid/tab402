"""Tab402 Python SDK — pay-per-call HTTP for an AI agent in three lines.

The agent holds a *session key*, never money and never gas. This client does the whole x402
handshake for it:

    from sdk.tab402_client import Tab402Client

    client = Tab402Client(private_key, tab_address, session_id=13)
    body = client.fetch("https://tab402.amerb.com/api/v1/market-signal")

What happens under `fetch`:

1. `GET` the resource with no payment → the merchant answers `402 Payment Required` and puts the
   accepted terms (payee, amount, order id, deadline, tab, chain) in `X-PAYMENT-REQUIRED`.
2. The client checks the terms against its own limits — a different tab, chain, payee or a price
   above `max_price` is refused *before* anything is signed.
3. It signs the EIP-712 `Charge` with the session key (`memo = keccak256(resource path)`).
4. It repeats the `GET` with the signature in `X-PAYMENT`; the merchant verifies it, dry-runs the
   tab's policy and relays the settlement, so the agent needs no tQDAY.
5. The paid body comes back with an on-chain receipt in `X-PAYMENT-RESPONSE`.

Nothing here is trusted: the contract enforces the caps, and the client-side checks only exist so
the agent can explain a refusal before spending a signature.

Dependencies are the repository's own three (`web3`, `eth-account`, `eth-abi`), so an agent
framework that already talks to an EVM chain needs nothing new.
"""

from __future__ import annotations

import base64
import json
import os
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from eth_account import Account  # noqa: E402
from eth_account.messages import encode_typed_data  # noqa: E402

from lib import tab402  # noqa: E402

MAX_BODY = 1 << 20  # a paid response larger than 1 MiB is not a body we need
# Sites behind a bot filter (this demo runs through Cloudflare) refuse the bare `Python-urllib`
# signature, and a client should say who it is anyway.
USER_AGENT = "Tab402Client/1.0 (+https://tab402.amerb.com)"


class Tab402Error(Exception):
    """The payment could not be made or the merchant refused it."""


class PaymentRequired(Tab402Error):
    """The merchant asked for terms this client will not sign (price, tab, chain, payee)."""

    def __init__(self, reason: str, terms: dict | None = None):
        super().__init__(reason)
        self.terms = terms or {}


class PriceMismatch(Tab402Error):
    """The merchant asked one price and the tab's published menu says another.

    With the price list enforced the contract would refuse the charge, so the client does not sign
    it. `terms` is the challenge so a caller can show both numbers.
    """

    def __init__(self, reason: str, terms: dict | None = None):
        super().__init__(reason)
        self.terms = terms or {}


class SettlementUnknown(Tab402Error):
    """The request that settles a charge did not come back: the payment may still have landed.

    `order_id` is what you need to find out — call `recover(url, order_id)` before paying again,
    which re-downloads the body if the settlement went through and tells you if it did not.
    """

    def __init__(self, reason: str, order_id: str, resource: str):
        super().__init__(reason)
        self.order_id = order_id
        self.resource = resource


class DeliveryIncomplete(Tab402Error):
    """The charge settled, but the merchant could not attach the paid data to the answer.

    The money is spent and the receipt is in hand, so paying again would buy the same call twice.
    `recover(url, order_id)` re-reads the merchant's data for this order without a second payment;
    the merchant keeps the order settled, so it can be retried as often as the data source is down.
    """

    def __init__(self, reason: str, order_id: str, resource: str, receipt: "Receipt | None" = None):
        super().__init__(
            f"the payment for {order_id} settled but its data did not arrive ({reason}); "
            f"call recover({resource!r}, {order_id!r}) — do not pay again"
        )
        self.order_id = order_id
        self.resource = resource
        self.receipt = receipt


@dataclass
class Receipt:
    """The merchant's `X-PAYMENT-RESPONSE`: what settled, where, and for which order."""

    tx_hash: str = ""
    amount: str = ""
    asset: str = "tUSD8"
    pay_to: str = ""
    order_id: str = ""
    session_id: int = 0
    explorer: str = ""
    fee: str = "0"  # the tab's facilitator fee, taken from `amount` in the same transaction
    merchant_amount: str = ""  # what the payee netted after the fee

    @classmethod
    def from_payload(cls, payload: dict) -> "Receipt":
        return cls(
            tx_hash=str(payload.get("txHash", "")),
            amount=str(payload.get("amount", "")),
            asset=str(payload.get("asset", "tUSD8")),
            pay_to=str(payload.get("payTo", "")),
            order_id=str(payload.get("orderId", "")),
            session_id=int(payload.get("sessionId", 0) or 0),
            explorer=str(payload.get("explorer", "")),
            fee=str(payload.get("fee", "0")),
            # the merchant SDK names the split `merchantNet`; accept either spelling
            merchant_amount=str(payload.get("merchantAmount") or payload.get("merchantNet") or ""),
        )


@dataclass
class Payment:
    """One completed call: the body, its receipt, and the price that was paid."""

    body: dict
    receipt: Receipt | None = None
    amount: int = 0
    resource: str = ""
    steps: list[str] = field(default_factory=list)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A signed payment must never follow a redirect: the header would go to another origin."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401
        return None


class Tab402Client:
    """A spending-tab client for one session key.

    Args:
        private_key: the session key (an EOA key, or a key an ERC-1271 wallet signs with).
        tab_address: the `SpendTab` the session lives in.
        session_id: the session this key controls. Omit it and the client looks it up on chain
            from the key's address (`discover_session`).
        network: optional host that serves the paid resource; `fetch` also takes a full URL.
        max_price: a local ceiling in tUSD8 base units (6 decimals). Defaults to the session's
            own `perChargeCap`, so a hostile merchant cannot quote above the mandate.
        rpc_url / chain_id: only needed for `discover_session`, `remaining` or `max_price`.
    """

    def __init__(
        self,
        private_key: str,
        tab_address: str,
        session_id: int | None = None,
        *,
        network: str | None = None,
        max_price: int | None = None,
        rpc_url: str | None = None,
        chain_id: int | None = None,
        timeout: int = 60,
        preflight: bool = True,
    ) -> None:
        self.account = Account.from_key(private_key)
        self.address: str = self.account.address
        self.tab_address = tab402.Web3.to_checksum_address(tab_address)
        self.session_id = int(session_id) if session_id is not None else None
        self.network = (network or "").rstrip("/")
        self.max_price = max_price
        self.rpc_url = rpc_url or os.environ.get("RPC_URL") or tab402.AEVUM_RPC
        self.chain_id = chain_id
        self.timeout = timeout
        # ask the contract's own `preview()` before signing: a charge the chain would refuse never
        # costs a signature (the merchant and the contract still check it afterwards)
        self.preflight = preflight
        self.steps: list[str] = []
        self._w3 = None
        self._tab = None

    # ---------------------------------------------------------------- chain (lazy)
    @property
    def w3(self):
        if self._w3 is None:
            self._w3 = tab402.connect(self.rpc_url)
        return self._w3

    @property
    def tab(self):
        if self._tab is None:
            self._tab = self.w3.eth.contract(
                address=self.tab_address, abi=tab402.artifact("SpendTab").abi
            )
        return self._tab

    def discover_session(self) -> int:
        """Find the newest *live* session keyed by this client's address (read-only, no gas).

        A key can own several sessions over time (a re-issued one after a revoke), so scanning
        forward would hand back a dead session; this scans newest-first and requires liveness.
        """
        count = int(self.tab.functions.sessionCount().call())
        found = []
        for sid in range(count, 0, -1):
            s = tab402.session(self.tab, sid)
            if str(s["key"]).lower() != self.address.lower():
                continue
            found.append(sid)
            try:
                live = bool(tab402.status(self.tab, sid)["live"])
            except Exception:
                live = False  # cannot prove the chain is live: do not offer the session
            if live:
                self.session_id = sid
                return sid
        if found:
            raise Tab402Error(
                f"session(s) {found} are keyed by {self.address} but none is live "
                "(revoked, expired or its ancestor is inactive)"
            )
        raise Tab402Error(f"no session in {self.tab_address} is keyed by {self.address}")

    def quote(self, payee: str, amount: int, resource: str | None = None) -> dict:
        """What a charge would do right now: refusal code, gross, the tab's fee and the merchant net.

        Read from the contract's `quote`, so an agent can show its user the split before signing
        anything. With the price list enforced, pass the resource path: the contract needs it to
        check the amount against the price the merchant published on chain.
        """
        if self.session_id is None:
            self.discover_session()
        if resource is not None:
            return tab402.quote(self.tab, int(self.session_id or 0), payee, int(amount), resource)
        return tab402.preview_charge(self.tab, int(self.session_id or 0), payee, int(amount))

    def menu(self, payee: str, resources: list[str]) -> dict:
        """The merchant's published prices, read from the tab rather than from the merchant's page.

        `enforced` is the tab's own flag. When it is on, a charge settles only if the resource is on
        this menu and the amount is exactly the published price, which is why `fetch` checks it
        before signing whenever the challenge says the price is enforced on chain.
        """
        payee = tab402.Web3.to_checksum_address(payee)
        entries = {}
        for resource in resources:
            try:
                entries[resource] = {**tab402.price_of(self.tab, payee, resource), "resource": resource}
            except Exception as exc:  # a tab deployed before v3 has no menu at all
                return {"payee": payee, "supported": False, "enforced": False, "entries": {},
                        "error": str(exc)[:160]}
        return {
            "payee": payee,
            "supported": True,
            "enforced": bool(self.tab.functions.priceListEnforced().call()),
            "entries": entries,
        }

    def remaining(self) -> tuple[int, int, int]:
        """(window left, lifetime left, per-charge left) in tUSD8 base units."""
        if self.session_id is None:
            self.discover_session()
        return tab402.remaining(self.tab, self.session_id)  # type: ignore[arg-type]

    # ---------------------------------------------------------------- signing
    def _ceiling(self) -> int | None:
        """The local price ceiling: explicit, or the session's per-charge cap.

        When a session is configured but its cap cannot be read, the client refuses to sign rather
        than signing with no ceiling at all (fail closed).
        """
        if self.max_price is not None:
            return int(self.max_price)
        if self.session_id is None:
            return None
        try:
            return int(tab402.session(self.tab, self.session_id)["perChargeCap"])
        except Exception as exc:
            raise Tab402Error(
                "cannot read the session's per-charge cap, so no price ceiling could be enforced; "
                f"pass max_price explicitly or fix the RPC ({str(exc)[:120]})"
            ) from exc

    def _sign(self, terms: dict, resource_path: str) -> str:
        """Build and sign the `X-PAYMENT` header for these terms."""
        if self.session_id is None:
            self.discover_session()
        amount = int(terms["maxAmountRequired"])
        ceiling = self._ceiling()
        if ceiling is not None and amount > ceiling:
            raise PaymentRequired(
                f"challenge wants {tab402.fmt(amount)} tUSD8, above the local ceiling of "
                f"{tab402.fmt(ceiling)}",
                terms,
            )
        payee = tab402.Web3.to_checksum_address(terms["payTo"])
        memo = tab402.resource_memo(resource_path)
        # The price is the contract's, not only the merchant's: when the tab enforces its menu, a
        # challenge whose amount is not the published price for this resource would be refused at
        # settlement, so the client checks it before signing and says what the difference is.
        enforced = bool(terms.get("priceEnforcedOnChain"))
        if enforced:
            try:
                published = int(tab402.price_of(self.tab, payee, memo)["amount"])
            except Exception as exc:
                raise Tab402Error(
                    f"the tab enforces a price list but its menu could not be read ({str(exc)[:120]}); "
                    "refusing to sign"
                ) from exc
            if published != amount:
                raise PriceMismatch(
                    f"the merchant asks {tab402.fmt(amount)} tUSD8 for {resource_path}, but the price "
                    f"published on chain is {tab402.fmt(published) if published else 'nothing (not on the menu)'}",
                    terms,
                )
            self.steps.append("menu: the contract publishes %s tUSD8 for %s" % (tab402.fmt(published), resource_path))
        if self.preflight and self.session_id is not None:
            self.steps.append("preflight: quote(%d, %s, %d)" % (int(self.session_id), payee[:10], amount))
            try:
                q = tab402.quote(self.tab, int(self.session_id), payee, amount, memo)
                code, failing = int(q["code"]), int(q["failing"])
            except Exception as exc:
                # fail closed: if the policy cannot be read, the client does not know whether the
                # charge is inside the mandate, so it does not sign (pass preflight=False to opt out)
                raise Tab402Error(
                    f"preflight could not read the tab's policy ({str(exc)[:120]}); refusing to sign"
                ) from exc
            if code != 0:
                reason = tab402.REASON.get(code, "refused")
                raise PaymentRequired(
                    f"the tab's policy would refuse this charge: session {failing} — {reason}", terms
                )
            split = q
            if split:
                self.steps.append(
                    "preflight: merchant nets %s, tab fee %s of %s tUSD8"
                    % (tab402.fmt(split["merchantNet"]), tab402.fmt(split["fee"]), tab402.fmt(split["gross"]))
                )
        order_id = bytes.fromhex(str(terms["orderId"]).removeprefix("0x"))
        deadline = int(terms["deadline"]) if terms.get("deadline") else int(time.time()) + int(terms.get("expiresIn", 240))
        now = int(time.time())
        if deadline <= now + 5:
            raise PaymentRequired("the challenge's deadline has already passed", terms)
        if deadline > now + 600:
            raise PaymentRequired("the challenge asks for a deadline more than 10 minutes out", terms)
        chain_id = int(terms.get("chainId") or (self.chain_id if self.chain_id is not None else self.w3.eth.chain_id))
        data = tab402.typed_data(
            self.tab_address, chain_id, int(self.session_id or 0), payee, amount, order_id, deadline, memo
        )
        signed = Account.sign_message(encode_typed_data(full_message=data), private_key=self.account.key)
        signature = signed.signature.to_0x_hex()
        payload = {
            "x402Version": 1,
            "scheme": terms.get("scheme", "tab402-exact"),
            "sessionId": int(self.session_id or 0),
            "payTo": payee,
            "amount": str(amount),
            "orderId": "0x" + order_id.hex(),
            "deadline": deadline,
            "memo": "0x" + memo.hex(),
            "signature": signature,
        }
        return base64.b64encode(json.dumps(payload).encode()).decode()

    def _refetch(self, terms: dict) -> str | None:
        """The X-PAYMENT-REFETCH proof for this order, signed with the session key."""
        try:
            order_id = bytes.fromhex(str(terms.get("orderId", "")).removeprefix("0x"))
            if len(order_id) != 32:
                return None
            chain_id = int(terms.get("chainId") or (self.chain_id if self.chain_id is not None else self.w3.eth.chain_id))
            proof = tab402.sign_refetch(
                self.account.key.to_0x_hex(), self.tab_address, chain_id, int(self.session_id or 0), order_id
            )
            return base64.b64encode(json.dumps(proof).encode()).decode()
        except Exception:
            return None

    def recover(self, resource: str, order_id: str) -> Payment:
        """Re-download a body you already paid for, without paying again.

        The merchant accepts a fresh `Refetch` signature from the session key (the same proof every
        paid call carries) and needs only the order id, so an agent that lost the original response,
        or whose process restarted, can finish the purchase instead of buying it twice.
        """
        url = resource if resource.startswith("http") else f"{self.network}{resource}"
        path = _path_of(url)
        if self.session_id is None:
            self.discover_session()
        order_bytes = bytes.fromhex(str(order_id).removeprefix("0x"))
        if len(order_bytes) != 32:
            raise Tab402Error("order id must be 32 bytes")
        proof = tab402.sign_refetch(
            self.account.key.to_0x_hex(), self.tab_address, self._expected_chain(),
            int(self.session_id or 0), order_bytes,
        )
        header = base64.b64encode(json.dumps(proof).encode()).decode()
        status, headers, body = self._request(url, refetch=header)
        if status != 200:
            reason = body.get("error") or body.get("detail") or f"merchant answered {status}"
            raise Tab402Error(f"could not recover {order_id}: {reason}")
        receipt = None
        raw_receipt = _header(headers, "x-payment-response")
        if raw_receipt:
            try:
                receipt = Receipt.from_payload(json.loads(base64.b64decode(raw_receipt)))
            except Exception:
                receipt = None
        self.steps = [f"GET {url} with X-PAYMENT-REFETCH for {order_id[:12]}…", "200 → recovered body"]
        payment = Payment(body=body, receipt=receipt, resource=path, steps=self.steps)
        return self._delivered(payment, url, order_id)

    def _delivered(self, payment: Payment, url: str, order_id: str) -> Payment:
        """Accept a 200 only if it actually carries the paid data.

        A merchant whose charge settled but whose data source failed answers 200 with the receipt
        and `dataUnavailable` (see the server's delivery order). That is not a purchase: calling it
        one would hand the agent `None` as if it had been paid for, and calling it a refusal would
        make it pay twice. It raises `DeliveryIncomplete`, which names the order to recover.
        """
        body = payment.body if isinstance(payment.body, dict) else {}
        unavailable = body.get("dataUnavailable")
        # presence, not truthiness: a merchant whose data source failed may send an empty reason,
        # and treating that as success would hand the agent `None` for money it already spent
        if "dataUnavailable" in body and body.get("data") is None:
            raise DeliveryIncomplete(str(unavailable or "no data in the answer"), order_id, url,
                                     payment.receipt)
        return payment

    def _expected_chain(self) -> int:
        if self.chain_id is None:
            self.chain_id = int(self.w3.eth.chain_id)
        return int(self.chain_id)

    def _check_terms(self, terms: dict) -> None:
        """The merchant's terms must describe *our* tab on *our* chain before we sign.

        A challenge is what an attacker controls when the merchant is hostile or the channel is
        MITM'd, so nothing here is optional: no tab, another tab, another chain, no payee or no
        32-byte order id all mean "refuse", never "probably fine".
        """
        tab = str(terms.get("tab", "")).strip()
        if not tab:
            raise PaymentRequired("merchant did not name the tab", terms)
        if tab.lower() != self.tab_address.lower():
            raise PaymentRequired(f"terms are for tab {tab}, not {self.tab_address}", terms)
        expected = self._expected_chain()
        got = int(terms.get("chainId", 0) or 0)
        if got != expected:
            raise PaymentRequired(f"terms are for chain {got or 'unknown'}, not {expected}", terms)
        if not terms.get("orderId") or len(str(terms["orderId"]).removeprefix("0x")) != 64:
            raise PaymentRequired("merchant did not return a 32-byte orderId", terms)
        if not terms.get("payTo"):
            raise PaymentRequired("merchant did not return a payee", terms)

    # ---------------------------------------------------------------- http
    def _request(self, url: str, payment: str | None = None, refetch: str | None = None) -> tuple[int, dict, dict]:
        req = urllib.request.Request(
            url, headers={"accept": "application/json", "user-agent": USER_AGENT}
        )
        if payment:
            req.add_header("X-PAYMENT", payment)
        if refetch:
            # proves this client still holds the session key, so a retry of a settled payment can
            # re-download the body that its (public) charge signature alone must not unlock
            req.add_header("X-PAYMENT-REFETCH", refetch)
        opener = urllib.request.build_opener(_NoRedirect)
        try:
            with opener.open(req, timeout=self.timeout) as resp:
                raw = resp.read(MAX_BODY).decode()
                return resp.status, dict(resp.headers), json.loads(raw) if raw else {}
        except urllib.error.HTTPError as exc:
            raw = exc.read(MAX_BODY).decode(errors="replace")
            try:
                body = json.loads(raw)
            except json.JSONDecodeError:
                body = {"raw": raw[:400]}
            return exc.code, dict(exc.headers), body
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            raise Tab402Error(f"request to {url} failed: {str(exc)[:200]}") from exc

    def pay(self, resource: str) -> Payment:
        """Buy one resource and return the body, the receipt and the trace of the exchange."""
        url = resource if resource.startswith("http") else f"{self.network}{resource}"
        path = _path_of(url)
        self.steps = [f"GET {url}"]

        status, headers, body = self._request(url)
        if status == 200:
            # a merchant that answers without a payment: nothing to do
            return Payment(body=body, resource=path, steps=self.steps + ["200 without payment"])
        if status != 402:
            raise Tab402Error(f"expected 402, got {status}: {json.dumps(body)[:200]}")

        terms = _terms_from(headers, body)
        self.steps.append("402 → terms received")
        self._check_terms(terms)
        header = self._sign(terms, path)
        self.steps.append(f"signed charge for {tab402.fmt(int(terms['maxAmountRequired']))} tUSD8")
        refetch = self._refetch(terms)
        self.last_order_id = str(terms["orderId"])

        try:
            status, headers, body = self._request(url, payment=header, refetch=refetch)
        except Tab402Error as exc:
            # the socket died: the charge may still settle, so hand back the order id instead of
            # letting the caller pay a second time for the same purchase
            raise SettlementUnknown(
                f"the settlement request failed ({exc}); order {self.last_order_id} may still land — "
                f"call recover({url!r}, {self.last_order_id!r}) before paying again",
                self.last_order_id, url,
            ) from exc
        if status != 200:
            reason = body.get("error") or body.get("detail") or f"merchant answered {status}"
            # a broadcast the merchant has not seen mined yet is not a refusal: the payment may
            # land, so the caller must recover this order instead of taking a fresh quote
            if status == 402 and str(body.get("error", "")).startswith("settlement pending"):
                raise SettlementUnknown(
                    f"settlement still pending ({reason}); order {self.last_order_id} may land — "
                    f"call recover({url!r}, {self.last_order_id!r}) before paying again",
                    self.last_order_id, url,
                )
            if status >= 500:
                # a merchant that says it could not even record the order has charged nothing, so
                # this is a plain retry — telling the caller to "recover" would send it hunting a
                # payment that does not exist
                if body.get("charged") is False:
                    raise Tab402Error(
                        f"merchant could not record the order ({reason}); nothing was charged, retry"
                    )
                raise SettlementUnknown(
                    f"merchant answered {status} ({reason}); order {self.last_order_id} may still land",
                    self.last_order_id, url,
                )
            if status == 402:
                raise PaymentRequired(str(reason), body)
            raise Tab402Error(f"settlement failed ({status}): {reason}")

        receipt = None
        raw_receipt = _header(headers, "x-payment-response")
        if raw_receipt:
            try:
                receipt = Receipt.from_payload(json.loads(base64.b64decode(raw_receipt)))
            except Exception:
                receipt = None
        self.steps.append("200 → paid body delivered" + (f" (tx {receipt.tx_hash[:12]}…)" if receipt else ""))
        payment = Payment(
            body=body,
            receipt=receipt,
            amount=int(terms["maxAmountRequired"]),
            resource=path,
            steps=self.steps,
        )
        return self._delivered(payment, url, self.last_order_id)

    def fetch(self, resource: str) -> dict:
        """The three-line UX: buy the resource and return its body. Raises on refusal."""
        return self.pay(resource).body

    def try_fetch(self, resource: str) -> Payment | None:
        """Like `fetch`, but returns None when the payment is refused (for an agent loop)."""
        try:
            return self.pay(resource)
        except PaymentRequired:
            return None


def _path_of(url: str) -> str:
    """Resource path of a URL without pulling in urllib.parse at module level."""
    from urllib.parse import urlparse as _urlparse

    return _urlparse(url).path


def _header(headers: dict, name: str) -> str:
    """Case-insensitive header read: HTTP/2 proxies lowercase every header name."""
    for key, value in headers.items():
        if str(key).lower() == name.lower():
            return str(value)
    return ""


def _terms_from(headers: dict, body: dict) -> dict:
    """The accepted terms: the merchant's `X-PAYMENT-REQUIRED` header, else the JSON body."""
    raw = _header(headers, "x-payment-required")
    if raw:
        try:
            data = json.loads(base64.b64decode(raw))
        except Exception as exc:
            raise Tab402Error(f"X-PAYMENT-REQUIRED is not base64 JSON: {exc}") from exc
        accepts = data.get("accepts") or []
        if not accepts:
            raise Tab402Error("merchant sent no accepted terms")
        return accepts[0]
    accepts = (body or {}).get("accepts") or []
    if not accepts:
        raise Tab402Error("402 without terms")
    return accepts[0]


# --------------------------------------------------------------------- tiny CLI
def _main(argv: list[str]) -> int:
    import argparse

    ap = argparse.ArgumentParser(description="Buy a Tab402 resource with one command")
    ap.add_argument("url", help="full URL or /path (with --network)")
    ap.add_argument("--key", default=os.environ.get("TAB402_SESSION_KEY"), help="session private key")
    ap.add_argument("--tab", default=os.environ.get("TAB_ADDRESS"), help="SpendTab address")
    ap.add_argument("--session", type=int, default=os.environ.get("TAB402_SESSION_ID"), help="session id")
    ap.add_argument("--network", default=os.environ.get("TAB402_NETWORK", ""),
                    help="merchant base URL, when the url argument is only a path")
    ap.add_argument("--max-price", type=float, default=None, help="ceiling in tUSD8 (e.g. 0.30)")
    args = ap.parse_args(argv)
    if not args.key or not args.tab:
        ap.error("--key and --tab (or TAB402_SESSION_KEY / TAB_ADDRESS) are required")
    ceiling = int(round(args.max_price * 1e6)) if args.max_price is not None else None
    client = Tab402Client(args.key, args.tab, session_id=args.session, network=args.network or None,
                          max_price=ceiling)
    try:
        payment = client.pay(args.url)
    except PaymentRequired as exc:
        print(json.dumps({"refused": str(exc), "terms": exc.terms}, indent=2))
        return 2
    print(json.dumps({"body": payment.body, "receipt": payment.receipt.__dict__ if payment.receipt else None,
                      "steps": payment.steps}, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(_main(sys.argv[1:]))
