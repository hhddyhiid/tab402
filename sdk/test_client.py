"""Tests for the Tab402 Python SDK, against a fake merchant over real HTTP.

The fake merchant issues a 402 challenge, then verifies the client's `X-PAYMENT` exactly the way
the real server does (EIP-712 recovery against the session key, order id, memo and amount), so the
test proves the signing path without a chain or a deployed contract.
"""

from __future__ import annotations

import base64
import json
import secrets
import sys
import threading
import time
import types
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from eth_account import Account  # noqa: E402
from eth_account.messages import encode_typed_data  # noqa: E402

from lib import tab402  # noqa: E402
from sdk.tab402_client import (  # noqa: E402
    DeliveryIncomplete, PaymentRequired, PriceMismatch, SettlementUnknown, Tab402Client, Tab402Error,
)

TAB = "0xEcdc7Ccb888E2737a5a2853fa8ddab44B27179a5"
OTHER_TAB = "0x000000000000000000000000000000000000dEaD"
CHAIN_ID = 44005
PRICE = 250_000
SESSION_ID = 5
SESSION_KEY = "0x" + "11" * 32
PAYEE = Account.from_key("0x" + "22" * 32).address


class FakeMerchant:
    """The smallest merchant that honours the x402 shape this SDK speaks."""

    def __init__(self, tab: str = TAB, price: int = PRICE, session_key: str | None = None):
        self.tab = tab
        self.price = price
        self.session_key = session_key or Account.from_key(SESSION_KEY).address
        self.orders: dict[str, str] = {}
        self.attempts: list[dict] = []
        self.paid: list[dict] = []
        self.refetches: list[str] = []
        # "ok": the data comes back; "incomplete": the charge settled but the data read failed;
        # "empty-reason": the same, with a merchant that sends no reason at all
        self.delivery = "ok"
        # a merchant that could not record the order has spent nothing (503, charged: false)
        self.store_error = False

    def answer(self, path: str, payload: dict) -> tuple[int, dict, dict]:
        """The paid answer: the body, or the receipt plus a dataUnavailable marker."""
        receipt = {
            "success": True,
            "network": "qday-aevum-44005",
            "txHash": "0x" + "ab" * 32,
            "amount": payload["amount"],
            "asset": "tUSD8",
            "payTo": payload["payTo"],
            "orderId": payload["orderId"],
            "sessionId": payload["sessionId"],
            "settledAt": int(time.time()),
            "explorer": tab402.explorer_tx("0x" + "ab" * 32),
        }
        if self.delivery in ("incomplete", "empty-reason"):
            body = {
                "resource": path,
                "data": None,
                "dataUnavailable": "rpc timeout" if self.delivery == "incomplete" else "",
                "retry": "the charge is settled and will not be taken again: GET this resource "
                         "with X-PAYMENT-REFETCH for the same orderId to fetch the data",
                "receipt": receipt,
            }
        else:
            body = {"resource": path, "data": {"mid": 1.23}, "paid": {"amount": payload["amount"]},
                    "receipt": receipt}
        return 200, body, {"X-PAYMENT-RESPONSE": base64.b64encode(json.dumps(receipt).encode()).decode()}

    def terms(self, path: str) -> dict:
        order_id = "0x" + secrets.token_bytes(32).hex()
        self.orders[order_id] = path
        return {
            "x402Version": 1,
            "accepts": [
                {
                    "scheme": "tab402-exact",
                    "network": "qday-aevum-44005",
                    "chainId": CHAIN_ID,
                    "tab": self.tab,
                    "asset": tab402.TUSD8,
                    "assetSymbol": "tUSD8",
                    "payTo": PAYEE,
                    "maxAmountRequired": str(self.price),
                    "resource": path,
                    "orderId": order_id,
                    "expiresIn": 240,
                }
            ],
        }

    def verify(self, header: str, path: str) -> tuple[bool, str]:
        payload = json.loads(base64.b64decode(header))
        self.attempts.append(payload)
        order_hex = str(payload.get("orderId", "")).lower()
        if self.orders.get(order_hex) != path:
            return False, "order id was not issued by this merchant"
        if int(payload.get("amount", 0)) != self.price:
            return False, "wrong amount"
        if int(payload.get("sessionId", 0)) != SESSION_ID:
            return False, "wrong session"
        if tab402.Web3.to_checksum_address(payload["payTo"]) != PAYEE:
            return False, "wrong payee"
        data = tab402.typed_data(
            self.tab,
            CHAIN_ID,
            int(payload["sessionId"]),
            tab402.Web3.to_checksum_address(payload["payTo"]),
            int(payload["amount"]),
            bytes.fromhex(order_hex.removeprefix("0x")),
            int(payload["deadline"]),
            bytes.fromhex(str(payload["memo"]).removeprefix("0x")),
        )
        try:
            signer = Account.recover_message(
                encode_typed_data(full_message=data), signature=payload["signature"]
            )
        except Exception as exc:  # malformed signature
            return False, f"bad signature: {exc}"
        if signer.lower() != self.session_key.lower():
            return False, "signature is not from the session key"
        if bytes.fromhex(str(payload["memo"]).removeprefix("0x")) != tab402.resource_memo(path):
            return False, "memo does not match the resource"
        return True, ""


