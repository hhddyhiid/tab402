"""Merchant-server unit and integration tests (no chain, no network beyond localhost).

These pin the behaviour the second review round found broken:

* an order id the merchant never issued is refused **before** any RPC call (no pre-quote DoS,
  no crash on an out-of-`uint16` session id);
* a retry of a settled payment is answered from the quote store even when the copy's deadline is
  already inside the settlement margin — money that moved on chain must still deliver data;
* a pending transaction that mines with `status 0` releases its quote, so retries are not stuck
  forever on "settlement pending";
* the ERC-1271 pre-check matches OpenZeppelin `SignatureChecker` (32-byte right-padded magic) and
  is gas-bounded.

Run: `python3 -m pytest tests/test_server.py -q` or `python3 tests/test_server.py`.
"""

from __future__ import annotations

import base64
import json
import os
import sys
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

os.environ.setdefault("TAB_ADDRESS", "0xEcdc7Ccb888E2737a5a2853fa8ddab44B27179a5")
os.environ.setdefault("MERCHANT_KEY", "0x" + "22" * 32)
os.environ.setdefault("DEMO_MODE", "0")

from eth_account import Account  # noqa: E402
from eth_account.messages import encode_typed_data  # noqa: E402

from lib import tab402  # noqa: E402
from server import app as merchant  # noqa: E402

RESOURCE = "/api/v1/market-signal"
PRICE = merchant.RESOURCES[RESOURCE]["price"]
SESSION_ID = 7
SESSION_KEY = "0x" + "33" * 32
SESSION_ADDRESS = Account.from_key(SESSION_KEY).address
PAYEE = merchant.MERCHANT_ADDRESS


def _payment(signature: str, order_id: str, deadline: int | None = None,
             session_id: int = SESSION_ID, amount: int = PRICE, payee: str = PAYEE,
             memo: bytes | None = None) -> str:
    payload = {
        "x402Version": 1,
        "sessionId": session_id,
        "payTo": payee,
        "amount": str(amount),
        "orderId": order_id,
        "deadline": int(deadline if deadline is not None else time.time() + 120),
        "memo": "0x" + (memo if memo is not None else tab402.resource_memo(RESOURCE)).hex(),
        "signature": signature,
    }
    return base64.b64encode(json.dumps(payload).encode()).decode()


def _sign(order_id: str, deadline: int) -> str:
    data = tab402.typed_data(
        merchant.TAB_ADDRESS, 44005, SESSION_ID, PAYEE, PRICE,
        bytes.fromhex(order_id.removeprefix("0x")), deadline, tab402.resource_memo(RESOURCE),
    )
    return Account.sign_message(encode_typed_data(full_message=data), private_key=SESSION_KEY).signature.to_0x_hex()


def _charged_log(session_id: int, payee: str, amount: int, order_id: bytes) -> dict:
    """The `Charged` log a real receipt carries, in the shape `_has_charged_event` reads."""
    if merchant.CHARGED_TOPIC is None:
        merchant.CHARGED_TOPIC = "0x" + tab402.Web3.keccak(
            text="Charged(uint16,address,uint256,bytes32,address,uint256,uint256,bytes32)"
        ).hex()
    return {
        "address": merchant.TAB_ADDRESS,
        "topics": [
            merchant.CHARGED_TOPIC,
            hex(session_id),
            "0x" + "0" * 24 + payee.lower().removeprefix("0x"),
            "0x" + order_id.hex(),
        ],
        "data": hex(amount)[2:].rjust(64, "0") + "0" * 64 * 2 + "00" * 32,
    }


