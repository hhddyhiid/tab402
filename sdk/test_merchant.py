"""Tests for the Tab402 merchant SDK — the seller's half of the protocol, no chain needed.

The middleware is exercised the way a real merchant deploys it: behind a WSGI server, over real
HTTP, with a buyer that signs EIP-712 charges exactly as `Tab402Client` does. The only stand-in is
the chain: `FakeChain` answers the six questions the protocol asks of it (which key owns this
session, would the policy accept, has this order been used, settle it), so a test can prove that
the middleware surfaces the *contract's* refusal instead of inventing policy of its own.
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
import urllib.error
import urllib.request
from pathlib import Path
from socketserver import ThreadingMixIn
from wsgiref.simple_server import WSGIRequestHandler, WSGIServer, make_server

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from eth_account import Account  # noqa: E402

from lib import tab402  # noqa: E402
from sdk.tab402_client import DeliveryIncomplete, Tab402Client  # noqa: E402
from sdk.tab402_merchant import (  # noqa: E402
    Chain, QuoteStore, Tab402Merchant, Tab402Middleware,
)

TAB = "0xEcdc7Ccb888E2737a5a2853fa8ddab44B27179a5"
PAYEE_KEY = "0x" + "22" * 32
PAYEE = Account.from_key(PAYEE_KEY).address
SESSION_KEY = "0x" + "11" * 32
SESSION_KEY_ADDR = Account.from_key(SESSION_KEY).address
OTHER_KEY = "0x" + "33" * 32
CHAIN_ID = 44005
PRICE = 1_000            # 0.001 tUSD8


class FakeChain(Chain):
    """The contract, as far as a merchant ever sees it."""

    chain_id = CHAIN_ID

    def __init__(self, sessions: dict[int, str] | None = None, bps: int = 300):
        self.sessions = sessions or {5: SESSION_KEY_ADDR, 6: SESSION_KEY_ADDR, 7: SESSION_KEY_ADDR}
        self.bps = bps
        self.preview_answer: tuple[int, int] = (0, 0)
        self.used: set[tuple[int, bytes]] = set()
        self.settlements: list[dict] = []
        self.receipts: dict[tuple[int, bytes], dict] = {}
        self.settle_delay = 0.0
        self.published: dict[str, int] = {}
        self.enforced = False
        self._tab = types.SimpleNamespace(functions=types.SimpleNamespace(
            priceListEnforced=lambda: types.SimpleNamespace(call=lambda: self.enforced)))
        self.settle_reverts = False
        self.settle_raises = False

    def payee(self) -> str:
        return PAYEE

    def session_key(self, session_id: int) -> str:
        if session_id not in self.sessions:
            raise KeyError(f"session {session_id}")
        return self.sessions[session_id]

    def preview(self, session_id: int, payee: str, amount: int, resource=None) -> tuple[int, int]:
        return self.preview_answer

    def published_price(self, resource) -> dict:
        path = resource if isinstance(resource, str) else str(resource)
        # a keyed path may be given as a path or as its 32-byte key; the fake stores paths
        if path.startswith("0x") and path not in self.published:
            path = next((p for p in self.published if tab402.resource_memo(p).hex() == path[2:]), path)
        amount = int(self.published.get(path, 0))
        return {"amount": amount, "active": amount > 0, "updatedAt": 0}



    def order_used(self, session_id: int, order_id: bytes) -> bool:
        return (int(session_id), bytes(order_id)) in self.used

    def receipt_for(self, session_id: int, order_id: bytes) -> dict | None:
        return self.receipts.get((int(session_id), bytes(order_id)))

    def fee_bps(self) -> int:
        return self.bps

    def settle(self, session_id: int, payee: str, amount: int, order_id: bytes, deadline: int,
               memo: bytes, signature: str) -> dict:
        if self.settle_delay:
            time.sleep(self.settle_delay)
        if self.settle_raises:
            raise TimeoutError("the receipt never arrived")
        self.settlements.append({"sessionId": session_id, "amount": amount})
        self.used.add((int(session_id), bytes(order_id)))
        if self.settle_reverts:
            return {"success": False, "txHash": "0x" + "00" * 32, "_status": 0}
        fee = amount * self.bps // 10_000
        self.receipts[(int(session_id), bytes(order_id))] = {
            "payee": payee, "signer": self.session_key(session_id), "amount": amount,
            "fee": fee, "settledAt": int(time.time()),
            # the real chain carries the resource binding in the `Charged` memo; a fake that left
            # it out would let a test pass on a rule the deployed merchant never enforces
            "memo": "0x" + bytes(memo).hex(),
        }
        return {
            "success": True, "network": "qday-aevum-44005",
            "txHash": "0x" + secrets.token_bytes(32).hex(), "blockNumber": 1,
            "amount": str(amount), "asset": "tUSD8", "payTo": payee,
            "fee": str(fee), "merchantNet": str(amount - fee),
            "orderId": "0x" + bytes(order_id).hex(), "sessionId": int(session_id),
            "settledAt": int(time.time()),
        }

    def contract_signature_ok(self, *args, **kwargs) -> bool:  # no contract wallets here
        return False

    def contract_digest_ok(self, wallet: str, digest: bytes, signature: str) -> bool:
        return False


def app_handler(environ: dict, start_response):
    body = json.dumps({"pair": "TUSD8/USDT", "price": "1.0000", "path": environ.get("PATH_INFO")}).encode()
    start_response("200 OK", [("content-type", "application/json; charset=utf-8"),
                              ("content-length", str(len(body)))])
    return [body]


class QuietHandler(WSGIRequestHandler):
    def log_message(self, *args) -> None:
        pass


class ThreadingWSGIServer(ThreadingMixIn, WSGIServer):
    """A real multi-threaded WSGI server: the concurrency test must exercise the claim lock."""
    daemon_threads = True


class Server:
    """The middleware on a real socket, so the buyer is a real HTTP client."""

    def __init__(self, merchant: Tab402Merchant, app=app_handler):
        self.httpd = make_server("127.0.0.1", 0, Tab402Middleware(app, merchant),
                                 server_class=ThreadingWSGIServer, handler_class=QuietHandler)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    @property
    def base(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


def get(url: str, headers: dict | None = None) -> tuple[int, dict, dict]:
    req = urllib.request.Request(url, headers={"accept": "application/json",
                                               "user-agent": "tab402-test/1.0", **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, dict(resp.headers), json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers), json.loads(exc.read() or b"{}")


class Buyer:
    """Signs exactly what `Tab402Client` signs, without needing a chain to preflight against."""

    def __init__(self, key: str = SESSION_KEY, session_id: int = 5):
        self.account = Account.from_key(key)
        self.session_id = session_id

    def payment(self, terms: dict, *, amount: int | None = None, key: str | None = None,
                order_id: str | None = None, memo: bytes | None = None) -> str:
        order = bytes.fromhex(str(order_id or terms["orderId"]).removeprefix("0x"))
        payee = tab402.Web3.to_checksum_address(terms["payTo"])
        deadline = int(terms["deadline"])
        value = int(amount if amount is not None else terms["maxAmountRequired"])
        data = tab402.typed_data(
            TAB, CHAIN_ID, self.session_id, payee, value, order, deadline,
            memo if memo is not None else tab402.resource_memo(terms["resource"]),
        )
        from eth_account.messages import encode_typed_data
        signature = Account.sign_message(encode_typed_data(full_message=data),
                                         private_key=key or self.account.key).signature.to_0x_hex()
        return _b64({"sessionId": self.session_id, "payTo": payee, "amount": str(value),
                     "orderId": "0x" + order.hex(), "deadline": deadline,
                     "memo": "0x" + (memo or tab402.resource_memo(terms["resource"])).hex(),
                     "signature": signature})


def _b64(payload: dict) -> str:
    return base64.b64encode(json.dumps(payload).encode()).decode()


def _terms(headers: dict) -> dict:
    raw = _header(headers, "x-payment-required")
    return json.loads(base64.b64decode(raw))["accepts"][0]


def _header(headers: dict, name: str) -> str:
    for key, value in headers.items():
        if key.lower() == name:
            return value
    return ""


class MerchantTest(unittest.TestCase):
    def setUp(self) -> None:
        self.chain = FakeChain()
        self.merchant = Tab402Merchant(TAB, chain=self.chain)
        self.merchant.price("/quote", "0.001")
        self.server = Server(self.merchant)
        self.addCleanup(self.server.close)
        self.buyer = Buyer()

    def challenge(self, path: str = "/quote") -> dict:
        status, headers, body = get(self.server.base + path)
        self.assertEqual(status, 402, body)
        return _terms(headers)

    def pay(self, terms: dict, **kwargs) -> tuple[int, dict, dict]:
        return get(self.server.base + terms["resource"], {"X-PAYMENT": self.buyer.payment(terms, **kwargs)})

    # -- the challenge ---------------------------------------------------
    def test_challenge_carries_everything_a_buyer_needs(self):
        status, headers, body = get(self.server.base + "/quote")
        self.assertEqual(status, 402)
        self.assertEqual(body["error"], "payment required")
        terms = _terms(headers)
        self.assertEqual(terms["maxAmountRequired"], str(PRICE))
        self.assertEqual(terms["payTo"], PAYEE)
        self.assertEqual(terms["tab"], TAB)
        self.assertEqual(terms["chainId"], CHAIN_ID)
        self.assertEqual(terms["network"], "qday-aevum-44005")
        self.assertEqual(terms["memo"], "0x" + tab402.resource_memo("/quote").hex())
        self.assertEqual(len(terms["orderId"]), 66)
        self.assertEqual(terms["feeBps"], 300)
        self.assertEqual(terms["merchantReceives"], str(PRICE - PRICE * 300 // 10_000))
        self.assertLessEqual(terms["deadline"] - int(time.time()), 300)
        self.assertIn("Charge", terms["eip712"]["types"])

    def test_every_challenge_issues_a_fresh_order_id(self):
        first, second = self.challenge(), self.challenge()
        self.assertNotEqual(first["orderId"], second["orderId"])

    # -- the happy path --------------------------------------------------
    def test_a_signed_charge_settles_and_delivers(self):
        terms = self.challenge()
        status, headers, body = self.pay(terms)
        self.assertEqual(status, 200, body)
        self.assertEqual(body["pair"], "TUSD8/USDT")
        self.assertEqual(body["receipt"]["txHash"][:2], "0x")
        self.assertEqual(body["receipt"]["merchantNet"], str(PRICE - 30))
        self.assertEqual(len(self.chain.settlements), 1)
        self.assertEqual(self.chain.settlements[0]["amount"], PRICE)
        receipt = json.loads(base64.b64decode(_header(headers, "x-payment-response")))
        self.assertEqual(receipt["orderId"], terms["orderId"])

    def test_the_real_sdk_client_pays_the_middleware(self):
        client = Tab402Client(SESSION_KEY, TAB, session_id=5, chain_id=CHAIN_ID,
                              max_price=PRICE, preflight=False)
        payment = client.pay(self.server.base + "/quote")
        self.assertEqual(payment.body["pair"], "TUSD8/USDT")
        self.assertEqual(payment.receipt.tx_hash[:2], "0x")
        self.assertEqual(len(self.chain.settlements), 1)
        self.assertIn("200 → paid body delivered", payment.steps[-1])

    # -- the merchant's own terms ----------------------------------------
    def test_an_amount_below_the_catalogue_price_is_refused(self):
        terms = self.challenge()
        status, _, body = self.pay(terms, amount=PRICE - 1)
        self.assertEqual(status, 402)
        self.assertEqual(body["error"], "wrong amount")
        self.assertEqual(self.chain.settlements, [])

    def test_a_payment_to_another_payee_is_refused(self):
        terms = self.challenge()
        terms["payTo"] = Account.create().address
        status, _, body = self.pay(terms)
        self.assertEqual(status, 402)
        self.assertEqual(body["error"], "wrong payee")
        self.assertEqual(self.chain.settlements, [])

    def test_a_memo_for_another_resource_is_refused(self):
        terms = self.challenge()
        status, _, body = self.pay(terms, memo=tab402.resource_memo("/other"))
        self.assertEqual(status, 402)
        self.assertEqual(body["error"], "memo does not match")

    def test_an_order_id_the_merchant_never_issued_is_refused(self):
        terms = self.challenge()
        status, _, body = self.pay(terms, order_id="0x" + secrets.token_bytes(32).hex())
        self.assertEqual(status, 402)
        self.assertEqual(body["error"], "quote not usable")
        self.assertIn("not issued", body["detail"])
        self.assertEqual(self.chain.settlements, [])

    def test_an_order_quoted_for_another_path_is_refused(self):
        self.merchant.price("/other", "0.001")
        terms = self.challenge("/other")
        status, _, body = get(self.server.base + "/quote", {"X-PAYMENT": self.buyer.payment(terms)})
        self.assertEqual(status, 402)
        self.assertEqual(body["error"], "memo does not match")

    def test_a_signature_from_another_key_is_refused(self):
        terms = self.challenge()
        status, _, body = self.pay(terms, key=OTHER_KEY)
        self.assertEqual(status, 402)
        self.assertEqual(body["error"], "bad signature")
        self.assertEqual(self.chain.settlements, [])

    def test_a_session_the_chain_does_not_know_is_refused(self):
        self.buyer.session_id = 99
        terms = self.challenge()
        status, _, body = self.pay(terms)
        self.assertEqual(status, 503)
        self.assertEqual(body["error"], "cannot read the session")

    # -- the contract's policy -------------------------------------------
    def test_the_contracts_refusal_is_passed_through_naming_the_session(self):
        self.chain.preview_answer = (4, 7)
        terms = self.challenge()
        status, _, body = self.pay(terms)
        self.assertEqual(status, 402)
        self.assertEqual(body["error"], "policy refused the charge")
        self.assertIn("session 7", body["detail"])
        self.assertIn("PerChargeCapExceeded", body["detail"])
        self.assertEqual(self.chain.settlements, [])

    def test_the_client_does_not_sign_a_charge_the_contract_would_refuse(self):
        seen = []
        original = tab402.quote

        def fake_quote(tab, sid, payee, amount, memo=None):
            seen.append(amount)
            return {"code": 4, "failing": 7, "reason": "amount above the per-charge cap",
                    "gross": amount, "fee": 0, "merchantNet": amount,
                    "published": 0, "priceListEnforced": False}
        tab402.quote = fake_quote
        self.addCleanup(lambda: setattr(tab402, "quote", original))
        client = Tab402Client(SESSION_KEY, TAB, session_id=5, chain_id=CHAIN_ID, max_price=PRICE)
        with self.assertRaises(Exception) as ctx:
            client.pay(self.server.base + "/quote")
        self.assertIn("per-charge cap", str(ctx.exception))
        self.assertEqual(self.chain.settlements, [])

    # -- one order, one payment ------------------------------------------
    def test_a_second_payment_with_the_same_order_settles_once(self):
        terms = self.challenge()
        self.assertEqual(self.pay(terms)[0], 200)
        status, _, body = self.pay(terms)
        self.assertEqual(status, 402)
        self.assertIn("already settled", body["error"])
        self.assertEqual(len(self.chain.settlements), 1)

    def test_two_concurrent_payments_of_one_order_settle_once(self):
        self.chain.settle_delay = 0.2
        terms = self.challenge()
        header = self.buyer.payment(terms)
        results: list[int] = []

        def attempt() -> None:
            results.append(get(self.server.base + terms["resource"], {"X-PAYMENT": header})[0])

        threads = [threading.Thread(target=attempt) for _ in range(3)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(results.count(200), 1, results)
        self.assertEqual(len(self.chain.settlements), 1)

    # -- the lost response ----------------------------------------------
    def test_a_settled_body_can_be_re_downloaded_with_a_fresh_key_proof(self):
        client = Tab402Client(SESSION_KEY, TAB, session_id=5, chain_id=CHAIN_ID,
                              max_price=PRICE, preflight=False)
        first = client.pay(self.server.base + "/quote")
        order_id = first.receipt.order_id
        recovered = client.recover(self.server.base + "/quote", order_id)
        self.assertEqual(recovered.body["pair"], "TUSD8/USDT")
        self.assertEqual(len(self.chain.settlements), 1)  # no second payment

    def test_a_re_download_without_a_key_proof_is_refused(self):
        terms = self.challenge()
        self.pay(terms)
        status, headers, body = get(self.server.base + "/quote", {"X-PAYMENT-REFETCH": _b64(
            {"sessionId": 5, "orderId": terms["orderId"], "issuedAt": int(time.time()),
             "signature": "0x" + "00" * 65})})
        self.assertEqual(status, 403)
        self.assertIn("does not convince", body["error"])
        self.assertTrue(_header(headers, "x-payment-required"))

    def test_another_session_cannot_re_download_the_body(self):
        terms = self.challenge()
        self.pay(terms)
        self.chain.sessions[6] = Account.from_key(OTHER_KEY).address
        other = Buyer(key=OTHER_KEY, session_id=6)
        order = bytes.fromhex(terms["orderId"].removeprefix("0x"))
        proof = tab402.sign_refetch(OTHER_KEY, TAB, CHAIN_ID, 6, order)
        status, _, body = get(self.server.base + "/quote", {"X-PAYMENT-REFETCH": _b64(proof)})
        self.assertEqual(status, 403)
        self.assertIn("another session", body["error"])

    def test_a_stale_re_download_proof_is_refused(self):
        terms = self.challenge()
        self.pay(terms)
        order = bytes.fromhex(terms["orderId"].removeprefix("0x"))
        proof = tab402.sign_refetch(SESSION_KEY, TAB, CHAIN_ID, 5, order, issued_at=int(time.time()) - 900)
        status, _, body = get(self.server.base + "/quote", {"X-PAYMENT-REFETCH": _b64(proof)})
        self.assertEqual(status, 403)
        self.assertIn("does not convince", body["error"])


    def test_another_session_cannot_read_a_settled_body_through_x_payment(self):
        """The order id is public; the body must not be. A second session signing the same order
        gets 403, not the paying session's answer."""
        terms = self.challenge()
        self.assertEqual(self.pay(terms)[0], 200)
        self.chain.sessions[6] = Account.from_key(OTHER_KEY).address
        other = Buyer(key=OTHER_KEY, session_id=6)
        order = bytes.fromhex(terms["orderId"][2:])
        proof = tab402.sign_refetch(OTHER_KEY, TAB, CHAIN_ID, 6, order)
        status, _, body = get(self.server.base + "/quote",
                              {"X-PAYMENT": other.payment(terms), "X-PAYMENT-REFETCH": _b64(proof)})
        self.assertEqual(status, 403)
        self.assertIn("another session", body["error"])
        self.assertEqual(len(self.chain.settlements), 1)

    def test_a_non_json_body_is_paid_for_and_keeps_its_content_type(self):
        calls = {"n": 0}

        def text(environ, start_response):
            calls["n"] += 1
            body = b"col_a,col_b\n1,2\n"
            start_response("200 OK", [("content-type", "text/csv; charset=utf-8"),
                                      ("content-length", str(len(body)))])
            return [body]

        server = Server(self.merchant, app=text)
        self.addCleanup(server.close)

        def raw(headers: dict) -> tuple[int, dict, bytes]:
            req = urllib.request.Request(server.base + "/quote", headers={
                "user-agent": "tab402-test/1.0", **headers})
            try:
                with urllib.request.urlopen(req, timeout=10) as resp:
                    return resp.status, dict(resp.headers), resp.read()
            except urllib.error.HTTPError as exc:
                return exc.code, dict(exc.headers), exc.read()

        status, headers, _ = raw({})
        terms = _terms(headers)
        status, headers, body = raw({"X-PAYMENT": self.buyer.payment(terms)})
        self.assertEqual(status, 200)
        self.assertEqual(body, b"col_a,col_b\n1,2\n")
        self.assertIn("text/csv", _header(headers, "content-type"))
        self.assertTrue(_header(headers, "x-payment-response"))

        # no body was cached, so the re-download re-runs the handler — and does not charge again
        order = bytes.fromhex(terms["orderId"][2:])
        proof = tab402.sign_refetch(SESSION_KEY, TAB, CHAIN_ID, 5, order)
        status, headers, body = raw({"X-PAYMENT-REFETCH": _b64(proof)})
        self.assertEqual(status, 200)
        self.assertEqual(calls["n"], 2)
        self.assertEqual(len(self.chain.settlements), 1)

    def test_a_re_download_cannot_unlock_another_route(self):
        """A paid order is bound to its resource: the chain record alone must not unlock a second."""
        self.merchant.price("/other", "0.002")
        terms = self.challenge()
        self.pay(terms)
        self.merchant.store._entries[terms["orderId"].lower()].body = None   # cache lost
        order = bytes.fromhex(terms["orderId"][2:])
        proof = tab402.sign_refetch(SESSION_KEY, TAB, CHAIN_ID, 5, order)
        status, _, body = get(self.server.base + "/other", {"X-PAYMENT-REFETCH": _b64(proof)})
        self.assertEqual(status, 403)
        self.assertIn("another resource", body["error"])

    def test_a_re_download_cannot_unlock_a_second_route_at_the_same_price(self):
        """The dangerous case is not a cheaper route: it is one that costs exactly the same.

        Before the memo binding, the chain record was matched by amount alone, so a merchant with
        two routes at one price handed the second one's data to whoever paid for the first. The
        order's `Charged` memo is `keccak256(path)`, so the binding survives even with no cache.
        """
        self.merchant.price("/same-price", "0.001")     # exactly what /quote costs
        terms = self.challenge()
        self.pay(terms)
        self.merchant.store._entries.clear()             # a restart: no order record at all
        order = bytes.fromhex(terms["orderId"][2:])
        proof = tab402.sign_refetch(SESSION_KEY, TAB, CHAIN_ID, 5, order)
        status, _, body = get(self.server.base + "/same-price", {"X-PAYMENT-REFETCH": _b64(proof)})
        self.assertEqual(status, 403)
        self.assertIn("another resource", body["error"])
        # …and the resource that was actually paid for still recovers, no second charge
        status, headers, body = get(self.server.base + "/quote", {"X-PAYMENT-REFETCH": _b64(proof)})
        self.assertEqual(status, 200)
        self.assertEqual(body["pair"], "TUSD8/USDT")
        self.assertEqual(len(self.chain.settlements), 1)

    def test_a_re_download_without_a_memo_or_a_record_is_refused(self):
        """An adapter that cannot read logs gives no proof of the resource: refuse, do not guess."""
        terms = self.challenge()
        self.pay(terms)
        self.merchant.store._entries.clear()
        key = (5, bytes.fromhex(terms["orderId"][2:]))
        self.chain.receipts[key].pop("memo")
        proof = tab402.sign_refetch(SESSION_KEY, TAB, CHAIN_ID, 5, bytes.fromhex(terms["orderId"][2:]))
        status, _, body = get(self.server.base + "/quote", {"X-PAYMENT-REFETCH": _b64(proof)})
        self.assertEqual(status, 403)
        self.assertIn("cannot prove which resource", body["error"])
        self.assertEqual(len(self.chain.settlements), 1)

    def test_duplicate_response_headers_and_write_are_preserved(self):
        def two_cookies(environ, start_response):
            write = start_response("200 OK", [("content-type", "application/json"),
                                              ("content-length", "13"),
                                              ("set-cookie", "a=1; Path=/"),
                                              ("set-cookie", "b=2; Path=/")])
            write(b'{"ok": 1}')
            return []

        server = Server(self.merchant, app=two_cookies)
        self.addCleanup(server.close)
        status, headers, _ = get(server.base + "/quote")
        self.assertEqual(status, 402)
        terms = _terms(headers)
        req = urllib.request.Request(server.base + "/quote", headers={
            "user-agent": "tab402-test/1.0", "X-PAYMENT": self.buyer.payment(terms)})
        with urllib.request.urlopen(req, timeout=10) as resp:
            cookies = resp.headers.get_all("set-cookie") or []
            body = json.loads(resp.read())
        self.assertEqual(body["ok"], 1)
        self.assertIn("receipt", body)
        self.assertEqual(cookies, ["a=1; Path=/", "b=2; Path=/"])

    def test_write_and_yields_keep_the_order_the_application_sent_them(self):
        """PEP 3333: `write()` output goes out where it was written, not before every yielded chunk.

        A handler that flushes a first field with `write()` and streams the rest would otherwise
        hand the buyer a body with its pieces in the wrong order — a corrupt paid answer that no
        header could warn about.
        """
        def interleaved(environ, start_response):
            write = start_response("200 OK", [("content-type", "application/json")])

            def generate():
                yield b'{"a": '
                write(b"1")
                yield b', "b": 2}'

            return generate()

        server = Server(self.merchant, app=interleaved)
        self.addCleanup(server.close)
        status, headers, _ = get(server.base + "/quote")
        self.assertEqual(status, 402)
        terms = _terms(headers)
        req = urllib.request.Request(server.base + "/quote", headers={
            "user-agent": "tab402-test/1.0", "X-PAYMENT": self.buyer.payment(terms)})
        with urllib.request.urlopen(req, timeout=10) as resp:
            body = json.loads(resp.read())
        self.assertEqual(body["a"], 1)
        self.assertEqual(body["b"], 2)

    def test_a_handler_header_never_becomes_a_duplicate_of_the_middlewares_own(self):
        """One header name, one value — except `set-cookie`, which is legitimately a list.

        The middleware adds `content-length`, `content-type` and `cache-control`. A handler that
        also sets `cache-control` must not leave two of them in the response: a strict client (and
        any cache in between) treats a duplicated single-valued header as a protocol error.
        """
        def chatty(environ, start_response):
            body = json.dumps({"ok": 1}).encode()
            start_response("200 OK", [("content-type", "application/json"),
                                      ("cache-control", "public, max-age=600"),
                                      ("content-length", str(len(body)))])
            return [body]

        server = Server(self.merchant, app=chatty)
        self.addCleanup(server.close)
        status, headers, _ = get(server.base + "/quote")
        terms = _terms(headers)
        req = urllib.request.Request(server.base + "/quote", headers={
            "user-agent": "tab402-test/1.0", "X-PAYMENT": self.buyer.payment(terms)})
        with urllib.request.urlopen(req, timeout=10) as resp:
            self.assertEqual(len(resp.headers.get_all("content-type") or []), 1)
            self.assertEqual(len(resp.headers.get_all("content-length") or []), 1)
            self.assertEqual(resp.headers.get_all("cache-control"), ["no-store"])

    def test_an_unknown_settlement_outcome_keeps_the_order_reserved(self):
        self.chain.settle_raises = True
        terms = self.challenge()
        header = self.buyer.payment(terms)
        status, _, body = get(self.server.base + terms["resource"], {"X-PAYMENT": header})
        self.assertEqual(status, 502)
        self.assertEqual(body["error"], "settlement state unknown")
        self.assertIn("recover", body["detail"])
        # the same order is not settled twice by a retry
        status, _, body = get(self.server.base + terms["resource"], {"X-PAYMENT": header})
        self.assertEqual(status, 402)
        self.assertIn("already being settled", body["detail"])

    def test_a_handler_error_page_is_not_delivered_as_the_paid_answer(self):
        def broken(environ, start_response):
            body = b"<h1>500</h1>"
            start_response("500 Internal Server Error", [("content-type", "text/html")])
            return [body]

        server = Server(self.merchant, app=broken)
        self.addCleanup(server.close)
        terms = self.challenge()
        status, _, body = get(server.base + terms["resource"], {"X-PAYMENT": self.buyer.payment(terms)})
        self.assertEqual(status, 200)
        self.assertIn("dataUnavailable", body)
        self.assertIsNone(body["data"])

    # -- deployment behaviour -------------------------------------------
    def test_unpriced_paths_pass_straight_through(self):
        status, _, body = get(self.server.base + "/free")
        self.assertEqual(status, 200)
        self.assertEqual(body["path"], "/free")

    def test_a_handler_failure_after_settlement_still_returns_the_receipt(self):
        def broken(environ, start_response):
            raise RuntimeError("data source down")
        server = Server(self.merchant, app=broken)
        self.addCleanup(server.close)
        terms = self.challenge()
        status, _, body = get(server.base + terms["resource"], {"X-PAYMENT": self.buyer.payment(terms)})
        self.assertEqual(status, 200)
        self.assertIsNone(body["data"])
        self.assertIn("data source down", body["dataUnavailable"])
        self.assertEqual(len(self.chain.settlements), 1)

    def test_a_body_lost_after_settlement_is_rebuilt_from_chain(self):
        """The handler fails once; the chain says the order was paid; a re-download re-runs it."""
        calls = {"n": 0}

        def flaky(environ, start_response):
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("data source down")
            body = json.dumps({"pair": "TUSD8/USDT", "path": environ.get("PATH_INFO")}).encode()
            start_response("200 OK", [("content-type", "application/json"),
                                      ("content-length", str(len(body)))])
            return [body]

        server = Server(self.merchant, app=flaky)
        self.addCleanup(server.close)
        client = Tab402Client(SESSION_KEY, TAB, session_id=5, chain_id=CHAIN_ID,
                              max_price=PRICE, preflight=False)
        with self.assertRaises(DeliveryIncomplete) as ctx:
            client.pay(server.base + "/quote")
        self.assertEqual(len(self.chain.settlements), 1)
        recovered = client.recover(server.base + "/quote", ctx.exception.order_id)
        self.assertEqual(recovered.body["pair"], "TUSD8/USDT")
        self.assertEqual(len(self.chain.settlements), 1)      # still one payment
        self.assertTrue(recovered.body["receipt"].get("rebuiltFromChain"))

    def test_a_re_download_of_an_order_paid_to_another_merchant_is_refused(self):
        terms = self.challenge()
        self.pay(terms)
        order_hex = terms["orderId"].lower()
        self.merchant.store._entries[order_hex].body = None          # the cache lost the body
        self.chain.receipts[(5, bytes.fromhex(terms["orderId"][2:]))]["payee"] = Account.create().address
        order = bytes.fromhex(terms["orderId"][2:])
        proof = tab402.sign_refetch(SESSION_KEY, TAB, CHAIN_ID, 5, order)
        status, _, body = get(self.server.base + "/quote", {"X-PAYMENT-REFETCH": _b64(proof)})
        self.assertEqual(status, 403)
        self.assertIn("another merchant", body["error"])

    def test_the_client_treats_a_post_charge_handler_failure_as_incomplete(self):
        def broken(environ, start_response):
            raise RuntimeError("data source down")
        server = Server(self.merchant, app=broken)
        self.addCleanup(server.close)
        client = Tab402Client(SESSION_KEY, TAB, session_id=5, chain_id=CHAIN_ID,
                              max_price=PRICE, preflight=False)
        with self.assertRaises(DeliveryIncomplete) as ctx:
            client.pay(server.base + "/quote")
        self.assertIn("data source down", str(ctx.exception))

    # -- helpers ---------------------------------------------------------
    def test_prices_and_quote_helpers(self):
        self.assertEqual(self.merchant.prices(), {"/quote": "0.001"})
        q = self.merchant.quote("/quote", 5)
        self.assertTrue(q["allowed"])
        self.chain.preview_answer = (6, 2)
        self.assertFalse(self.merchant.quote("/quote", 5)["allowed"])

    def test_store_expiry_refuses_the_quote(self):
        store = QuoteStore()
        order = store.issue("/quote", PRICE, ttl=-1)
        ok, why = store.check(order, "/quote", PRICE)
        self.assertFalse(ok)
        self.assertEqual(why, "quote expired")

    def test_a_settlement_revert_is_not_a_delivery(self):
        self.chain.settle_reverts = True
        terms = self.challenge()
        status, _, body = self.pay(terms)
        self.assertEqual(status, 402)
        self.assertEqual(body["error"], "settlement reverted on chain")