class _Handler(BaseHTTPRequestHandler):
    merchant: FakeMerchant

    def log_message(self, *args):  # keep the test output clean
        pass

    def _send(self, status: int, body: dict, headers: dict | None = None) -> None:
        raw = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(raw)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        path = urlparse(self.path).path
        m = self.merchant
        header = self.headers.get("X-PAYMENT")
        refetch = self.headers.get("X-PAYMENT-REFETCH")
        if not header and refetch:
            # a re-download carries only the order id and a fresh proof: no second charge
            m.refetches.append(refetch)
            proof = json.loads(base64.b64decode(refetch))
            payload = {"amount": str(m.price), "payTo": PAYEE, "orderId": proof["orderId"],
                       "sessionId": str(proof["sessionId"])}
            status, body, headers = m.answer(path, payload)
            self._send(status, body, headers)
            return
        if not header:
            terms = m.terms(path)
            self._send(
                402,
                terms,
                {"X-PAYMENT-REQUIRED": base64.b64encode(json.dumps(terms).encode()).decode()},
            )
            return
        ok, why = m.verify(header, path)
        if not ok:
            self._send(402, {"error": why})
            return
        if m.store_error:
            self._send(503, {"error": "the merchant cannot record this order right now; nothing "
                                      "was charged", "charged": False})
            return
        payload = json.loads(base64.b64decode(header))
        status, body, headers = m.answer(path, payload)
        m.paid.append(body["receipt"])
        self._send(status, body, headers)


class SDKTest(unittest.TestCase):
    def setUp(self):
        self.merchant = FakeMerchant()
        handler = type("BoundHandler", (_Handler,), {"merchant": self.merchant})
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"

def _client(**kwargs) -> Tab402Client:
    return Tab402Client(SESSION_KEY, TAB, session_id=SESSION_ID, network=kwargs.pop("network", None),
                        max_price=kwargs.pop("max_price", PRICE), chain_id=CHAIN_ID, preflight=False, **kwargs)