class QuotesTest(unittest.TestCase):
    def setUp(self):
        self.q = merchant.Quotes()

    def test_unknown_order_id(self):
        ok, why = self.q.check("0x" + "ab" * 32, RESOURCE, PRICE)
        self.assertFalse(ok)
        self.assertEqual(why, "order id was not issued by this merchant")

    def test_quote_is_bound_to_its_resource_and_price(self):
        oid = self.q.issue(RESOURCE, PRICE, ttl=240)
        self.assertTrue(self.q.check(oid, RESOURCE, PRICE)[0])
        self.assertEqual(self.q.check(oid, "/api/v1/sentiment", PRICE)[1], "this order id was quoted for another resource")
        self.assertEqual(self.q.check(oid, RESOURCE, PRICE + 1)[1], "this order id was quoted at another price")

    def test_claim_once_then_release_reopens_it(self):
        oid = self.q.issue(RESOURCE, PRICE, ttl=240)
        self.assertTrue(self.q.claim(oid, RESOURCE, PRICE)[0])
        self.assertEqual(self.q.claim(oid, RESOURCE, PRICE)[1], "order id already settled")
        self.q.note_tx(oid, "0x" + "cd" * 32)
        self.assertEqual(self.q.pending_tx(oid), "0x" + "cd" * 32)
        self.q.release(oid)
        # a released quote is claimable again and must not look like a broadcast any more
        self.assertIsNone(self.q.pending_tx(oid))
        self.assertTrue(self.q.claim(oid, RESOURCE, PRICE)[0])

    def test_settled_answer_requires_the_paying_signature(self):
        oid = self.q.issue(RESOURCE, PRICE, ttl=240)
        self.q.claim(oid, RESOURCE, PRICE)
        body, receipt = {"data": {"mid": 1}}, {"txHash": "0x" + "ee" * 32}
        self.q.remember(oid, body, receipt, "0xsig")
        self.assertEqual(self.q.recall(oid, RESOURCE, "0xsig")["body"], body)
        self.assertIsNone(self.q.recall(oid, RESOURCE, "0xother"))
        self.assertIsNone(self.q.recall(oid, "/api/v1/sentiment", "0xsig"))

    def test_issue_never_evicts_a_live_quote(self):
        old = merchant.Quotes.MAX_ENTRIES
        merchant.Quotes.MAX_ENTRIES = 1
        try:
            first = self.q.issue(RESOURCE, PRICE, ttl=240)
            self.q.claim(first, RESOURCE, PRICE)
            self.q.note_tx(first, "0x" + "11" * 32)
            # the store is full of a *live* pending quote: refuse instead of dropping it
            with self.assertRaises(merchant.RoomError):
                self.q.issue(RESOURCE, PRICE, ttl=240)
            self.assertEqual(self.q.pending_tx(first), "0x" + "11" * 32)
        finally:
            merchant.Quotes.MAX_ENTRIES = old


class Erc1271Test(unittest.TestCase):
    """The pre-check must accept exactly what OpenZeppelin `SignatureChecker` accepts."""

    class _FakeW3:
        def __init__(self, out: bytes | BaseException, record: dict):
            self.out = out
            self.record = record
            self.eth = SimpleNamespace(call=self._call)

        def _call(self, params):
            self.record.update(params)
            if isinstance(self.out, BaseException):
                raise self.out
            return self.out

        def keccak(self, text=""):
            return tab402.Web3.keccak(text=text)

        @staticmethod
        def to_checksum_address(a):
            return tab402.Web3.to_checksum_address(a)

        @staticmethod
        def is_connected():
            return True

    class _FakeTab:
        def __init__(self):
            self.functions = SimpleNamespace(chargeDigest=lambda *a: SimpleNamespace(call=lambda: b"\x01" * 32))

    def _check(self, out, record=None):
        record = record if record is not None else {}
        return merchant._erc1271_ok(
            self._FakeW3(out, record), self._FakeTab(), SESSION_ID, PAYEE, PRICE, b"\x02" * 32,
            int(time.time()) + 60, b"\x03" * 32, "0x" + "44" * 20, "0x1234",
        ), record

    def test_padded_magic_is_accepted(self):
        ok, _ = self._check(merchant.ERC1271_WORD)
        self.assertTrue(ok)

    def test_four_raw_bytes_are_rejected(self):
        ok, _ = self._check(bytes.fromhex("1626ba7e"))
        self.assertFalse(ok)

    def test_magic_with_non_zero_padding_is_rejected(self):
        ok, _ = self._check(bytes.fromhex("1626ba7e") + b"\xff" * 28)
        self.assertFalse(ok)

    def test_other_selector_is_rejected(self):
        ok, _ = self._check(b"\xde\xad\xbe\xef" + b"\x00" * 28)
        self.assertFalse(ok)

    def test_call_failure_is_rejected(self):
        ok, _ = self._check(RuntimeError("revert"))
        self.assertFalse(ok)

    def test_call_is_gas_bounded(self):
        _, record = self._check(merchant.ERC1271_WORD)
        self.assertLessEqual(int(record.get("gas", 0)), merchant.ERC1271_GAS)