class MenuTest(unittest.TestCase):
    """A merchant whose price is not the one published on chain must not sell that route.

    With the tab's price list enforced the contract would refuse the settlement, so taking the
    order first would be taking money the merchant cannot keep. The gate answers 503 instead, and
    the challenge it does issue carries the chain's own numbers.
    """

    def setUp(self):
        self.chain = FakeChain()
        self.merchant = Tab402Merchant(tab=TAB, chain=self.chain)
        self.merchant.price("/quote", "0.001")

    def test_an_unpublished_route_is_not_sold(self):
        self.chain.enforced = True
        answer = self.merchant.gate("/quote", {})
        self.assertEqual(answer.status, 503)
        self.assertIn("not the one published on chain", answer.body["error"])
        self.assertEqual(answer.body["chainPrice"], "not published")
        self.assertEqual(self.chain.settlements, [])

    def test_a_stale_price_is_not_sold_either(self):
        self.chain.enforced = True
        self.chain.published["/quote"] = PRICE * 3
        answer = self.merchant.gate("/quote", {})
        self.assertEqual(answer.status, 503)
        self.assertEqual(answer.body["chainPrice"], tab402.fmt(PRICE * 3))
        self.assertEqual(answer.body["merchantPrice"], tab402.fmt(PRICE))

    def test_a_published_price_issues_a_challenge_that_names_its_source(self):
        self.chain.enforced = True
        self.chain.published["/quote"] = PRICE
        answer = self.merchant.gate("/quote", {})
        self.assertEqual(answer.status, 402)
        accept = answer.body["accepts"][0]
        self.assertTrue(accept["priceEnforcedOnChain"])
        self.assertEqual(accept["priceSource"], "chain:priceOf")
        self.assertEqual(accept["maxAmountRequired"], str(PRICE))

    def test_an_unenforced_tab_keeps_the_old_behaviour(self):
        self.chain.enforced = False
        self.chain.published["/quote"] = 999
        answer = self.merchant.gate("/quote", {})
        self.assertEqual(answer.status, 402)
        self.assertFalse(answer.body["accepts"][0]["priceEnforcedOnChain"])

    def test_the_published_price_helper_reads_this_payees_price(self):
        self.chain.published = {"/quote": PRICE}
        self.assertEqual(self.merchant.chain.published_price("/quote")["amount"], PRICE)
        self.assertFalse(self.merchant.chain.published_price("/other")["active"])
        # a 32-byte key resolves to the same entry, because that is what a charge carries
        key = "0x" + tab402.resource_memo("/quote").hex()
        self.assertEqual(self.merchant.chain.published_price(key)["amount"], PRICE)



if __name__ == "__main__":
    unittest.main(verbosity=2)