class IncompleteDeliveryTest(SDKTest):
    """A charge that settled without its data is neither a purchase nor a refusal (#6)."""

    def test_a_settled_charge_without_its_data_is_not_a_purchase(self):
        self.merchant.delivery = "incomplete"
        client = _client(network=self.base)
        with self.assertRaises(DeliveryIncomplete) as ctx:
            client.pay("/api/v1/market-signal")
        err = ctx.exception
        self.assertEqual(err.order_id, client.last_order_id)
        self.assertTrue(err.resource.startswith("http"))
        self.assertIsNotNone(err.receipt)  # the money moved, so the receipt is in hand
        self.assertEqual(err.receipt.amount, str(PRICE))
        self.assertIn("do not pay again", str(err))
        self.assertEqual(len(self.merchant.paid), 1)

    def test_recover_fetches_the_data_of_an_order_whose_body_was_missing(self):
        client = _client(network=self.base)
        self.merchant.delivery = "incomplete"
        with self.assertRaises(DeliveryIncomplete) as ctx:
            client.pay("/api/v1/market-signal")
        self.merchant.delivery = "ok"
        payment = client.recover(ctx.exception.resource, ctx.exception.order_id)
        self.assertEqual(payment.body["data"], {"mid": 1.23})
        self.assertEqual(payment.receipt.amount, str(PRICE))
        self.assertEqual(len(self.merchant.paid), 1)  # recovering never charges again
        self.assertEqual(len(self.merchant.refetches), 1)

    def test_recover_says_so_while_the_data_source_is_still_down(self):
        client = _client(network=self.base)
        self.merchant.delivery = "incomplete"
        with self.assertRaises(DeliveryIncomplete) as ctx:
            client.pay("/api/v1/market-signal")
        with self.assertRaises(DeliveryIncomplete):
            client.recover(ctx.exception.resource, ctx.exception.order_id)
        self.assertEqual(len(self.merchant.paid), 1)

    def test_an_empty_reason_is_still_an_incomplete_delivery(self):
        """An empty marker must not read as "the data is fine"."""
        self.merchant.delivery = "empty-reason"
        client = _client(network=self.base)
        with self.assertRaises(DeliveryIncomplete) as ctx:
            client.pay("/api/v1/market-signal")
        self.assertIsNotNone(ctx.exception.receipt)

    def test_a_merchant_that_recorded_nothing_is_a_plain_retry(self):
        """503 with `charged: false` must not send the agent hunting a payment that never happened."""
        self.merchant.store_error = True
        client = _client(network=self.base)
        with self.assertRaises(Tab402Error) as ctx:
            client.pay("/api/v1/market-signal")
        self.assertNotIsInstance(ctx.exception, SettlementUnknown)
        self.assertIn("nothing was charged", str(ctx.exception))
        self.assertEqual(self.merchant.paid, [])