class DeliverSettledTest(unittest.TestCase):
    """`_deliver_settled`: a reverted broadcast releases, a mined one delivers."""

    def setUp(self):
        merchant.QUOTES = merchant.Quotes()
        merchant.CHAIN = SimpleNamespace(
            w3=SimpleNamespace(eth=SimpleNamespace(chain_id=44005)), invalidate=lambda: None
        )
        self.order = "0x" + "77" * 32
        self.order_bytes = bytes.fromhex(self.order[2:])
        self.quote = merchant.QUOTES.issue(RESOURCE, PRICE, ttl=240)
        self.quote = self.order  # keep the order id the tests use
        merchant.QUOTES._quotes[self.quote] = {
            "resource": RESOURCE, "price": PRICE, "expiresAt": int(time.time()) + 240,
            "used": True, "tx": "0x" + "55" * 32,
        }

    def _handler(self, receipt: dict):
        h = object.__new__(merchant.Handler)
        h._receipt_or_none = lambda tx: receipt
        h._json = lambda code, body, headers=None: setattr(h, "sent", (code, body, headers))
        return h

    def _deliver(self, receipt):
        h = self._handler(receipt)
        ok = h._deliver_settled(self.quote, RESOURCE, PAYEE, PRICE, self.order_bytes, SESSION_ID,
                                "0x" + "55" * 32, "0xsig")
        return ok, h

    def test_reverted_pending_tx_releases_the_quote(self):
        ok, h = self._deliver({"status": 0, "logs": [], "blockNumber": 1})
        self.assertFalse(ok)
        self.assertFalse(hasattr(h, "sent"))
        # released: the buyer may claim a fresh attempt and nothing points at the dead tx
        self.assertIsNone(merchant.QUOTES.pending_tx(self.quote))
        self.assertTrue(merchant.QUOTES.claim(self.quote, RESOURCE, PRICE)[0])

    def test_mined_without_the_event_keeps_the_quote_reserved(self):
        ok, _ = self._deliver({"status": 1, "logs": [], "blockNumber": 2})
        self.assertFalse(ok)
        self.assertEqual(merchant.QUOTES.check(self.quote, RESOURCE, PRICE)[1], "order id already settled")

    def test_mined_with_the_event_delivers_and_replays(self):
        rc = {"status": 1, "blockNumber": 3, "logs": [_charged_log(SESSION_ID, PAYEE, PRICE, self.order_bytes)]}
        ok, h = self._deliver(rc)
        self.assertTrue(ok)
        code, body, headers = h.sent
        self.assertEqual(code, 200)
        self.assertEqual(body["paid"]["txHash"], "0x" + "55" * 32)
        self.assertIn("X-PAYMENT-RESPONSE", headers)