class PaymentFlowTest(SDKTest):
    def test_pay_returns_body_and_receipt(self):
        client = _client(network=self.base)
        payment = client.pay("/api/v1/market-signal")
        self.assertEqual(payment.body["data"], {"mid": 1.23})
        self.assertIsNotNone(payment.receipt)
        self.assertEqual(payment.receipt.amount, str(PRICE))
        self.assertEqual(payment.amount, PRICE)
        self.assertTrue(payment.receipt.tx_hash.startswith("0xab"))
        self.assertEqual(len(self.merchant.paid), 1)

    def test_a_lost_response_hands_back_the_order_id(self):
        """The settlement request dies after signing: the caller must learn what to recover."""
        client = _client(network=self.base)
        original = client._request
        calls = {"n": 0}

        def flaky(url, payment=None, refetch=None):
            if payment:
                raise Tab402Error("connection reset by peer")
            return original(url, payment, refetch)

        client._request = flaky
        with self.assertRaises(SettlementUnknown) as ctx:
            client.pay("/api/v1/market-signal")
        self.assertEqual(ctx.exception.order_id, client.last_order_id)
        self.assertTrue(ctx.exception.order_id.startswith("0x"))
        self.assertIn("recover", str(ctx.exception))

    def test_a_lost_response_hands_back_a_full_url_to_recover(self):
        """`recover()` must not depend on the client having been built with `network=`."""
        client = _client()  # no network: the documented three-line usage
        full = self.base + "/api/v1/market-signal"
        original = client._request

        def flaky(url, payment=None, refetch=None):
            if payment:
                raise Tab402Error("connection reset by peer")
            return original(url, payment, refetch)

        client._request = flaky
        with self.assertRaises(SettlementUnknown) as ctx:
            client.pay(full)
        self.assertEqual(ctx.exception.resource, full)
        seen = {}

        def capture(url, payment=None, refetch=None):
            seen["url"] = url
            raise Tab402Error("stop here")

        client._request = capture
        with self.assertRaises(Tab402Error):
            client.recover(ctx.exception.resource, ctx.exception.order_id)
        self.assertEqual(seen["url"], full)

    def test_settlement_pending_is_not_a_refusal(self):
        """A 402 that says the broadcast is still pending must not look like a policy refusal,
        or an agent loop takes a fresh quote and pays a second time."""
        client = _client(network=self.base)
        original = client._request

        def pending(url, payment=None, refetch=None):
            if payment:
                return 402, {}, {"error": "settlement pending", "detail": "retry in a moment"}
            return original(url, payment, refetch)

        client._request = pending
        with self.assertRaises(SettlementUnknown) as ctx:
            client.pay("/api/v1/market-signal")
        self.assertTrue(ctx.exception.resource.startswith("http"))
        # try_fetch only swallows a real refusal: an unknown settlement must surface
        with self.assertRaises(SettlementUnknown):
            client.try_fetch("/api/v1/market-signal")

    def test_fetch_returns_body_only(self):
        client = _client(network=self.base)
        body = client.fetch("/api/v1/sentiment")
        self.assertEqual(body["resource"], "/api/v1/sentiment")

    def test_signature_covers_the_resource_memo(self):
        client = _client(network=self.base)
        client.pay("/api/v1/forecast")
        sent = self.merchant.attempts[0]
        self.assertEqual(
            bytes.fromhex(str(sent["memo"]).removeprefix("0x")), tab402.resource_memo("/api/v1/forecast")
        )
        self.assertEqual(sent["sessionId"], SESSION_ID)
        self.assertEqual(int(sent["amount"]), PRICE)

    def test_local_ceiling_refuses_before_signing(self):
        client = Tab402Client(SESSION_KEY, TAB, session_id=SESSION_ID, network=self.base,
                              max_price=100_000, chain_id=CHAIN_ID, preflight=False)
        with self.assertRaises(PaymentRequired):
            client.pay("/api/v1/market-signal")
        self.assertEqual(self.merchant.attempts, [])

    def test_terms_for_another_tab_are_refused(self):
        self.merchant.tab = OTHER_TAB
        client = _client(network=self.base)
        with self.assertRaises(PaymentRequired):
            client.pay("/api/v1/market-signal")
        self.assertEqual(self.merchant.attempts, [])

    def test_wrong_price_is_refused_by_the_ceiling(self):
        self.merchant.price = 900_000
        client = _client(network=self.base)
        with self.assertRaises(PaymentRequired):
            client.pay("/api/v1/market-signal")
        self.assertEqual(self.merchant.attempts, [])

    def test_missing_tab_is_refused(self):
        self.merchant.tab = ""
        client = _client(network=self.base)
        with self.assertRaises(PaymentRequired):
            client.pay("/api/v1/market-signal")
        self.assertEqual(self.merchant.attempts, [])

    def test_wrong_chain_is_refused(self):
        original = self.merchant.terms

        def wrong_chain(path):
            t = original(path)
            t["accepts"][0]["chainId"] = 1
            return t

        self.merchant.terms = wrong_chain
        client = _client(network=self.base)
        with self.assertRaises(PaymentRequired) as ctx:
            client.pay("/api/v1/market-signal")
        self.assertIn("chain", str(ctx.exception))
        self.assertEqual(self.merchant.attempts, [])

    def test_header_lookup_is_case_insensitive(self):
        from sdk.tab402_client import _header

        self.assertEqual(_header({"x-payment-response": "abc"}, "X-PAYMENT-RESPONSE"), "abc")
        self.assertEqual(_header({"X-Payment-Response": "abc"}, "x-payment-response"), "abc")
        self.assertEqual(_header({}, "x-payment-response"), "")

    def test_try_fetch_returns_none_on_refusal(self):
        self.merchant.price = 900_000
        client = _client(network=self.base)
        self.assertIsNone(client.try_fetch("/api/v1/market-signal"))


class PreflightTest(unittest.TestCase):
    """A charge the contract would refuse must never be signed."""

    def test_preview_refusal_stops_before_signing(self):
        import types

        client = Tab402Client(SESSION_KEY, TAB, session_id=SESSION_ID, network="http://127.0.0.1:1",
                              max_price=PRICE, chain_id=CHAIN_ID)
        client._tab = types.SimpleNamespace()
        orig = tab402.quote
        tab402.quote = lambda _tab, sid, payee, amount, memo=None: {
            "code": 4, "failing": 7, "reason": "amount above the per-charge cap",
            "gross": amount, "fee": 0, "merchantNet": amount, "published": 0, "priceListEnforced": False}
        self.addCleanup(setattr, tab402, "quote", orig)
        with self.assertRaises(PaymentRequired) as ctx:
            client._sign({
                "tab": TAB, "chainId": CHAIN_ID, "payTo": PAYEE, "maxAmountRequired": str(PRICE),
                "orderId": "0x" + "12" * 32, "expiresIn": 240,
            }, "/api/v1/market-signal")
        self.assertIn("session 7", str(ctx.exception))

    def test_a_clean_preview_signs(self):
        import types

        client = Tab402Client(SESSION_KEY, TAB, session_id=SESSION_ID, network="http://127.0.0.1:1",
                              max_price=PRICE, chain_id=CHAIN_ID)
        client._tab = types.SimpleNamespace()
        orig = tab402.quote
        tab402.quote = lambda _tab, sid, payee, amount, memo=None: {
            "code": 0, "failing": 0, "reason": "ok",
            "gross": amount, "fee": 0, "merchantNet": amount, "published": amount, "priceListEnforced": False}
        self.addCleanup(setattr, tab402, "quote", orig)
        header = client._sign({
            "tab": TAB, "chainId": CHAIN_ID, "payTo": PAYEE, "maxAmountRequired": str(PRICE),
            "orderId": "0x" + "12" * 32, "expiresIn": 240,
        }, "/api/v1/market-signal")
        self.assertTrue(header)


class QuoteSplitTest(unittest.TestCase):
    """An agent can show the fee split before it signs anything."""

    def test_quote_reports_the_split(self):
        import types

        client = Tab402Client(SESSION_KEY, TAB, session_id=SESSION_ID, network="http://127.0.0.1:1",
                              chain_id=CHAIN_ID, preflight=False)
        client._tab = types.SimpleNamespace()
        orig = tab402.preview_charge
        tab402.preview_charge = lambda _tab, sid, payee, amount: {
            "code": 0, "failing": 0, "reason": "ok", "gross": amount, "fee": amount * 3 // 100, "merchantNet": amount - amount * 3 // 100,
        }
        self.addCleanup(setattr, tab402, "preview_charge", orig)
        q = client.quote("0x" + "44" * 20, PRICE)
        self.assertEqual(q["code"], 0)
        self.assertEqual(q["gross"], PRICE)
        self.assertEqual(q["fee"] + q["merchantNet"], PRICE)