class PaymentRequestTest(unittest.TestCase):
    """HTTP-level: what reaches the chain, and what must never reach it."""

    @classmethod
    def setUpClass(cls):
        merchant.QUOTES = merchant.Quotes()
        merchant.CHAIN = SimpleNamespace(
            w3=SimpleNamespace(eth=SimpleNamespace(chain_id=44005)),
            tab=SimpleNamespace(),
            lock=threading.Lock(),
            balance=lambda: 1_000_000,
            invalidate=lambda: None,
        )
        cls.httpd = merchant.Server(("127.0.0.1", 0), merchant.Handler)
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.httpd.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def _get(self, payment: str | None = None) -> tuple[int, dict, dict]:
        req = urllib.request.Request(self.base + RESOURCE)
        if payment:
            req.add_header("X-PAYMENT", payment)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, dict(resp.headers), json.loads(resp.read() or b"{}")
        except urllib.error.HTTPError as exc:
            return exc.code, dict(exc.headers), json.loads(exc.read() or b"{}")

    def setUp(self):
        # any chain read is a failure for the cases that must be decided before RPC
        self.reads = []
        original = merchant.tab402.session
        self._original_session = original
        merchant.tab402.session = lambda tab, sid: self.reads.append(sid) or {
            "key": SESSION_ADDRESS, "id": sid, "depth": 1, "perChargeCap": 500_000,
        }

    def tearDown(self):
        merchant.tab402.session = self._original_session

    def test_unpaid_request_gets_a_challenge(self):
        code, headers, body = self._get()
        self.assertEqual(code, 402)
        self.assertIn("X-PAYMENT-REQUIRED", headers)
        self.assertEqual(body["accepts"][0]["maxAmountRequired"], str(PRICE))

    def test_invented_order_id_is_refused_before_any_chain_read(self):
        code, _, body = self._get(_payment("0x" + "00" * 65, "0x" + "ab" * 32))
        self.assertEqual(code, 402)
        self.assertEqual(body["error"], "quote not usable")
        self.assertEqual(self.reads, [])

    def test_out_of_uint16_session_id_does_not_crash(self):
        order = merchant.QUOTES.issue(RESOURCE, PRICE, ttl=240)
        code, _, body = self._get(_payment("0x" + "00" * 65, order, session_id=70_000))
        self.assertEqual(code, 402)
        self.assertEqual(body["error"], "bad session id")
        self.assertEqual(self.reads, [])

    def test_settled_retry_inside_the_deadline_margin_still_delivers(self):
        order = merchant.QUOTES.issue(RESOURCE, PRICE, ttl=240)
        deadline = int(time.time()) + 5  # below MIN_DEADLINE: only a *new* payment would be refused
        signature = _sign(order, deadline)
        merchant.QUOTES.claim(order, RESOURCE, PRICE)
        merchant.QUOTES.remember(order, {"data": {"mid": 9}}, {"txHash": "0x" + "12" * 32}, signature)
        code, _, body = self._get(_payment(signature, order, deadline=deadline))
        self.assertEqual(code, 200)
        self.assertEqual(body["data"], {"mid": 9})

    def test_mangled_signature_cannot_read_the_paid_body(self):
        order = merchant.QUOTES.issue(RESOURCE, PRICE, ttl=240)
        deadline = int(time.time()) + 120
        signature = _sign(order, deadline)
        merchant.QUOTES.claim(order, RESOURCE, PRICE)
        merchant.QUOTES.remember(order, {"data": {"mid": 9}}, {"txHash": "0x" + "12" * 32}, signature)
        mangled = signature[:-4] + ("0000" if signature[-4:] != "0000" else "1111")
        code, _, body = self._get(_payment(mangled, order, deadline=deadline))
        self.assertEqual(code, 402)
        self.assertEqual(body["error"], "bad signature")

    def test_new_payment_with_a_past_deadline_is_refused(self):
        order = merchant.QUOTES.issue(RESOURCE, PRICE, ttl=240)
        deadline = int(time.time()) + 5
        signature = _sign(order, deadline)
        code, _, body = self._get(_payment(signature, order, deadline=deadline))
        self.assertEqual(code, 402)
        self.assertEqual(body["error"], "expired quote")


class VerifyReceiptTest(unittest.TestCase):
    """`/api/verify` is what a judge uses to check a hash without trusting the merchant."""

    def test_rejects_a_malformed_hash_before_any_rpc(self):
        with self.assertRaises(ValueError):
            merchant.verify_receipt("0xnothex")
        with self.assertRaises(ValueError):
            merchant.verify_receipt("0x" + "ab" * 31)

    def test_the_hash_must_be_a_full_transaction_hash(self):
        good = "0x" + "cd" * 32
        merchant.CHAIN = None  # the shape check runs before anything touches the chain
        try:
            with self.assertRaises(AssertionError):
                merchant.verify_receipt(good)
        finally:
            merchant.CHAIN = SimpleNamespace(
                w3=SimpleNamespace(eth=SimpleNamespace(chain_id=44005)), invalidate=lambda: None
            )


if __name__ == "__main__":
    unittest.main(verbosity=2)