class FailClosedTest(unittest.TestCase):
    """A client that cannot prove the policy must not sign."""

    def test_preview_error_refuses_to_sign(self):
        import types

        client = Tab402Client(SESSION_KEY, TAB, session_id=SESSION_ID, network="http://127.0.0.1:1",
                              max_price=PRICE, chain_id=CHAIN_ID)
        client._tab = types.SimpleNamespace()
        orig = tab402.preview
        tab402.preview = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("rpc down"))
        self.addCleanup(setattr, tab402, "preview", orig)
        with self.assertRaises(Tab402Error) as ctx:
            client._sign({"tab": TAB, "chainId": CHAIN_ID, "payTo": PAYEE,
                          "maxAmountRequired": str(PRICE), "orderId": "0x" + "12" * 32, "expiresIn": 240},
                         "/api/v1/market-signal")
        self.assertIn("refusing to sign", str(ctx.exception))

    def test_ceiling_read_error_refuses(self):
        import types

        client = Tab402Client(SESSION_KEY, TAB, session_id=SESSION_ID, chain_id=CHAIN_ID, preflight=False)
        client._tab = types.SimpleNamespace()
        orig = tab402.session
        tab402.session = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("rpc down"))
        self.addCleanup(setattr, tab402, "session", orig)
        with self.assertRaises(Tab402Error):
            client._ceiling()

    def test_deadline_far_in_the_future_is_refused(self):
        import types

        client = Tab402Client(SESSION_KEY, TAB, session_id=SESSION_ID, chain_id=CHAIN_ID,
                              max_price=PRICE, preflight=False)
        client._tab = types.SimpleNamespace()
        with self.assertRaises(PaymentRequired) as ctx:
            client._sign({"tab": TAB, "chainId": CHAIN_ID, "payTo": PAYEE, "maxAmountRequired": str(PRICE),
                          "orderId": "0x" + "12" * 32, "deadline": int(time.time()) + 7200},
                         "/api/v1/market-signal")
        self.assertIn("deadline", str(ctx.exception))

    def test_expired_deadline_is_refused(self):
        client = Tab402Client(SESSION_KEY, TAB, session_id=SESSION_ID, chain_id=CHAIN_ID,
                              max_price=PRICE, preflight=False)
        with self.assertRaises(PaymentRequired):
            client._sign({"tab": TAB, "chainId": CHAIN_ID, "payTo": PAYEE, "maxAmountRequired": str(PRICE),
                          "orderId": "0x" + "12" * 32, "deadline": int(time.time()) - 1},
                         "/api/v1/market-signal")


class DiscoveryTest(unittest.TestCase):
    """`discover_session` must never hand back a revoked session for a key that has a live one."""

    def _client(self, sessions: dict[int, dict], live: dict[int, bool]):
        import types

        client = Tab402Client(SESSION_KEY, TAB, chain_id=CHAIN_ID, max_price=PRICE, preflight=False)
        tab = types.SimpleNamespace()
        client._tab = tab
        client._w3 = types.SimpleNamespace(eth=types.SimpleNamespace(chain_id=CHAIN_ID))
        orig_session, orig_status = tab402.session, tab402.status
        tab402.session = lambda _tab, sid: sessions[sid]
        tab402.status = lambda _tab, sid: {"live": live.get(sid, False), "failing": 0, "code": 0, "reason": ""}
        self.addCleanup(setattr, tab402, "session", orig_session)
        self.addCleanup(setattr, tab402, "status", orig_status)
        tab.functions = types.SimpleNamespace(sessionCount=lambda: types.SimpleNamespace(call=lambda: len(sessions)))
        return client

    def test_picks_the_newest_live_session(self):
        me = Account.from_key(SESSION_KEY).address
        other = "0x" + "99" * 20
        # same key re-issued: 1 is dead, 3 is live, 2 belongs to someone else
        sessions = {1: {"key": me, "active": False}, 2: {"key": other, "active": True}, 3: {"key": me, "active": True}}
        client = self._client(sessions, live={1: False, 2: True, 3: True})
        self.assertEqual(client.discover_session(), 3)

    def test_skips_an_inactive_newest_session(self):
        me = Account.from_key(SESSION_KEY).address
        sessions = {1: {"key": me, "active": True}, 2: {"key": me, "active": False}}
        client = self._client(sessions, live={1: True, 2: False})
        self.assertEqual(client.discover_session(), 1)

    def test_raises_when_every_session_is_dead(self):
        me = Account.from_key(SESSION_KEY).address
        sessions = {1: {"key": me, "active": False}}
        client = self._client(sessions, live={1: False})
        with self.assertRaises(Tab402Error):
            client.discover_session()


class MenuTest(unittest.TestCase):
    """The price an agent pays is the one the tab publishes, and the client checks it before signing."""

    def _client(self):
        client = Tab402Client(SESSION_KEY, TAB, session_id=SESSION_ID, network="http://127.0.0.1:1",
                              max_price=PRICE, chain_id=CHAIN_ID)
        client._tab = types.SimpleNamespace()
        return client

    def test_the_menu_is_read_from_the_tab_not_from_the_merchant(self):
        orig = tab402.price_of
        orig_enforced = tab402.price_of

        def fake_price_of(tab, payee, resource):
            key = resource if isinstance(resource, bytes) else tab402.resource_memo(resource)
            return {"amount": 250_000 if key == tab402.resource_memo("/a") else 0,
                    "active": key == tab402.resource_memo("/a"), "updatedAt": 1_800_000_000}

        class Functions:
            @staticmethod
            def priceListEnforced():
                return types.SimpleNamespace(call=lambda: True)

        client = self._client()
        client._tab = types.SimpleNamespace(functions=Functions())
        tab402.price_of = fake_price_of
        self.addCleanup(setattr, tab402, "price_of", orig)
        menu = client.menu(PAYEE, ["/a", "/b"])
        self.assertTrue(menu["supported"])
        self.assertTrue(menu["enforced"])
        self.assertEqual(menu["entries"]["/a"]["amount"], 250_000)
        self.assertFalse(menu["entries"]["/b"]["active"])

    def test_a_challenge_that_disagrees_with_the_published_price_is_not_signed(self):
        orig = tab402.price_of
        tab402.price_of = lambda tab, payee, resource: {"amount": 300_000, "active": True, "updatedAt": 0}
        self.addCleanup(setattr, tab402, "price_of", orig)
        client = self._client()
        with self.assertRaises(PriceMismatch) as ctx:
            client._sign({
                "tab": TAB, "chainId": CHAIN_ID, "payTo": PAYEE, "maxAmountRequired": str(PRICE),
                "orderId": "0x" + "12" * 32, "expiresIn": 240,
                "priceEnforcedOnChain": True, "resource": "/api/v1/market-signal",
            }, "/api/v1/market-signal")
        self.assertIn("published on chain is 0.3", str(ctx.exception))

    def test_a_challenge_at_the_published_price_signs(self):
        orig = tab402.price_of
        orig_quote = tab402.quote
        tab402.price_of = lambda tab, payee, resource: {"amount": PRICE, "active": True, "updatedAt": 0}
        tab402.quote = lambda tab, sid, payee, amount, memo=None: {
            "code": 0, "failing": 0, "reason": "ok", "gross": amount, "fee": 0,
            "merchantNet": amount, "published": amount, "priceListEnforced": True}
        self.addCleanup(setattr, tab402, "price_of", orig)
        self.addCleanup(setattr, tab402, "quote", orig_quote)
        client = self._client()
        header = client._sign({
            "tab": TAB, "chainId": CHAIN_ID, "payTo": PAYEE, "maxAmountRequired": str(PRICE),
            "orderId": "0x" + "12" * 32, "expiresIn": 240,
            "priceEnforcedOnChain": True,
        }, "/api/v1/market-signal")
        payload = json.loads(base64.b64decode(header))
        self.assertEqual(payload["amount"], str(PRICE))
        self.assertTrue(any("menu:" in s for s in client.steps))



if __name__ == "__main__":
    unittest.main(verbosity=2)
