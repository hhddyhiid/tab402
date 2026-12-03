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
import tempfile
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
# the quote store writes to disk by design: keep test runs out of the repository
os.environ.setdefault("TAB402_STATE_DIR", tempfile.mkdtemp(prefix="tab402-test-state-"))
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
TAB = merchant.TAB_ADDRESS
CHAIN_ID = 44005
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


def _fake_tab(fee: int = 0, amount: int = PRICE, payee: str = PAYEE) -> SimpleNamespace:
    """A tab stand-in with the v2 read surface: FeePaid events and the stored receipt."""
    row = (payee, "0x" + "33" * 20, amount, fee, 11)
    return SimpleNamespace(
        address=merchant.TAB_ADDRESS,
        events=SimpleNamespace(
            FeePaid=lambda: SimpleNamespace(topic="0x" + "00" * 32, process_receipt=lambda rc: []),
          ),
        functions=SimpleNamespace(receiptOf=lambda session_id, order_id: SimpleNamespace(call=lambda: row)),
    )


def _boom(*_args, **_kwargs):
    """A data source that is down: `dataset()` pointed at an unreachable node."""
    raise RuntimeError("rpc timeout")


class _TxHash:
    """The shape `tab402.send` returns: a hash object the handler prints as 0x…"""

    def __init__(self, value: str) -> None:
        self.value = value

    def to_0x_hex(self) -> str:
        return self.value


class QuotesTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.q = merchant.Quotes(Path(self._tmp.name) / "quotes.json")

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

    def test_a_settled_order_survives_a_restart(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "quotes.json"
            first = merchant.Quotes(path)
            order = first.issue(RESOURCE, PRICE, ttl=240)
            self.assertTrue(first.claim(order, RESOURCE, PRICE)[0])
            first.remember(order, {"data": {"mid": 1}}, {"txHash": "0x" + "12" * 32}, "0xsig")
            again = merchant.Quotes(path)
            self.assertEqual(again.check(order, RESOURCE, PRICE)[1], "order id already settled")
            self.assertEqual(again.recall(order, RESOURCE, "0xsig")["body"], {"data": {"mid": 1}})

    def test_an_unused_quote_is_not_persisted(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "quotes.json"
            first = merchant.Quotes(path)
            order = first.issue(RESOURCE, PRICE, ttl=240)
            again = merchant.Quotes(path)
            self.assertEqual(again.check(order, RESOURCE, PRICE)[1], "order id was not issued by this merchant")

    def test_settled_answer_requires_the_paying_signature(self):
        oid = self.q.issue(RESOURCE, PRICE, ttl=240)
        self.q.claim(oid, RESOURCE, PRICE)
        body, receipt = {"data": {"mid": 1}}, {"txHash": "0x" + "ee" * 32}
        self.q.remember(oid, body, receipt, "0xsig")
        self.assertEqual(self.q.recall(oid, RESOURCE, "0xsig")["body"], body)
        self.assertIsNone(self.q.recall(oid, RESOURCE, "0xother"))
        self.assertIsNone(self.q.recall(oid, "/api/v1/sentiment", "0xsig"))

    def test_claim_extends_the_quote_past_the_broadcast(self):
        """A claim is followed by a tx that can take a minute: the quote must not expire under it."""
        oid = self.q.issue(RESOURCE, PRICE, ttl=240)
        self.assertTrue(self.q.claim(oid, RESOURCE, PRICE, session_id=SESSION_ID)[0])
        entry = self.q.entry(oid)
        self.assertGreaterEqual(entry["expiresAt"], int(time.time()) + merchant.IN_FLIGHT_TTL - 5)
        # a later issue() (any new 402) must not be able to evict it
        self.q.issue(RESOURCE, PRICE, ttl=240)
        self.assertEqual(self.q.entry(oid)["expiresAt"], entry["expiresAt"])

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

    # -- the store is the merchant's only memory of money that moved (#5) --
    def _blocked_path(self, directory: str) -> Path:
        """A store path whose parent is a *file*: every write fails like a full or broken disk."""
        blocked = Path(directory) / "blocked"
        blocked.write_text("not a directory")
        return blocked / "quotes.json"

    def test_a_claim_that_cannot_be_saved_is_rolled_back(self):
        """A reservation a restart cannot see must not be made: the buyer would look unpaid."""
        with tempfile.TemporaryDirectory() as d:
            good = Path(d) / "quotes.json"
            q = merchant.Quotes(good)
            order = q.issue(RESOURCE, PRICE, ttl=240)
            q._path = self._blocked_path(d)
            with self.assertRaises(merchant.StoreError):
                q.claim(order, RESOURCE, PRICE, session_id=SESSION_ID)
            self.assertFalse(q.health()["ok"])  # the failure is reported, not swallowed
            # rolled back exactly: still claimable, and no session was left behind on it
            self.assertEqual(q.check(order, RESOURCE, PRICE), (True, ""))
            self.assertNotIn("sessionId", q.entry(order))
            # once the disk works again the same claim goes
            q._path = good
            self.assertTrue(q.claim(order, RESOURCE, PRICE, session_id=SESSION_ID)[0])
            self.assertEqual(merchant.Quotes(good).check(order, RESOURCE, PRICE)[1],
                             "order id already settled")

    def test_a_write_failure_after_a_charge_is_reported_not_swallowed(self):
        """The money has moved: deliver from memory, but say out loud that it is not on disk."""
        with tempfile.TemporaryDirectory() as d:
            q = merchant.Quotes(Path(d) / "quotes.json")
            order = q.issue(RESOURCE, PRICE, ttl=240)
            self.assertTrue(q.claim(order, RESOURCE, PRICE, session_id=SESSION_ID)[0])
            q._path = self._blocked_path(d)
            receipt = {"txHash": "0x" + "12" * 32, "amount": str(PRICE)}
            q.remember_settlement(order, receipt, "0xsig", session_id=SESSION_ID)  # must not raise
            health = q.health()
            self.assertFalse(health["ok"])
            self.assertIn("blocked", health["lastError"])
            self.assertEqual(health["notDurable"], 1)
            self.assertIs(q.entry(order)["durable"], False)
            # the settled order still answers while the process lives
            self.assertEqual(q.check(order, RESOURCE, PRICE)[1], "order id already settled")
            self.assertEqual(q.entry(order)["settled"]["txHash"], "0x" + "12" * 32)

    def test_a_failed_claim_keeps_the_previous_session(self):
        """Rolling a reservation back means *exactly* as it was, session binding included."""
        with tempfile.TemporaryDirectory() as d:
            q = merchant.Quotes(Path(d) / "quotes.json")
            order = q.issue(RESOURCE, PRICE, ttl=240)
            self.assertTrue(q.claim(order, RESOURCE, PRICE, session_id=SESSION_ID)[0])
            q.release(order)  # released, but the session that paid is still remembered
            q._path = self._blocked_path(d)
            with self.assertRaises(merchant.StoreError):
                q.claim(order, RESOURCE, PRICE, session_id=SESSION_ID + 1)
            self.assertEqual(q.entry(order)["sessionId"], SESSION_ID)

    def test_the_durable_flag_is_memory_only_and_clears_on_a_later_save(self):
        """A write fault is this process's state: the file must never record it, and a later
        successful write makes every entry it covers durable again."""
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "quotes.json"
            q = merchant.Quotes(path)
            order = q.issue(RESOURCE, PRICE, ttl=240)
            self.assertTrue(q.claim(order, RESOURCE, PRICE, session_id=SESSION_ID)[0])
            q._path = self._blocked_path(d)
            q.remember_settlement(order, {"txHash": "0x" + "12" * 32}, "0xsig", session_id=SESSION_ID)
            self.assertIs(q.entry(order)["durable"], False)
            self.assertEqual(q.health()["notDurable"], 1)
            self.assertNotIn("durable", json.loads(path.read_text())[order])
            q._path = path
            q.note_tx(order, "0x" + "34" * 32)
            self.assertTrue(q.health()["ok"])
            self.assertEqual(q.health()["notDurable"], 0)
            self.assertIs(q.entry(order)["durable"], True)

    def test_a_successful_claim_clears_an_earlier_write_fault(self):
        """Any successful save covers every entry it writes, so no stale fault survives it."""
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "quotes.json"
            q = merchant.Quotes(path)
            faulted = q.issue(RESOURCE, PRICE, ttl=240)
            self.assertTrue(q.claim(faulted, RESOURCE, PRICE, session_id=SESSION_ID)[0])
            q._path = self._blocked_path(d)
            q.remember_settlement(faulted, {"txHash": "0x" + "12" * 32}, "0xsig", session_id=SESSION_ID)
            self.assertEqual(q.health()["notDurable"], 1)
            q._path = path
            fresh = q.issue(RESOURCE, PRICE, ttl=240)
            self.assertTrue(q.claim(fresh, RESOURCE, PRICE)[0])  # a plain `_save()`
            self.assertTrue(q.health()["ok"])
            self.assertEqual(q.health()["notDurable"], 0)

    def test_a_corrupt_store_is_kept_aside(self):
        """A damaged file may hold the only record of a settled charge: never overwrite it."""
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "quotes.json"
            path.write_text("{not json")
            q = merchant.Quotes(path)
            self.assertIsNone(q.entry("0x" + "ab" * 32))
            self.assertFalse(q.health()["ok"])
            kept = list(Path(d).glob("quotes.json.corrupt-*"))
            self.assertEqual(len(kept), 1)
            self.assertEqual(kept[0].read_text(), "{not json")
            order = q.issue(RESOURCE, PRICE, ttl=240)
            self.assertTrue(q.claim(order, RESOURCE, PRICE)[0])
            self.assertTrue(path.exists())
            self.assertTrue(q.health()["ok"])  # the next successful write clears the fault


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
            w3=SimpleNamespace(eth=SimpleNamespace(chain_id=44005)), invalidate=lambda: None,
            balance=lambda: 1_000_000, receipts=lambda: [], tab=_fake_tab(fee=7_500),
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


class PaidDeliveryTest(unittest.TestCase):
    """A charge that landed is delivered even when the data read that follows it fails (#6)."""

    def setUp(self):
        merchant.QUOTES = merchant.Quotes()
        merchant._CHARGED_MEMO_CACHE.clear()
        self._dataset = merchant.dataset
        self.addCleanup(setattr, merchant, "dataset", self._dataset)
        self.order = "0x" + "77" * 32
        merchant.QUOTES._quotes[self.order] = {
            "resource": RESOURCE, "price": PRICE, "expiresAt": int(time.time()) + 240, "used": False,
        }
        self.receipt = {"txHash": "0x" + "55" * 32, "amount": str(PRICE), "orderId": self.order}

    def _handler(self) -> merchant.Handler:
        h = object.__new__(merchant.Handler)
        h._json = lambda code, body, headers=None: setattr(h, "sent", (code, body, headers))
        return h

    def _deliver(self, h) -> bool:
        return h._deliver_paid(self.order, RESOURCE, self.receipt, "0x" + "55" * 32, "0xsig", SESSION_ID)

    def test_a_failed_data_read_still_hands_back_the_receipt(self):
        """The money is gone either way: a broken RPC read must not also cost the buyer the sale."""
        merchant.dataset = _boom
        h = self._handler()
        self.assertTrue(self._deliver(h))
        code, body, headers = h.sent
        self.assertEqual(code, 200)
        self.assertIsNone(body["data"])
        self.assertIn("rpc timeout", body["dataUnavailable"])
        self.assertIn("X-PAYMENT-REFETCH", body["retry"])
        self.assertIn("X-PAYMENT-RESPONSE", headers)
        self.assertEqual(body["paid"]["txHash"], "0x" + "55" * 32)
        entry = merchant.QUOTES.entry(self.order)
        self.assertEqual(entry["settled"]["txHash"], "0x" + "55" * 32)  # the sale is recorded
        self.assertIsNone(entry.get("result"))  # …but an incomplete body is never cached
        self.assertIsNone(merchant.QUOTES.pending_tx(self.order))  # and it is not "pending"
        self.assertEqual(merchant.QUOTES.check(self.order, RESOURCE, PRICE)[1], "order id already settled")

    def test_the_settlement_is_written_before_the_data_is_read(self):
        """A crash between the two must leave a settled order, not an unpaid-looking one."""
        seen = {}

        def dataset_that_looks(path, session_id=None):
            seen["entry"] = merchant.QUOTES.entry(self.order)
            return {"mid": 1}

        merchant.dataset = dataset_that_looks
        self._deliver(self._handler())
        self.assertTrue(seen["entry"]["used"])
        self.assertEqual(seen["entry"]["settled"]["txHash"], "0x" + "55" * 32)

    def _chain_with_receipt(self, row, memo: bytes | None = None, logs_readable: bool = True) -> SimpleNamespace:
        """`receiptOf` plus the `Charged` log: the two halves of a chain's own sale record."""
        order_id = bytes.fromhex(self.order[2:])
        if memo is None:
            memo = tab402.resource_memo(RESOURCE)

        class Charged:
            def get_logs(self, **_kwargs):
                if not logs_readable:
                    raise RuntimeError("log query failed")
                return [{"args": {"sessionId": SESSION_ID, "payee": PAYEE,
                                  "orderId": order_id, "memo": memo}}]

        return SimpleNamespace(
            w3=SimpleNamespace(eth=SimpleNamespace(chain_id=44005, block_number=1_000,
                                                   get_block=lambda n: {"timestamp": 1})),
            tab=SimpleNamespace(
                functions=SimpleNamespace(receiptOf=lambda sid, oid: SimpleNamespace(call=lambda: row)),
                events=SimpleNamespace(Charged=lambda: Charged()),
            ),
            invalidate=lambda: None, lock=threading.Lock(),
            balance=lambda: 0, receipts=lambda: [],
        )

    def test_the_rebuild_reads_the_data_again_and_answers_with_it(self):
        merchant.dataset = _boom
        self._deliver(self._handler())
        merchant.dataset = lambda path, session_id=None: {"mid": 1}
        original = merchant.CHAIN
        merchant.CHAIN = self._chain_with_receipt((PAYEE, SESSION_ADDRESS, PRICE, 7_500, 1_795_944_000))
        try:
            h = self._handler()
            self.assertIsNone(h._rebuild_from_chain(RESOURCE, self.order, SESSION_ID))
        finally:
            merchant.CHAIN = original
        self.assertEqual(h.sent[0], 200)
        self.assertEqual(h.sent[1]["data"], {"mid": 1})
        self.assertEqual(h.sent[1]["receipt"]["recovered"],
                         "rebuilt from receiptOf after a lost response")

    def test_a_rebuild_does_not_need_the_local_quote(self):
        """A store that lost the entry (failed write, wiped state dir) must not hide a settled sale."""
        merchant.QUOTES._quotes.clear()
        original = merchant.CHAIN
        merchant.CHAIN = self._chain_with_receipt((PAYEE, SESSION_ADDRESS, PRICE, 0, 1_795_944_000))
        try:
            h = self._handler()
            self.assertIsNone(h._rebuild_from_chain(RESOURCE, self.order, SESSION_ID))
        finally:
            merchant.CHAIN = original
        self.assertEqual(h.sent[0], 200)
        self.assertIn("data", h.sent[1])

    def test_a_rebuild_without_a_quote_still_checks_the_payee_and_the_price(self):
        """Anyone can call charge() with an order id we issued: the receipt itself must be ours."""
        merchant.QUOTES._quotes.clear()
        for row in ((PAYEE, SESSION_ADDRESS, 1, 0, 1_795_944_000),
                    ("0x" + "99" * 20, SESSION_ADDRESS, PRICE, 0, 1_795_944_000)):
            merchant._CHARGED_MEMO_CACHE.clear()
            original = merchant.CHAIN
            merchant.CHAIN = self._chain_with_receipt(row)
            try:
                h = self._handler()
                self.assertEqual(h._rebuild_from_chain(RESOURCE, self.order, SESSION_ID), "not-paid")
            finally:
                merchant.CHAIN = original
            self.assertFalse(hasattr(h, "sent"))

    def test_an_underpaid_receipt_does_not_unlock_the_resource(self):
        """The memo names the path, but the amount must still cover its catalogue price."""
        merchant.QUOTES._quotes.clear()
        original = merchant.CHAIN
        merchant.CHAIN = self._chain_with_receipt((PAYEE, SESSION_ADDRESS, PRICE - 1, 0, 1_795_944_000))
        try:
            h = self._handler()
            self.assertEqual(h._rebuild_from_chain(RESOURCE, self.order, SESSION_ID), "not-paid")
        finally:
            merchant.CHAIN = original
        self.assertFalse(hasattr(h, "sent"))

    def test_an_overpaid_receipt_for_the_same_resource_still_delivers(self):
        """Overpaying is not evidence of another purchase: the signed memo is, and it matches."""
        merchant.QUOTES._quotes.clear()
        original = merchant.CHAIN
        merchant.CHAIN = self._chain_with_receipt((PAYEE, SESSION_ADDRESS, PRICE + 1, 0, 1_795_944_000))
        try:
            h = self._handler()
            self.assertIsNone(h._rebuild_from_chain(RESOURCE, self.order, SESSION_ID))
        finally:
            merchant.CHAIN = original
        self.assertEqual(h.sent[0], 200)

    def test_an_adopted_sale_cannot_then_be_redeemed_for_another_resource(self):
        """A recovery records the resource it was for, so one payment reads one thing."""
        merchant.QUOTES._quotes.clear()
        original = merchant.CHAIN
        merchant.CHAIN = self._chain_with_receipt((PAYEE, SESSION_ADDRESS, PRICE, 0, 1_795_944_000))
        try:
            self.assertIsNone(self._handler()._rebuild_from_chain(RESOURCE, self.order, SESSION_ID))
            self.assertEqual(merchant.QUOTES.entry(self.order)["resource"], RESOURCE)
            other = self._handler()
            self.assertEqual(other._rebuild_from_chain("/api/v1/sentiment", self.order, SESSION_ID),
                             "foreign-resource")
        finally:
            merchant.CHAIN = original
        self.assertFalse(hasattr(other, "sent"))

    def test_a_second_recovery_cannot_bind_the_same_receipt_to_another_resource(self):
        """Two recoveries of one receipt racing for two endpoints: only one may deliver."""
        merchant.QUOTES._quotes.clear()
        receipt = {"txHash": "0x" + "55" * 32}
        self.assertTrue(merchant.QUOTES.adopt(self.order, receipt, RESOURCE, PRICE, SESSION_ID))
        self.assertFalse(
            merchant.QUOTES.adopt(self.order, receipt, "/api/v1/sentiment", PRICE, SESSION_ID)
        )
        self.assertEqual(merchant.QUOTES.entry(self.order)["resource"], RESOURCE)

    def test_a_recovery_cannot_bind_a_receipt_to_another_session(self):
        """A second session must not take over a sale and push the paying session's retries out."""
        merchant.QUOTES._quotes.clear()
        receipt = {"txHash": "0x" + "55" * 32}
        self.assertTrue(merchant.QUOTES.adopt(self.order, receipt, RESOURCE, PRICE, SESSION_ID))
        self.assertFalse(
            merchant.QUOTES.adopt(self.order, receipt, RESOURCE, PRICE, SESSION_ID + 1)
        )
        self.assertEqual(merchant.QUOTES.entry(self.order)["sessionId"], SESSION_ID)

    def test_a_data_read_failure_with_no_message_is_still_a_failure(self):
        """An empty reason must not read as "the data is fine" to the client."""
        def silent_failure(*_args, **_kwargs):
            raise Exception()

        merchant.dataset = silent_failure
        h = self._handler()
        self._deliver(h)
        self.assertIsNone(h.sent[1]["data"])
        self.assertTrue(h.sent[1]["dataUnavailable"])


class ReceiptSplitTest(unittest.TestCase):
    """The receipt header must state the split the chain applied, not a recomputed guess."""

    def _split(self, rc, fee_row=None, amount=PRICE, session_id=SESSION_ID, order_id=b"\x22" * 32):
        original = merchant.tab402.fee_paid_events
        merchant.tab402.fee_paid_events = lambda tab, receipt: ([fee_row] if fee_row else [])
        try:
            return merchant.receipt_split(_fake_tab(fee=(fee_row or {}).get("fee", 0), amount=amount),
                                          rc, session_id, order_id, amount, PAYEE)
        finally:
            merchant.tab402.fee_paid_events = original

    def test_three_percent_split_is_reported(self):
        out = self._split({"logs": []}, fee_row={"fee": 7_500, "merchantAmount": 242_500,
                                                 "facilitator": "0x" + "44" * 20,
                                                 "sessionId": SESSION_ID, "payee": PAYEE})
        self.assertEqual(out["fee"], "7500")
        self.assertEqual(out["merchantAmount"], "242500")
        self.assertEqual(out["facilitator"], "0x" + "44" * 20)
        self.assertEqual(int(out["fee"]) + int(out["merchantAmount"]), PRICE)

    def test_tab_without_a_fee_reports_none(self):
        out = self._split({"logs": []})
        self.assertEqual(out["fee"], "0")
        self.assertEqual(out["merchantAmount"], str(PRICE))
        self.assertIsNone(out["facilitator"])

    def test_the_stored_receipt_is_read_back(self):
        out = self._split({"logs": []}, fee_row={"fee": 7_500, "merchantAmount": 242_500,
                                                 "facilitator": "0x" + "44" * 20,
                                                 "sessionId": SESSION_ID, "payee": PAYEE})
        self.assertEqual(out["receiptOnChain"]["amount"], str(PRICE))
        self.assertEqual(out["receiptOnChain"]["fee"], "7500")
        self.assertEqual(out["receiptOnChain"]["payee"], PAYEE)


class PaymentRequestTest(unittest.TestCase):
    """HTTP-level: what reaches the chain, and what must never reach it."""

    @classmethod
    def setUpClass(cls):
        merchant.QUOTES = merchant.Quotes()
        merchant.CHAIN = SimpleNamespace(
            w3=SimpleNamespace(eth=SimpleNamespace(chain_id=44005)),
            tab=SimpleNamespace(
                functions=SimpleNamespace(receiptOf=lambda sid, oid: SimpleNamespace(
                    call=lambda: (merchant.MERCHANT_ADDRESS, "0x" + "00" * 20, 0, 0, 0))),
                events=SimpleNamespace(Charged=lambda: SimpleNamespace(get_logs=lambda **k: [])),
            ),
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

    def _get(self, payment: str | None = None, refetch: str | None = None) -> tuple[int, dict, dict]:
        req = urllib.request.Request(self.base + RESOURCE)
        if payment:
            req.add_header("X-PAYMENT", payment)
        if refetch:
            req.add_header("X-PAYMENT-REFETCH", refetch)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, dict(resp.headers), json.loads(resp.read() or b"{}")
        except urllib.error.HTTPError as exc:
            return exc.code, dict(exc.headers), json.loads(exc.read() or b"{}")

    def setUp(self):
        # any chain read is a failure for the cases that must be decided before RPC
        self.reads = []
        merchant._CHARGED_MEMO_CACHE.clear()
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

    def test_challenge_carries_what_a_browser_wallet_needs(self):
        """A wallet signs eth_signTypedData_v4 with no hashing of its own: the challenge hands it
        the memo, the deadline and the EIP-712 domain/types, all of which the server then re-checks."""
        code, _, body = self._get()
        self.assertEqual(code, 402)
        accept = body["accepts"][0]
        self.assertEqual(accept["memo"], "0x" + tab402.resource_memo(RESOURCE).hex())
        self.assertGreater(accept["deadline"], int(time.time()))
        self.assertLessEqual(accept["deadline"], int(time.time()) + 400)
        self.assertEqual(accept["eip712"]["primaryType"], "Charge")
        self.assertEqual(accept["eip712"]["domain"]["name"], "Tab402 SpendTab")
        self.assertEqual(accept["eip712"]["domain"]["version"], "1")
        self.assertEqual(accept["eip712"]["domain"]["verifyingContract"], TAB)
        fields = [f["name"] for f in accept["eip712"]["types"]["Charge"]]
        self.assertEqual(fields, ["sessionId", "payee", "amount", "orderId", "deadline", "memo"])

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

    def _proof(self, order: str, issued_at: int | None = None, key: str = SESSION_KEY) -> str:
        proof = tab402.sign_refetch(
            key, TAB, CHAIN_ID, SESSION_ID, bytes.fromhex(order.removeprefix("0x")),
            issued_at if issued_at is not None else int(time.time()),
        )
        return base64.b64encode(json.dumps(proof).encode()).decode()

    def _settle(self, order: str, signature: str, session_id: int = SESSION_ID) -> None:
        merchant.QUOTES.claim(order, RESOURCE, PRICE)
        merchant.QUOTES.remember(order, {"data": {"mid": 9}}, {"txHash": "0x" + "12" * 32}, signature,
                                 session_id=session_id)

    def test_settled_retry_inside_the_deadline_margin_still_delivers(self):
        order = merchant.QUOTES.issue(RESOURCE, PRICE, ttl=240)
        deadline = int(time.time()) + 5  # below MIN_DEADLINE: only a *new* payment would be refused
        signature = _sign(order, deadline)
        self._settle(order, signature)
        code, _, body = self._get(_payment(signature, order, deadline=deadline), refetch=self._proof(order))
        self.assertEqual(code, 200)
        self.assertEqual(body["data"], {"mid": 9})

    def test_paid_body_needs_a_fresh_signature_to_be_downloaded_again(self):
        """The `charge` signature is public chain data: it alone must not unlock the paid body."""
        order = merchant.QUOTES.issue(RESOURCE, PRICE, ttl=240)
        deadline = int(time.time()) + 120
        signature = _sign(order, deadline)
        self._settle(order, signature)
        code, _, body = self._get(_payment(signature, order, deadline=deadline))
        self.assertEqual(code, 402)
        self.assertIn("X-PAYMENT-REFETCH", body["detail"])

    def test_a_lost_response_is_recovered_with_the_order_id_and_a_proof(self):
        order = merchant.QUOTES.issue(RESOURCE, PRICE, ttl=240)
        deadline = int(time.time()) + 120
        signature = _sign(order, deadline)
        self._settle(order, signature)
        # no X-PAYMENT at all: an agent that lost the response only knows what it paid for
        code, headers, body = self._get(refetch=self._proof(order))
        self.assertEqual(code, 200)
        self.assertEqual(body["data"], {"mid": 9})

    def test_another_session_cannot_read_someone_elses_purchase(self):
        """The order id is a public chain topic: knowing it must not be enough on another session."""
        order = merchant.QUOTES.issue(RESOURCE, PRICE, ttl=240)
        deadline = int(time.time()) + 120
        signature = _sign(order, deadline)
        self._settle(order, signature, session_id=SESSION_ID)
        other = tab402.sign_refetch(
            SESSION_KEY, TAB, CHAIN_ID, SESSION_ID + 1, bytes.fromhex(order.removeprefix("0x"))
        )
        code, _, body = self._get(refetch=base64.b64encode(json.dumps(other).encode()).decode())
        self.assertEqual(code, 403)
        self.assertIn("another session", body["error"])

    def test_recovery_needs_the_session_key(self):
        order = merchant.QUOTES.issue(RESOURCE, PRICE, ttl=240)
        deadline = int(time.time()) + 120
        signature = _sign(order, deadline)
        self._settle(order, signature)
        code, _, body = self._get(refetch=self._proof(order, key="0x" + "77" * 32))
        self.assertEqual(code, 403)

    def test_recovery_rebuilds_a_body_whose_answer_was_lost(self):
        """The charge landed but the merchant cached nothing: the chain itself says it was paid."""
        order = merchant.QUOTES.issue(RESOURCE, PRICE, ttl=240)
        self.assertTrue(merchant.QUOTES.claim(order, RESOURCE, PRICE, session_id=SESSION_ID)[0])
        original = merchant.CHAIN
        merchant.CHAIN = SimpleNamespace(
            w3=original.w3, lock=threading.Lock(), balance=lambda: 1_000_000,
            invalidate=lambda: None,
            tab=SimpleNamespace(functions=SimpleNamespace(receiptOf=lambda sid, oid: SimpleNamespace(
                call=lambda: (PAYEE, SESSION_ADDRESS, PRICE, 7_500, 1_795_944_000)))),
        )
        try:
            code, headers, body = self._get(refetch=self._proof(order))
        finally:
            merchant.CHAIN = original
        self.assertEqual(code, 200)
        self.assertEqual(body["receipt"]["recovered"], "rebuilt from receiptOf after a lost response")
        self.assertEqual(body["receipt"]["merchantAmount"], str(PRICE - 7_500))
        self.assertIn("X-PAYMENT-RESPONSE", headers)

    def test_recovery_rejects_a_receipt_paid_to_another_payee(self):
        """Anyone can call charge() with an order id this merchant issued: a receipt to someone
        else at any amount must never unlock the body."""
        order = merchant.QUOTES.issue(RESOURCE, PRICE, ttl=240)
        self.assertTrue(merchant.QUOTES.claim(order, RESOURCE, PRICE, session_id=SESSION_ID)[0])
        original = merchant.CHAIN
        merchant.CHAIN = SimpleNamespace(
            w3=original.w3, lock=threading.Lock(), balance=lambda: 1_000_000,
            invalidate=lambda: None,
            tab=SimpleNamespace(functions=SimpleNamespace(receiptOf=lambda sid, oid: SimpleNamespace(
                call=lambda: ("0x" + "99" * 20, SESSION_ADDRESS, PRICE, 0, 1_795_944_000)))),
        )
        try:
            code, _, body = self._get(refetch=self._proof(order))
        finally:
            merchant.CHAIN = original
        self.assertEqual(code, 402)
        self.assertIn("no settled payment", body["error"])

    def test_recovery_rejects_a_one_wei_receipt_for_an_expensive_resource(self):
        order = merchant.QUOTES.issue(RESOURCE, PRICE, ttl=240)
        self.assertTrue(merchant.QUOTES.claim(order, RESOURCE, PRICE, session_id=SESSION_ID)[0])
        original = merchant.CHAIN
        merchant.CHAIN = SimpleNamespace(
            w3=original.w3, lock=threading.Lock(), balance=lambda: 1_000_000,
            invalidate=lambda: None,
            tab=SimpleNamespace(functions=SimpleNamespace(receiptOf=lambda sid, oid: SimpleNamespace(
                call=lambda: (PAYEE, SESSION_ADDRESS, 1, 0, 1_795_944_000)))),
        )
        try:
            code, _, body = self._get(refetch=self._proof(order))
        finally:
            merchant.CHAIN = original
        self.assertEqual(code, 402)
        self.assertIn("no settled payment", body["error"])

    def test_recovery_of_a_pending_broadcast_keeps_the_same_order_id(self):
        """A tx still in flight is not "nothing was paid": handing out a fresh order id here is
        exactly how a client ends up paying twice."""
        order = merchant.QUOTES.issue(RESOURCE, PRICE, ttl=240)
        self.assertTrue(merchant.QUOTES.claim(order, RESOURCE, PRICE, session_id=SESSION_ID)[0])
        pending = "0x" + "ab" * 32
        merchant.QUOTES.note_tx(order, pending)
        code, _, body = self._get(refetch=self._proof(order))
        self.assertEqual(code, 402)
        self.assertEqual(body["error"], "settlement pending")
        self.assertEqual(body["accepts"][0]["orderId"], order)

    def test_recovery_of_an_unsettled_order_is_refused(self):
        order = merchant.QUOTES.issue(RESOURCE, PRICE, ttl=240)
        code, _, body = self._get(refetch=self._proof(order))
        self.assertEqual(code, 402)
        self.assertIn("no settled payment", body["error"])

    def test_a_stale_refetch_signature_is_refused(self):
        order = merchant.QUOTES.issue(RESOURCE, PRICE, ttl=240)
        deadline = int(time.time()) + 120
        signature = _sign(order, deadline)
        self._settle(order, signature)
        proof = self._proof(order, issued_at=int(time.time()) - 1200)
        code, _, body = self._get(_payment(signature, order, deadline=deadline), refetch=proof)
        self.assertEqual(code, 402)

    def test_someone_elses_refetch_signature_is_refused(self):
        order = merchant.QUOTES.issue(RESOURCE, PRICE, ttl=240)
        deadline = int(time.time()) + 120
        signature = _sign(order, deadline)
        self._settle(order, signature)
        proof = self._proof(order, key="0x" + "77" * 32)
        code, _, body = self._get(_payment(signature, order, deadline=deadline), refetch=proof)
        self.assertEqual(code, 402)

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


class RedownloadResourceBindingTest(unittest.TestCase):
    """"Buy A, re-download B“ — the authorization gap the third review round named.

    The dangerous shape is two resources that cost the *same*: matching the chain record by amount
    cannot tell them apart, so before this round a buyer who paid for one could read the other with
    the same order id, the same refetch proof and no second charge. The fix binds the order to one
    resource twice over: the merchant's own record, and the `Charged` memo on chain, which the
    session key signed as `keccak256(path)`.
    """

    TWIN = "/api/v1/twin-signal"   # same price as RESOURCE, different data
    PAID_MEMO = None

    @classmethod
    def setUpClass(cls):
        merchant.QUOTES = merchant.Quotes()
        cls.httpd = merchant.Server(("127.0.0.1", 0), merchant.Handler)
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.httpd.server_address[1]}"
        merchant.RESOURCES[cls.TWIN] = {**merchant.RESOURCES[RESOURCE], "title": "twin tUSD8 flow"}

    @classmethod
    def tearDownClass(cls):
        merchant.RESOURCES.pop(cls.TWIN, None)
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def setUp(self):
        merchant.QUOTES = merchant.Quotes()
        merchant._CHARGED_MEMO_CACHE.clear()
        self.paid: dict[bytes, tuple] = {}
        self.memos: dict[bytes, bytes] = {}
        self.memo_readable = True
        tab = _fake_tab(fee=0, amount=PRICE)
        tab.functions = SimpleNamespace(
            orderUsed=lambda sid, oid: SimpleNamespace(call=lambda: oid in self.paid),
            charge=lambda *a, **k: SimpleNamespace(call=lambda *a, **k: None),
            receiptOf=lambda sid, oid: SimpleNamespace(
                call=lambda: self.paid[oid] if oid in self.paid else (PAYEE, "0x" + "33" * 20, 0, 0, 0)),
        )
        own = self

        class Charged:
            def get_logs(self, **kwargs):
                if not own.memo_readable:
                    raise RuntimeError("log query failed")
                return [{"args": {"sessionId": SESSION_ID, "payee": PAYEE, "orderId": oid,
                                  "memo": memo}}
                        for oid, memo in own.memos.items()]

        tab.events = SimpleNamespace(Charged=lambda: Charged())
        self._saved = (merchant.CHAIN, merchant.tab402.session, merchant.tab402.quote,
                       merchant.dataset, merchant.refresh_state_async, merchant.QUOTES)
        merchant.CHAIN = SimpleNamespace(
            w3=SimpleNamespace(eth=SimpleNamespace(chain_id=44005, block_number=1_000,
                                                   get_block=lambda n: {"timestamp": 1})),
            tab=tab, lock=threading.Lock(), invalidate=lambda: None, balance=lambda: 0,
        )
        merchant.tab402.session = lambda t, sid: {
            "key": SESSION_ADDRESS, "id": sid, "depth": 1, "perChargeCap": 500_000,
        }
        merchant.tab402.quote = lambda t, sid, payee, amount, memo=None: {
            "code": 0, "failing": 0, "reason": "ok", "gross": amount, "fee": 0, "merchantNet": amount,
            "published": amount, "priceListEnforced": False}
        merchant.dataset = lambda path, session_id=None: {"path": path}
        merchant.refresh_state_async = lambda: None

    def tearDown(self):
        (merchant.CHAIN, merchant.tab402.session, merchant.tab402.quote,
         merchant.dataset, merchant.refresh_state_async, merchant.QUOTES) = self._saved

    # -- helpers ---------------------------------------------------------
    def _get(self, path: str = RESOURCE, payment: str | None = None,
             refetch: str | None = None) -> tuple[int, dict, dict]:
        req = urllib.request.Request(self.base + path)
        if payment:
            req.add_header("X-PAYMENT", payment)
        if refetch:
            req.add_header("X-PAYMENT-REFETCH", refetch)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, dict(resp.headers), json.loads(resp.read() or b"{}")
        except urllib.error.HTTPError as exc:
            return exc.code, dict(exc.headers), json.loads(exc.read() or b"{}")

    def _restart(self) -> None:
        """A merchant process that came back with an empty store and only the chain to ask."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        merchant.QUOTES = merchant.Quotes(Path(tmp.name) / "quotes.json")
        merchant._CHARGED_MEMO_CACHE.clear()

    def _proof(self, order: str, session_id: int = SESSION_ID) -> str:
        proof = tab402.sign_refetch(
            SESSION_KEY, TAB, CHAIN_ID, session_id, bytes.fromhex(order.removeprefix("0x"))
        )
        return base64.b64encode(json.dumps(proof).encode()).decode()

    def _settle(self, resource: str = RESOURCE) -> tuple[str, str]:
        """Quote, claim and settle on the fake chain; returns (order, signature)."""
        code, _, body = self._get(resource)
        self.assertEqual(code, 402)
        order = body["accepts"][0]["orderId"]
        deadline = int(time.time()) + 120
        signature = tab402.sign_charge(
            SESSION_KEY, TAB, CHAIN_ID, SESSION_ID, PAYEE, PRICE,
            bytes.fromhex(order.removeprefix("0x")), deadline, tab402.resource_memo(resource),
        )
        merchant.QUOTES.claim(order, resource, PRICE, session_id=SESSION_ID)
        self.paid[bytes.fromhex(order[2:])] = (PAYEE, SESSION_ADDRESS, PRICE, 0, int(time.time()))
        self.memos[bytes.fromhex(order[2:])] = tab402.resource_memo(resource)
        merchant.QUOTES.remember(order, {"resource": resource, "data": {"path": resource}},
                                 {"amount": str(PRICE)}, signature, session_id=SESSION_ID)
        return order, signature

    # -- the negative case ------------------------------------------------
    def test_a_payment_for_one_resource_cannot_be_redownloaded_as_another(self):
        order, _ = self._settle(RESOURCE)
        code, _, body = self._get(self.TWIN, refetch=self._proof(order))
        self.assertEqual(code, 403)
        self.assertEqual(body["error"], "that order was settled for another resource")
        self.assertEqual(body["resource"], RESOURCE)
        self.assertEqual(len(self.paid), 1)  # nothing was charged again

    def test_a_payment_for_one_resource_cannot_be_redownloaded_as_another_without_a_store(self):
        """Same price, no cached body, no order record: the `Charged` memo is all that is left."""
        order, _ = self._settle(RESOURCE)
        self._restart()                          # a restart: the merchant remembers nothing
        code, _, body = self._get(self.TWIN, refetch=self._proof(order))
        self.assertEqual(code, 403)
        self.assertIn("another resource", body["error"])
        self.assertEqual(len(self.paid), 1)

    def test_the_resource_that_was_paid_for_still_recovers_without_a_second_charge(self):
        order, _ = self._settle(RESOURCE)
        self._restart()
        code, _, body = self._get(RESOURCE, refetch=self._proof(order))
        self.assertEqual(code, 200)
        self.assertEqual(body["resource"], RESOURCE)
        self.assertEqual(body["receipt"]["resourceBinding"],
                         "memo keccak256(path) verified in the Charged event")
        self.assertEqual(body["receipt"]["memo"], "0x" + tab402.resource_memo(RESOURCE).hex())
        self.assertEqual(len(self.paid), 1)

    def test_a_charge_whose_memo_names_another_path_is_not_delivered(self):
        order, _ = self._settle(RESOURCE)
        self._restart()
        self.memos[bytes.fromhex(order[2:])] = tab402.resource_memo(self.TWIN)
        code, _, body = self._get(RESOURCE, refetch=self._proof(order))
        self.assertEqual(code, 403)
        self.assertIn("another resource", body["error"])

    def test_no_charged_event_means_no_delivery(self):
        order, _ = self._settle(RESOURCE)
        self._restart()
        self.memos.clear()
        code, _, body = self._get(RESOURCE, refetch=self._proof(order))
        self.assertEqual(code, 402)
        self.assertIn("no settled payment", body["error"])

    def test_an_unreadable_log_falls_back_to_the_merchants_own_record(self):
        order, _ = self._settle(RESOURCE)
        self.memo_readable = False
        self._restart()
        code, _, body = self._get(RESOURCE, refetch=self._proof(order))
        self.assertEqual(code, 503)      # no record left: it refuses instead of guessing
        self.assertIn("cannot check that order", body["error"])


class SettledPurchaseTest(unittest.TestCase):
    """HTTP end to end: one charge, and a sale that can be recovered when the read fails (#6)."""

    @classmethod
    def setUpClass(cls):
        merchant.QUOTES = merchant.Quotes()
        cls.httpd = merchant.Server(("127.0.0.1", 0), merchant.Handler)
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.httpd.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def setUp(self):
        merchant.QUOTES = merchant.Quotes()
        self.paid: dict[bytes, tuple] = {}
        tab = _fake_tab(fee=0)
        tab.functions = SimpleNamespace(
            orderUsed=lambda sid, oid: SimpleNamespace(call=lambda: oid in self.paid),
            charge=lambda *a, **k: SimpleNamespace(call=lambda *a, **k: None),
            receiptOf=lambda sid, oid: SimpleNamespace(call=lambda: self.paid[oid]),
        )
        self._saved = (merchant.CHAIN, merchant.tab402.session, merchant.tab402.quote,
                       merchant.tab402.charge, merchant.dataset, merchant.refresh_state_async,
                       merchant.QUOTES)
        merchant.CHAIN = SimpleNamespace(
            w3=SimpleNamespace(eth=SimpleNamespace(chain_id=44005)),
            tab=tab, lock=threading.Lock(),
            relayer=SimpleNamespace(address="0x" + "22" * 20),
            invalidate=lambda: None, balance=lambda: 0, receipts=lambda: [],
        )
        merchant.tab402.session = lambda t, sid: {
            "key": SESSION_ADDRESS, "id": sid, "depth": 1, "perChargeCap": 500_000,
        }
        merchant.tab402.quote = lambda t, sid, payee, amount, memo=None: {
            "code": 0, "failing": 0, "reason": "ok", "gross": amount, "fee": 0, "merchantNet": amount,
            "published": amount, "priceListEnforced": False}
        merchant.tab402.charge = self._charge
        merchant.refresh_state_async = lambda: None

    def tearDown(self):
        (merchant.CHAIN, merchant.tab402.session, merchant.tab402.quote,
         merchant.tab402.charge, merchant.dataset, merchant.refresh_state_async,
         merchant.QUOTES) = self._saved

    def _charge(self, w3, relayer, tab, session_id, payee, amount, order_id, deadline, memo, signature,
                gas: int = 400_000, on_broadcast=None):
        tx = "0x" + "55" * 32
        if on_broadcast is not None:
            on_broadcast(tx)
        self.paid[order_id] = (payee, SESSION_ADDRESS, amount, 0, int(time.time()))
        return {"status": 1, "blockNumber": 9, "transactionHash": _TxHash(tx),
                "logs": [_charged_log(session_id, payee, amount, order_id)], "gasUsed": 100_000}

    def _get(self, payment: str | None = None, refetch: str | None = None) -> tuple[int, dict, dict]:
        req = urllib.request.Request(self.base + RESOURCE)
        if payment:
            req.add_header("X-PAYMENT", payment)
        if refetch:
            req.add_header("X-PAYMENT-REFETCH", refetch)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, dict(resp.headers), json.loads(resp.read() or b"{}")
        except urllib.error.HTTPError as exc:
            return exc.code, dict(exc.headers), json.loads(exc.read() or b"{}")

    def _pay(self) -> tuple[str, str, int]:
        """Ask for a quote and sign it, without sending the payment yet."""
        code, _, body = self._get()
        self.assertEqual(code, 402)
        order = body["accepts"][0]["orderId"]
        deadline = int(time.time()) + 120
        return order, _sign(order, deadline), deadline

    def _proof(self, order: str) -> str:
        proof = tab402.sign_refetch(
            SESSION_KEY, TAB, CHAIN_ID, SESSION_ID, bytes.fromhex(order.removeprefix("0x"))
        )
        return base64.b64encode(json.dumps(proof).encode()).decode()

    def test_one_charge_survives_a_failed_data_read_and_still_recovers_the_data(self):
        merchant.dataset = _boom  # the RPC the paid data comes from is down
        order, signature, deadline = self._pay()
        code, headers, body = self._get(payment=_payment(signature, order, deadline=deadline))
        self.assertEqual(code, 200)  # the old code dropped the connection here
        self.assertIsNone(body["data"])
        self.assertIn("rpc timeout", body["dataUnavailable"])
        self.assertIn("X-PAYMENT-RESPONSE", headers)
        self.assertEqual(len(self.paid), 1)  # charged exactly once

        # the same payment without a fresh proof releases nothing, and no new order is quoted
        code, _, body = self._get(payment=_payment(signature, order, deadline=deadline))
        self.assertEqual(code, 402)
        self.assertEqual(body["accepts"][0]["orderId"], order)
        self.assertEqual(len(self.paid), 1)

        # with a proof, while the data source is still down: still the receipt, never a new order
        code, _, body = self._get(refetch=self._proof(order))
        self.assertEqual(code, 200)
        self.assertIsNone(body["data"])
        self.assertIn("rpc timeout", body["dataUnavailable"])

        # the data source is back: the same order id now yields the paid data, no second charge
        merchant.dataset = lambda path, session_id=None: {"mid": 1}
        code, headers, body = self._get(refetch=self._proof(order))
        self.assertEqual(code, 200)
        self.assertEqual(body["data"], {"mid": 1})
        self.assertEqual(body["receipt"]["amount"], str(PRICE))
        self.assertEqual(len(self.paid), 1)
        # and the cached answer serves the next read too
        code, _, body = self._get(refetch=self._proof(order))
        self.assertEqual(body["data"], {"mid": 1})

    def test_a_store_that_cannot_be_written_refuses_before_any_charge(self):
        """A claim nobody can read back after a restart is refused, and it costs nothing (#5)."""
        with tempfile.TemporaryDirectory() as d:
            blocked = Path(d) / "blocked"
            blocked.write_text("not a directory")
            store = merchant.Quotes(Path(d) / "quotes.json")
            merchant.QUOTES = store
            order, signature, deadline = self._pay()
            store._path = blocked / "quotes.json"
            code, _, body = self._get(payment=_payment(signature, order, deadline=deadline))
            self.assertEqual(code, 503)
            self.assertIs(body["charged"], False)
            self.assertEqual(self.paid, {})  # nothing reached the chain
            # the quote was rolled back: the same signature still pays once the store works
            store._path = Path(d) / "quotes.json"
            code, _, body = self._get(payment=_payment(signature, order, deadline=deadline))
            self.assertEqual(code, 200)
            self.assertEqual(len(self.paid), 1)


class VisitorSessionTest(unittest.TestCase):
    """`POST /demo/session`: the demo owner hands a visitor's own wallet a small, capped session.

    The point of the endpoint is that the visitor then signs charges with *their* wallet: their key
    never reaches the server, they need no tUSD8 and no gas, and the caps they are given are the
    same ones the contract enforces.
    """

    OWNER_PK = "0x" + "44" * 32

    def setUp(self):
        self.owner = Account.from_key(self.OWNER_PK)
        self.calls = []
        tab = SimpleNamespace(
            functions=SimpleNamespace(
                owner=lambda: SimpleNamespace(call=lambda: self.owner.address),
                lastSessionId=lambda: SimpleNamespace(call=lambda: 41),
                openSession=lambda *args: self.calls.append(args) or "openSession-call",
            )
        )
        self.chain = SimpleNamespace(
            w3=SimpleNamespace(eth=SimpleNamespace(chain_id=44005, account=Account)),
            tab=tab,
            balance=lambda: 1_500_000,
            invalidate=lambda: None,
        )
        self._saved = (merchant.CHAIN, merchant.DEMO_MODE, merchant.OWNER_KEY,
                       merchant.refresh_state_async, merchant.tab402.send)
        merchant.CHAIN = self.chain
        merchant.DEMO_MODE = True
        merchant.OWNER_KEY = self.OWNER_PK
        merchant.refresh_state_async = lambda: None
        merchant.tab402.send = lambda w3, account, fn, gas=None: {
            "status": 1, "transactionHash": _TxHash("0x" + "ab" * 32),
        }
        self.ip = "203.0.113.%d" % (int(time.time() * 1000) % 200 + 1)

    def tearDown(self):
        (merchant.CHAIN, merchant.DEMO_MODE, merchant.OWNER_KEY,
         merchant.refresh_state_async, merchant.tab402.send) = self._saved

    def _post(self, body: dict) -> tuple[int, dict]:
        h = object.__new__(merchant.Handler)
        h.headers = {}
        h.client_address = (self.ip, 4242)
        h._json = lambda code, payload, headers=None: setattr(h, "sent", (code, payload))
        h._demo_session(body)
        return h.sent

    def test_opens_a_capped_session_for_the_visitors_wallet(self):
        wallet = Account.from_key("0x" + "55" * 32).address
        code, body = self._post({"address": wallet})
        self.assertEqual(code, 200)
        self.assertEqual(body["sessionId"], 41)
        self.assertEqual(body["key"], tab402.Web3.to_checksum_address(wallet))
        self.assertEqual(body["status"], 1)
        self.assertEqual(body["txHash"], "0x" + "ab" * 32)
        self.assertEqual(len(self.calls), 1)
        key, parent, policy, allow = self.calls[0]
        self.assertEqual(key, tab402.Web3.to_checksum_address(wallet))
        self.assertEqual(parent, 0)
        self.assertEqual(policy[:3], (merchant.DEMO_SESSION_CAP,) * 3)
        self.assertEqual(policy[3], 3600)
        self.assertFalse(policy[5], "a visitor session may not delegate")
        self.assertEqual(allow, [merchant.MERCHANT_ADDRESS], "only this merchant can be paid")

    def test_a_non_address_is_refused_before_any_chain_call(self):
        code, body = self._post({"address": "not-an-address"})
        self.assertEqual(code, 400)
        self.assertEqual(self.calls, [])

    def test_the_tab_keeps_a_floor_for_its_own_buttons(self):
        merchant.CHAIN.balance = lambda: merchant.DEMO_SESSION_FLOOR - 1
        code, body = self._post({"address": Account.from_key("0x" + "66" * 32).address})
        self.assertEqual(code, 503)
        self.assertEqual(self.calls, [])

    def test_one_visitor_cannot_drain_the_demo(self):
        wallet = Account.from_key("0x" + "77" * 32).address
        for _ in range(merchant.DEMO_SESSION_MAX):
            code, _ = self._post({"address": wallet})
            self.assertEqual(code, 200)
        code, body = self._post({"address": wallet})
        self.assertEqual(code, 429)
        self.assertEqual(len(self.calls), merchant.DEMO_SESSION_MAX)

    def test_owner_key_that_does_not_control_the_tab_is_refused(self):
        other = Account.from_key("0x" + "88" * 32)
        merchant.CHAIN.tab.functions.owner = lambda: SimpleNamespace(call=lambda: other.address)
        code, _ = self._post({"address": Account.from_key("0x" + "99" * 32).address})
        self.assertEqual(code, 400)
        self.assertEqual(self.calls, [])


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


class ClientIpTest(unittest.TestCase):
    """Behind nginx every socket peer is 127.0.0.1, so the forwarded address decides the limit."""

    def _handler(self, headers: dict, peer=("127.0.0.1", 1234)):
        return SimpleNamespace(headers=headers, client_address=peer)

    def test_cloudflare_header_wins(self):
        h = self._handler({"CF-Connecting-IP": "203.0.113.9"})
        self.assertEqual(merchant._client_ip(h), "203.0.113.9")

    def test_invalid_cloudflare_header_falls_back(self):
        h = self._handler({"CF-Connecting-IP": "not-an-ip", "X-Forwarded-For": "203.0.113.10"})
        self.assertEqual(merchant._client_ip(h), "203.0.113.10")

    def test_rightmost_forwarded_entry_is_the_proxies(self):
        # the leftmost value is whatever the client sent; our proxy appends the real peer
        h = self._handler({"X-Forwarded-For": "1.2.3.4, 203.0.113.11"})
        self.assertEqual(merchant._client_ip(h), "203.0.113.11")

    def test_direct_connection_uses_the_socket_address(self):
        h = self._handler({}, peer=("198.51.100.7", 999))
        self.assertEqual(merchant._client_ip(h), "198.51.100.7")

    def test_loopback_without_headers(self):
        self.assertEqual(merchant._client_ip(self._handler({})), "127.0.0.1")


class RateLimitTest(unittest.TestCase):
    def setUp(self):
        merchant._RL.clear()

    def test_limit_and_reset(self):
        self.assertTrue(merchant._challenge_rate_ok("rl-a", limit=2, window=60))
        self.assertTrue(merchant._challenge_rate_ok("rl-a", limit=2, window=60))
        self.assertFalse(merchant._challenge_rate_ok("rl-a", limit=2, window=60))
        self.assertTrue(merchant._challenge_rate_ok("rl-b", limit=2, window=60))
        # a zero-length window resets on the next call
        self.assertTrue(merchant._challenge_rate_ok("rl-a", limit=2, window=0))

    def test_demo_buy_budget_is_separate_from_challenges(self):
        self.assertTrue(merchant._challenge_rate_ok("rl-c", limit=1, window=60))
        self.assertFalse(merchant._challenge_rate_ok("rl-c", limit=1, window=60))
        self.assertTrue(merchant._demo_buy_rate_ok("rl-c"))


class DemoGuardTest(unittest.TestCase):
    def _handler(self, token: str | None):
        h = object.__new__(merchant.Handler)
        h.headers = {"X-Demo-Token": token} if token else {}
        h._json = lambda code, body, headers=None: setattr(h, "sent", (code, body))
        return h

    def test_owner_action_needs_the_token(self):
        original_mode, original_token = merchant.DEMO_MODE, merchant.DEMO_TOKEN
        merchant.DEMO_MODE, merchant.DEMO_TOKEN = True, "secret"
        try:
            h = self._handler(None)
            self.assertFalse(h._demo_guard(owner_action=True))
            self.assertEqual(h.sent[0], 401)
            self.assertTrue(self._handler("secret")._demo_guard(owner_action=True))
            self.assertTrue(self._handler(None)._demo_guard(owner_action=False))
        finally:
            merchant.DEMO_MODE, merchant.DEMO_TOKEN = original_mode, original_token

    def test_disabled_demo_refuses_everything(self):
        original = merchant.DEMO_MODE
        merchant.DEMO_MODE = False
        try:
            h = self._handler("secret")
            self.assertFalse(h._demo_guard(owner_action=False))
            self.assertEqual(h.sent[0], 403)
        finally:
            merchant.DEMO_MODE = original


class VerifyLogFilterTest(unittest.TestCase):
    """`/api/verify` must only report `Charged` events this tab actually emitted."""

    class _Events:
        def __init__(self, rows, fees=None):
            self.rows = rows
            self.fees = fees or []

        def Charged(self):
            return SimpleNamespace(process_receipt=lambda rc: self.rows)

        def FeePaid(self):
            return SimpleNamespace(process_receipt=lambda rc: self.fees)

    def _chain(self, rows, fees=None):
        return SimpleNamespace(
            w3=SimpleNamespace(eth=SimpleNamespace(chain_id=44005, get_transaction_receipt=lambda h: {
                "blockNumber": 11, "status": 1, "from": "0x" + "11" * 20, "to": merchant.TAB_ADDRESS,
                "gasUsed": 130000, "logs": [],
            })),
            tab=SimpleNamespace(events=self._Events(rows, fees), functions=_fake_tab().functions),
            invalidate=lambda: None,
        )

    def _row(self, address, amount=250000):
        return {"address": address, "args": {
            "sessionId": 7, "payee": PAYEE, "amount": amount, "orderId": b"\x22" * 32,
            "signer": "0x" + "33" * 20, "windowSpent": amount, "totalSpent": amount, "memo": b"\x44" * 32,
        }}

    def test_foreign_contract_events_are_ignored(self):
        original = merchant.CHAIN
        merchant.CHAIN = self._chain([self._row("0x" + "de" * 20), self._row(merchant.TAB_ADDRESS)])
        try:
            out = merchant.verify_receipt("0x" + "ab" * 32)
            self.assertEqual(len(out["charges"]), 1)
            self.assertEqual(out["charges"][0]["emittedBy"].lower(), merchant.TAB_ADDRESS.lower())
        finally:
            merchant.CHAIN = original

    def _fee_row(self, session_id, payee, fee, merchant_amount):
        return {"address": merchant.TAB_ADDRESS, "args": {
            "sessionId": session_id, "payee": payee, "merchantAmount": merchant_amount,
            "facilitator": "0x" + "55" * 20, "fee": fee,
        }}

    def test_two_charges_in_one_transaction_each_get_their_own_fee(self):
        original = merchant.CHAIN
        charge_a = self._row(merchant.TAB_ADDRESS, amount=250_000)
        charge_b = self._row(merchant.TAB_ADDRESS, amount=100_000)
        charge_b["args"] = {**charge_b["args"], "orderId": b"\x33" * 32, "payee": "0x" + "66" * 20}
        fees = [
            self._fee_row(7, PAYEE, 7_500, 242_500),
            self._fee_row(7, "0x" + "66" * 20, 3_000, 97_000),
        ]
        merchant.CHAIN = self._chain([charge_a, charge_b], fees)
        try:
            out = merchant.verify_receipt("0x" + "ab" * 32)
            self.assertEqual(len(out["charges"]), 2)
            self.assertEqual([c["fee"] for c in out["charges"]], ["7500", "3000"])
        finally:
            merchant.CHAIN = original

    def test_no_events_means_no_charges(self):
        original = merchant.CHAIN
        merchant.CHAIN = self._chain([self._row("0x" + "de" * 20)])
        try:
            self.assertEqual(merchant.verify_receipt("0x" + "ab" * 32)["charges"], [])
        finally:
            merchant.CHAIN = original


class _FakeCall:
    def __init__(self, value):
        self.value = value

    def call(self):
        if isinstance(self.value, Exception):
            raise self.value
        return self.value


class _FakeFns:
    """Enough of web3's `contract.functions.x(...)` surface for the inspector's read-only calls."""

    def __init__(self, table):
        self.table = table

    def __getattr__(self, name):
        def fn(*args):
            value = self.table[name]
            return _FakeCall(value(*args) if callable(value) else value)
        return fn


class _FakeTab:
    def __init__(self, table, events=None):
        self.functions = _FakeFns(table)
        self.events = events


class TabInspectTest(unittest.TestCase):
    """`/api/tab`: the owner console reads one SpendTab and nothing else."""

    OWNER = "0xA903d243889f868D39b8C57dE309355F95ee9F11"
    TAB = "0x" + "ab" * 20
    TOKEN = "0x" + "cd" * 20

    def _session(self, sid):
        return (
            "0x" + "11" * 20, 0, 1, 2_000_000_000, 86_400, 1_900_000_000,
            500_000, 2_000_000, 5_000_000, 250_000, 250_000,
            True, True, b"research-lead".ljust(32, b"\x00"),
        )

    def _table(self):
        return {
            "owner": self.OWNER,
            "token": self.TOKEN,
            "balance": 2_500_000,
            "feeBps": 300,
            "facilitator": self.OWNER,
            "payeeRegistry": "0x" + "ef" * 20,
            "sessionCount": 1,
            "lastSessionId": 1,
            "MAX_DEPTH": 4,
            "session": self._session,
            "remaining": lambda sid: (1_750_000, 4_750_000, 500_000),
            "status": lambda sid: (True, 0, 0),
            "hasAllowlist": True,
            "allowlistCount": 3,
        }

    def _w3(self, table=None):
        tab = _FakeTab(table or self._table())
        meta = _FakeTab({"symbol": "tUSD8", "decimals": 6})
        return SimpleNamespace(
            eth=SimpleNamespace(
                contract=lambda address, abi: meta if str(address).lower() == self.TOKEN.lower() else tab,
                block_number=1234,
                chain_id=44005,
                get_code=lambda address: b"\x60",
            )
        )

    def test_snapshot_reads_rules_and_the_session_tree(self):
        snap = merchant.tab_snapshot(self._w3(), self.TAB)
        self.assertEqual(snap["owner"], self.OWNER)
        self.assertEqual(snap["balance"], 2_500_000)
        self.assertEqual(snap["feeBps"], 300)
        self.assertEqual(snap["sessionCount"], 1)
        self.assertEqual(snap["tokenSymbol"], "tUSD8")
        self.assertTrue(snap["registryEnforced"])
        s = snap["sessions"][0]
        self.assertEqual(s["remaining"], {"window": 1_750_000, "total": 4_750_000, "perCharge": 500_000})
        self.assertEqual(s["status"]["live"], True)
        self.assertEqual(s["labelText"], "research-lead")
        self.assertEqual((s["hasAllowlist"], s["allowlistCount"]), (True, 3))
        self.assertFalse(snap["truncated"])

    def test_a_large_tab_reports_the_window_it_showed(self):
        table = self._table()
        table["sessionCount"] = 60
        snap = merchant.tab_snapshot(self._w3(table), self.TAB, sessions_limit=10)
        self.assertTrue(snap["truncated"])
        self.assertEqual([s["id"] for s in snap["sessions"]], list(range(51, 61)))

    def test_a_token_without_metadata_does_not_break_the_read(self):
        table = self._table()
        meta = _FakeTab({"symbol": RuntimeError("no symbol"), "decimals": RuntimeError("no decimals")})
        w3 = self._w3()
        inner = w3.eth.contract
        w3.eth.contract = lambda address, abi: meta if str(address).lower() == self.TOKEN.lower() else inner(address, abi)
        snap = merchant.tab_snapshot(w3, self.TAB)
        self.assertEqual(snap["tokenSymbol"], "")
        self.assertEqual(snap["tokenDecimals"], tab402.TUSD8_DECIMALS)

    def test_label_decoding_keeps_only_readable_text(self):
        self.assertEqual(merchant._label_text("0x" + b"helper".ljust(32, b"\x00").hex()), "helper")
        self.assertEqual(merchant._label_text("0x" + "ff" * 32), "")
        self.assertEqual(merchant._label_text("0x" + (b"\x00" * 32).hex()), "")
        self.assertEqual(merchant._label_text("nothex"), "")

    def test_an_address_without_contract_is_404_not_a_stack_trace(self):
        original = merchant.CHAIN
        w3 = self._w3()
        w3.eth.get_code = lambda address: b""
        merchant.CHAIN = SimpleNamespace(w3=w3, invalidate=lambda: None)
        try:
            with self.assertRaises(LookupError):
                merchant.inspect_tab(self.TAB)
        finally:
            merchant.CHAIN = original

    def test_owner_is_resolved_through_the_factory_before_it_is_deployed(self):
        original = merchant.CHAIN
        merchant.CHAIN = SimpleNamespace(w3=self._w3(), invalidate=lambda: None)
        lookup = {"factory": "0x" + "99" * 20, "tab": self.TAB, "derived": self.TAB, "deployed": False}
        original_lookup = merchant.factory_lookup
        merchant.factory_lookup = lambda w3, owner, factory_address=None: lookup
        try:
            out = merchant.inspect_tab("", owner=self.OWNER)
            self.assertFalse(out["deployed"])
            self.assertEqual(out["tab"], self.TAB)
        finally:
            merchant.factory_lookup = original_lookup
            merchant.CHAIN = original


class TabViewConcurrencyTest(unittest.TestCase):
    """Eight viewers of one tab must cost one chain read, not eight."""

    def test_concurrent_reads_share_a_single_build(self):
        original_chain, original_snap = merchant.CHAIN, merchant.tab_snapshot
        calls = []
        address = "0x" + "77" * 20
        merchant.CHAIN = SimpleNamespace(
            w3=SimpleNamespace(eth=SimpleNamespace(chain_id=44005, get_code=lambda a: b"\x60")),
            invalidate=lambda: None,
        )

        def slow_snapshot(w3, addr):
            calls.append(addr)
            time.sleep(0.3)
            return {"address": addr, "owner": "0x" + "00" * 20, "sessions": [], "sessionCount": 0}
        merchant.tab_snapshot = slow_snapshot
        results, errors = [], []

        def worker():
            try:
                results.append(merchant.inspect_tab(address))
            except Exception as exc:  # pragma: no cover - a failure here is the assertion
                errors.append(exc)
        try:
            merchant._TAB_VIEWS.pop(address.lower(), None)
            threads = [threading.Thread(target=worker) for _ in range(8)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(10)
            self.assertEqual(errors, [])
            self.assertEqual(len(results), 8)
            self.assertEqual(len(calls), 1)
            self.assertEqual({r["tab"] for r in results}, {address})
        finally:
            merchant.CHAIN, merchant.tab_snapshot = original_chain, original_snap
            merchant._TAB_VIEWS.pop(address.lower(), None)


class BroadcastRecordingTest(unittest.TestCase):
    """A lost RPC response must not lose the transaction hash: it is known before the send."""

    def _w3(self, send):
        eth = SimpleNamespace(gas_price=1, chain_id=44005, send_raw_transaction=send,
                              get_transaction_count=lambda *a, **k: 0)
        return SimpleNamespace(eth=eth)

    def _fn(self):
        return SimpleNamespace(build_transaction=lambda tx: {
            "chainId": 44005, "nonce": 0, "gas": 21_000, "gasPrice": 1, "value": 0,
            "to": "0x" + "11" * 20,
        })

    def test_the_hash_is_recorded_even_when_the_send_raises(self):
        seen = []

        def send(raw):
            raise ConnectionError("the node accepted nothing we can see")
        with self.assertRaises(ConnectionError):
            tab402.send(self._w3(send), Account.from_key("0x" + "22" * 32), self._fn(),
                        on_broadcast=seen.append)
        self.assertEqual(len(seen), 1)
        self.assertRegex(seen[0], r"^0x[0-9a-f]{64}$")

    def test_the_recorded_hash_is_the_signed_transaction_hash(self):
        seen, sent = [], []

        def send(raw):
            sent.append(raw)
            return SimpleNamespace(to_0x_hex=lambda: "0x" + "00" * 32)
        eth = SimpleNamespace(gas_price=1, chain_id=44005, send_raw_transaction=send,
                              get_transaction_count=lambda *a, **k: 0,
                              wait_for_transaction_receipt=lambda h: {"status": 1})
        tab402.send(SimpleNamespace(eth=eth), Account.from_key("0x" + "22" * 32), self._fn(),
                    on_broadcast=seen.append)
        self.assertEqual(seen[0], tab402.Web3.keccak(sent[0]).to_0x_hex())


class RefreshGuardTest(unittest.TestCase):
    """A stale snapshot must actually be rebuilt, and only one rebuild may run at a time."""

    def test_a_stale_snapshot_is_rebuilt_in_the_background(self):
        original_chain, original_build = merchant.CHAIN, merchant._build_state
        original_lazy = merchant._REFRESHING
        chain = SimpleNamespace(
            _snapshot={"balance": 111}, _snapshot_at=time.time() - 60,
            _snapshot_lock=threading.Lock(), invalidate=lambda: None,
        )
        built = []

        def build():
            built.append(1)
            return {"balance": 222}

        merchant.CHAIN, merchant._build_state, merchant._REFRESHING = chain, build, False
        try:
            merchant.refresh_state_async()
            for _ in range(40):
                if chain._snapshot.get("balance") == 222:
                    break
                time.sleep(0.05)
            self.assertEqual(built, [1])
            self.assertEqual(chain._snapshot["balance"], 222)
            self.assertGreater(chain._snapshot_at, time.time() - 5)
        finally:
            merchant.CHAIN, merchant._build_state, merchant._REFRESHING = original_chain, original_build, original_lazy

    def test_only_one_background_rebuild_runs_at_a_time(self):
        calls, started, armed = [], threading.Event(), threading.Event()

        def slow_state():
            if not armed.is_set():
                return {"balance": 0}  # a rebuild left over from an earlier test, not ours
            calls.append(1)
            started.set()
            time.sleep(0.2)
            return {"balance": 1}

        original, original_lazy = merchant._build_state, merchant._REFRESHING
        original_chain = merchant.CHAIN
        # a background rebuild leaked by an earlier test can still be running; let it finish first,
        # otherwise it is counted as one of ours
        merchant._build_state = slow_state
        deadline = time.time() + 5
        while merchant._REFRESHING and time.time() < deadline:
            time.sleep(0.02)
        time.sleep(0.1)   # a queued thread that has not run yet sees the unarmed builder
        armed.set()
        merchant.CHAIN = SimpleNamespace(
            _snapshot=None, _snapshot_at=0.0, _snapshot_lock=threading.Lock(), invalidate=lambda: None,
        )
        merchant._REFRESHING = False

        def wait_until(pred, timeout: float = 5.0) -> bool:
            deadline = time.time() + timeout
            while time.time() < deadline:
                if pred():
                    return True
                time.sleep(0.02)
            return False

        try:
            for _ in range(5):
                merchant.refresh_state_async()
            self.assertTrue(started.wait(5))
            time.sleep(0.05)
            self.assertEqual(len(calls), 1)  # five calls, one rebuild
            # once the running rebuild finishes, a new one is allowed again (waited for, not slept
            # for: a loaded machine made a fixed sleep flaky)
            self.assertTrue(wait_until(lambda: merchant._REFRESHING is False))
            merchant.refresh_state_async()
            self.assertTrue(wait_until(lambda: len(calls) == 2))
        finally:
            merchant._build_state, merchant._REFRESHING, merchant.CHAIN = original, original_lazy, original_chain


class HeadRequestTest(unittest.TestCase):
    """A HEAD probe must see the same status as GET: a 501 made the live site look offline."""

    @classmethod
    def setUpClass(cls):
        merchant.CHAIN = SimpleNamespace(
            w3=SimpleNamespace(eth=SimpleNamespace(chain_id=44005)), invalidate=lambda: None
        )
        cls.httpd = merchant.Server(("127.0.0.1", 0), merchant.Handler)
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.httpd.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def _head(self, path):
        req = urllib.request.Request(self.base + path, method="HEAD")
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, dict(resp.headers), resp.read()
        except urllib.error.HTTPError as exc:
            return exc.code, dict(exc.headers), exc.read()

    def _get(self, path):
        try:
            with urllib.request.urlopen(self.base + path, timeout=10) as resp:
                return resp.status, dict(resp.headers), resp.read()
        except urllib.error.HTTPError as exc:
            return exc.code, dict(exc.headers), exc.read()

    def test_head_on_the_page_is_200_without_a_body(self):
        status, headers, body = self._head("/")
        self.assertEqual(status, 200)
        self.assertEqual(body, b"")
        get_status, get_headers, get_body = self._get("/")
        self.assertEqual(get_status, 200)
        self.assertEqual(headers.get("content-length"), get_headers.get("content-length"))
        self.assertGreater(len(get_body), 0)

    def test_head_on_the_assets_and_health_check(self):
        for path in ("/static/app.js", "/static/style.css", "/healthz"):
            status, headers, body = self._head(path)
            self.assertEqual(status, 200, path)
            self.assertEqual(body, b"", path)
            self.assertGreater(int(headers.get("content-length", "0")), 0, path)

    def test_head_on_a_missing_path_is_404_like_get(self):
        self.assertEqual(self._head("/nope")[0], 404)
        self.assertEqual(self._get("/nope")[0], 404)

    def test_head_on_a_paid_resource_never_settles(self):
        order = merchant.QUOTES.issue(RESOURCE, PRICE, ttl=240)
        payment = _payment("0x" + "00" * 65, order)
        req = urllib.request.Request(self.base + RESOURCE, method="HEAD")
        req.add_header("X-PAYMENT", payment)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                status, body = resp.status, resp.read()
        except urllib.error.HTTPError as exc:
            status, body = exc.code, exc.read()
        self.assertEqual(status, 405)
        self.assertEqual(body, b"")

    def test_head_does_not_run_a_purchase(self):
        # /demo/buy spends demo funds on GET; a HEAD probe must not be able to trigger it
        status, headers, body = self._head("/demo/buy")
        self.assertEqual(status, 405)
        self.assertEqual(headers.get("allow"), "GET")
        self.assertEqual(body, b"")


class TabEndpointTest(unittest.TestCase):
    """Input validation for `/api/tab` happens before any RPC call."""

    @classmethod
    def setUpClass(cls):
        merchant.CHAIN = SimpleNamespace(
            w3=SimpleNamespace(eth=SimpleNamespace(chain_id=44005)), invalidate=lambda: None
        )
        cls.httpd = merchant.Server(("127.0.0.1", 0), merchant.Handler)
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.httpd.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def _get(self, query):
        try:
            with urllib.request.urlopen(self.base + "/api/tab" + query, timeout=10) as resp:
                return resp.status, json.loads(resp.read() or b"{}")
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read() or b"{}")

    def test_a_non_address_is_refused(self):
        self.assertEqual(self._get("?address=hello")[0], 400)
        self.assertEqual(self._get("?owner=0x1234")[0], 400)
        self.assertEqual(self._get("")[0], 400)

    def test_a_chain_that_cannot_answer_is_a_503_not_a_crash(self):
        code, body = self._get("?address=" + "0x" + "ab" * 20)
        self.assertEqual(code, 503)
        self.assertIn("could not read", body["error"])

    def test_an_empty_address_is_refused(self):
        self.assertEqual(self._get("?address=" + "0x" + "ab" * 18)[0], 400)


class LabPlanTest(unittest.TestCase):
    """The policy lab picks its scenarios out of a real session tree, without touching the chain.

    A recorded `/api/state` tree is enough to test the selection: which session is asked, for how
    much, and which refusal it is expected to surface.
    """

    @staticmethod
    def _row(sid, parent=0, depth=1, cap=250_000, window=1_000_000, total=1_000_000,
             window_left=1_000_000, total_left=1_000_000, per_charge=250_000,
             code=0, failing=0, spent=0, window_spent=0, window_start=None, epoch=3600):
        return {
            "id": sid, "parent": parent, "depth": depth, "perChargeCap": cap,
            "windowCap": window, "totalCap": total, "active": code == 0,
            "totalSpent": spent, "windowSpent": window_spent,
            "windowStart": int(time.time()) if window_start is None else window_start,
            "epochLength": epoch,
            "remaining": {"window": window_left, "total": total_left, "perCharge": per_charge},
            "status": {"live": code == 0, "code": code, "failing": failing,
                       "reason": tab402.REASON.get(code, "")},
        }

    @staticmethod
    def _menu(entries=None, enforced=True):
        """The merchant's published menu, as `/api/menu` returns it."""
        rows = [
            ("/api/v1/market-signal", 250_000),
            ("/api/v1/sentiment", 200_000),
            ("/api/v1/forecast", 350_000),
            ("/shop/quote", 1_000),
        ] if entries is None else entries
        return {
            "enforced": enforced,
            "supported": True,
            "entries": [
                {"path": p, "price": v, "priceHuman": tab402.fmt(v), "published": True,
                 "matches": True, "updatedAt": 1_800_000_000}
                for p, v in rows
            ],
        }

    def _snap(self, sessions, enforced=True, menu=None):
        return {"sessions": sessions, "registry": {"enforced": enforced},
                "menu": self._menu(enforced=enforced) if menu is None else menu,
                "fee": {"bps": 300}}

    def _by_key(self, snap):
        return {sc["key"]: sc for sc in merchant.lab_plan(snap)}

    def test_a_live_tree_gets_a_verdict_for_every_rule_that_matters(self):
        snap = self._snap([
            self._row(10, cap=500_000, window_left=2_000_000, total_left=2_850_000, per_charge=500_000),
            self._row(11, parent=10, depth=2, cap=250_000, window_left=1_200_000, total_left=400_000, per_charge=250_000),
            self._row(3, parent=1, depth=2, code=1, failing=1,
                      window_left=0, total_left=0, per_charge=0),
        ])
        plan = self._by_key(snap)
        self.assertEqual(set(plan), {"allowed", "price", "unpriced", "per-charge", "payee", "revoked", "unknown"})
        # a delegated session is the better story for "this works", so it is the one asked
        self.assertEqual(plan["allowed"]["sessionId"], 11)
        # ... and what it buys is a real resource at the price the merchant published for it
        self.assertEqual(plan["allowed"]["amount"], 250_000)
        self.assertEqual(plan["allowed"]["resource"], "/api/v1/market-signal")
        self.assertEqual(plan["allowed"]["expect"], 0)
        # the same session offers one base unit more for the next-priced resource
        self.assertEqual(plan["price"]["amount"], 200_001)
        self.assertEqual(plan["price"]["resource"], "/api/v1/sentiment")
        self.assertEqual(plan["price"]["expect"], 14)
        self.assertEqual(plan["unpriced"]["expect"], 13)
        self.assertEqual(plan["per-charge"]["expect"], 4)
        self.assertEqual(plan["per-charge"]["amount"], 350_000)   # past the 0.25 cap, published price
        self.assertEqual(plan["payee"]["payee"], merchant.LAB_BURNED)
        self.assertEqual(plan["payee"]["expect"], 11)
        self.assertEqual(plan["revoked"]["sessionId"], 3)
        self.assertEqual(plan["revoked"]["expect"], 1)
        self.assertEqual(plan["unknown"]["sessionId"], merchant.LAB_UNISSUED)
        self.assertEqual(plan["unknown"]["expect"], 12)

    def test_an_exhausted_budget_gets_its_own_question(self):
        snap = self._snap([
            self._row(12, cap=300_000, window=300_000, total=300_000, spent=200_000,
                      window_spent=200_000, window_left=100_000, total_left=100_000, per_charge=300_000),
        ])
        sc = self._by_key(snap)["budget"]
        self.assertEqual(sc["sessionId"], 12)
        self.assertEqual(sc["amount"], 200_000)     # the cheapest published price above 0.10 left
        self.assertEqual(sc["expect"], 5)

    def test_identity_is_only_asked_when_the_gate_is_on(self):
        sessions = [self._row(10)]
        self.assertNotIn("payee", self._by_key(self._snap(sessions, enforced=False)))
        self.assertIn("payee", self._by_key(self._snap(sessions, enforced=True)))

    def test_the_sibling_claim_is_asked_when_a_parent_has_two_live_children(self):
        snap = self._snap([
            self._row(17, cap=500_000, window=500_000, total=500_000, spent=450_000, window_spent=450_000),
            self._row(18, parent=17, depth=2, cap=500_000, window=500_000, total=500_000,
                      spent=250_000, window_spent=250_000),
            self._row(19, parent=17, depth=2, cap=500_000, window=500_000, total=500_000,
                      spent=200_000, window_spent=200_000),
        ])
        sc = self._by_key(snap)["siblings"]
        # 0.05 left at the parent, 0.25 published for the cheapest resource the child can afford:
        # the child's own caps clear it, so the refusal has to come from the parent
        self.assertEqual(sc["sessionId"], 18)
        self.assertEqual(sc["parent"], 17)
        self.assertEqual(sc["expect"], 6)              # TotalCapExceeded, named on the parent
        self.assertEqual(sc["amount"], 200_000)
        self.assertEqual(sc["resource"], "/api/v1/sentiment")
        self.assertNotIn("evidence", sc)               # not the mined charge: the same rule, new numbers

    def test_the_sibling_claim_falls_back_when_the_mined_session_is_gone(self):
        snap = self._snap([
            self._row(27, cap=500_000, window=500_000, total=500_000, spent=450_000, window_spent=450_000),
            self._row(28, parent=27, depth=2, cap=500_000, window=500_000, total=500_000,
                      spent=250_000, window_spent=250_000),
            self._row(29, parent=27, depth=2, cap=500_000, window=500_000, total=500_000,
                      spent=200_000, window_spent=200_000),
        ])
        sc = self._by_key(snap)["siblings"]
        self.assertEqual(sc["parent"], 27)
        self.assertEqual(sc["sessionId"], 28)          # the sibling that spent the most
        self.assertEqual(sc["amount"], 200_000)        # a published price the 0.05 at the parent cannot cover
        self.assertNotIn("evidence", sc)               # so the lab cites the rule, not this charge

    def test_no_sibling_card_without_two_live_children(self):
        snap = self._snap([
            self._row(17, cap=500_000, total=500_000, spent=450_000),
            self._row(18, parent=17, depth=2, cap=500_000, total=500_000, spent=250_000),
        ])
        self.assertNotIn("siblings", self._by_key(snap))

    def test_the_sibling_amount_ignores_a_window_that_has_rolled_over(self):
        snap = self._snap([
            self._row(17, cap=500_000, window=500_000, total=500_000, spent=400_000,
                      window_spent=450_000, window_start=int(time.time()) - 3600, epoch=60),
            self._row(18, parent=17, depth=2, cap=500_000, window=500_000, total=500_000,
                      spent=250_000, window_spent=250_000),
            self._row(19, parent=17, depth=2, cap=500_000, window=500_000, total=500_000,
                      spent=200_000, window_spent=200_000),
        ])
        sc = self._by_key(snap)["siblings"]
        self.assertEqual(sc["expect"], 6)
        self.assertEqual(sc["amount"], 200_000)        # priced resource, and the live parent budget is 0.10

    def test_a_quiet_tab_still_offers_the_unknown_session_proof(self):
        plan = merchant.lab_plan(self._snap([]))
        self.assertEqual([sc["key"] for sc in plan], ["unknown"])
        # and nothing at all when the merchant has published no price to ask about
        self.assertEqual(merchant.lab_plan(self._snap([], menu=self._menu([], enforced=True))), [])

    def test_every_scenario_is_a_valid_uint128_charge_on_a_uint16_session(self):
        snap = self._snap([
            self._row(10, cap=500_000, window_left=2_000_000, total_left=2_850_000, per_charge=500_000),
            self._row(11, parent=10, depth=2, cap=250_000, window_left=1_200_000, total_left=400_000, per_charge=250_000),
            self._row(2, parent=1, depth=2, code=1, failing=1, window_left=0, total_left=0, per_charge=0),
        ])
        for sc in merchant.lab_plan(snap):
            self.assertTrue(0 < sc["amount"] < 2 ** 128)
            self.assertTrue(0 <= sc["sessionId"] <= 65_535)
            self.assertIn(sc["expect"], tab402.REASON)


class PreviewAnswerTest(unittest.TestCase):
    """One free preview of one charge: the verdict and the session that would refuse it."""

    @classmethod
    def setUpClass(cls):
        cls._chain = merchant.CHAIN
        merchant.CHAIN = SimpleNamespace(
            w3=SimpleNamespace(eth=SimpleNamespace(block_number=4_418_517)),
            tab=SimpleNamespace(),
            lock=threading.Lock(),
        )

    @classmethod
    def tearDownClass(cls):
        merchant.CHAIN = cls._chain

    def setUp(self):
        self._quote = merchant.tab402.quote
        self._status = merchant.tab402.status
        merchant.tab402.status = lambda tab, sid: {"live": True, "failing": 0, "code": 0, "reason": "ok"}

    def tearDown(self):
        merchant.tab402.quote = self._quote
        merchant.tab402.status = self._status

    def _answer(self, code, failing):
        merchant.tab402.quote = lambda tab, sid, payee, amount, memo=None: {
            "code": code, "failing": failing, "reason": tab402.REASON.get(code, ""),
            "gross": amount, "fee": 0, "merchantNet": amount,
            "published": 250_000, "priceListEnforced": True,
        }
        return merchant.preview_answer(11, merchant.MERCHANT_ADDRESS, 250_000, "/api/v1/market-signal")

    def test_an_ancestor_that_refuses_is_named_not_the_signer(self):
        out = self._answer(1, 10)
        self.assertFalse(out["allowed"])
        self.assertEqual(out["failingSession"], 10)
        self.assertTrue(out["refusedByAncestor"])
        self.assertEqual(out["failingSessionName"], "session #10")

    def test_a_refusal_on_the_session_itself_is_not_an_ancestor(self):
        out = self._answer(4, 11)
        self.assertFalse(out["refusedByAncestor"])
        self.assertEqual(out["code"], 4)

    def test_impossible_inputs_are_refused_before_any_chain_read(self):
        with self.assertRaises(ValueError):
            merchant.preview_answer(70_000, merchant.MERCHANT_ADDRESS, 1)
        with self.assertRaises(ValueError):
            merchant.preview_answer(1, merchant.MERCHANT_ADDRESS, 0)
        with self.assertRaises(ValueError):
            merchant.preview_answer(1, "0x1234", 1)
        with self.assertRaises(ValueError):
            merchant.preview_answer(1, merchant.MERCHANT_ADDRESS, 2 ** 128)


class RefetchDigestTest(unittest.TestCase):
    """The EIP-712 digest a wallet signs, which is what an ERC-1271 session key is asked about."""

    def test_the_digest_is_the_signed_message_not_the_encoded_body(self):
        from eth_account.messages import encode_typed_data, _hash_eip191_message

        data = tab402.refetch_typed_data(merchant.TAB_ADDRESS, 44005, 5, bytes(range(32)), 1_700_000_000)
        signed = _hash_eip191_message(encode_typed_data(full_message=data))
        self.assertEqual(merchant._typed_digest(data), signed)
        # the regression this guards: `SignableMessage.body` is not that digest
        self.assertNotEqual(encode_typed_data(full_message=data).body, signed)


class LabEndpointTest(unittest.TestCase):
    """`/api/lab` and `/api/preview` over HTTP: a read-only answer or a clean refusal."""

    @classmethod
    def setUpClass(cls):
        cls._chain = merchant.CHAIN
        merchant.CHAIN = SimpleNamespace(
            w3=SimpleNamespace(eth=SimpleNamespace(chain_id=44005, block_number=4_418_517)),
            tab=SimpleNamespace(), lock=threading.Lock(),
        )
        cls.httpd = merchant.Server(("127.0.0.1", 0), merchant.Handler)
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.httpd.server_address[1]}"
        cls._plan = merchant.lab_plan
        cls._snapshot = merchant._lab_snapshot
        cls._quote = merchant.tab402.quote
        cls._status = merchant.tab402.status

    @classmethod
    def tearDownClass(cls):
        merchant.lab_plan = cls._plan
        merchant._lab_snapshot = cls._snapshot
        merchant.tab402.quote = cls._quote
        merchant.tab402.status = cls._status
        merchant.CHAIN = cls._chain
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def setUp(self):
        merchant._LAB["payload"] = None
        merchant.lab_plan = lambda snap: [{
            "key": "allowed", "title": "t", "ask": "a", "note": "n",
            "sessionId": 11, "sessionName": "sub-session #11", "parent": 10,
            "payee": merchant.MERCHANT_ADDRESS, "payeeLabel": "this merchant",
            "amount": 200_000, "amountHuman": "0.2", "expect": 0,
            "resource": "/api/v1/sentiment",
        }]
        merchant._lab_snapshot = lambda: {"sessions": [], "registry": {"enforced": True}, "fee": {"bps": 300}}
        merchant.tab402.quote = lambda tab, sid, payee, amount, memo=None: {
            "code": 0, "failing": 0, "reason": "ok", "gross": amount, "fee": 6_000, "merchantNet": amount - 6_000,
            "published": amount, "priceListEnforced": True}
        merchant.tab402.status = lambda tab, sid: {"live": True, "failing": 0, "code": 0, "reason": "ok"}

    def _get(self, path):
        try:
            with urllib.request.urlopen(self.base + path, timeout=15) as resp:
                return resp.status, json.loads(resp.read() or b"{}")
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read() or b"{}")

    def test_the_lab_answers_with_the_split_and_the_mined_proof(self):
        code, body = self._get("/api/lab?force=1")
        self.assertEqual(code, 200)
        self.assertEqual(body["chainId"], 44005)
        self.assertEqual(body["asOfBlock"], 4_418_517)
        sc = body["scenarios"][0]
        self.assertTrue(sc["result"]["allowed"])
        self.assertEqual(sc["result"]["feeHuman"], "0.006")
        self.assertTrue(sc["evidence"]["tx"].startswith("0x"), "the card cites a mined charge")
        self.assertTrue(sc["evidence"]["explorer"].startswith("https://explorer-test.qday.info/tx/"))

    def test_a_bad_preview_request_is_a_400_before_any_chain_read(self):
        self.assertEqual(self._get("/api/preview?session=x&amount=1")[0], 400)
        self.assertEqual(self._get("/api/preview?session=11&amount=abc")[0], 400)
        self.assertEqual(self._get("/api/preview?session=99999&amount=1")[0], 400)
        self.assertEqual(self._get("/api/preview?session=11&amount=0")[0], 400)
        self.assertEqual(self._get("/api/preview?session=11&amount=1&payee=hello")[0], 400)

    def test_a_preview_answers_with_the_code_and_the_named_session(self):
        code, body = self._get("/api/preview?session=11&amount=0.25&resource=/api/v1/market-signal")
        self.assertEqual(code, 200)
        self.assertTrue(body["allowed"])
        self.assertEqual(body["amount"], "250000")
        self.assertEqual(body["resource"], "/api/v1/market-signal")
        self.assertEqual(body["published"], 250_000)
        self.assertEqual(body["merchantNet"], 244_000)  # gross minus the 3% fee


class MenuTest(unittest.TestCase):
    """The published menu: what the merchant charges is contract state, so the page must read it there.

    Three things are worth a test: the endpoint answers with the chain's numbers, a challenge whose
    price is *not* the published one is refused before it can take a payment, and the terms tell the
    buyer that the price came from the chain rather than from this server.
    """

    @classmethod
    def setUpClass(cls):
        cls._chain = merchant.CHAIN
        chain_prices = {p: r["price"] for p, r in merchant.RESOURCES.items()}

        def menu_view(*_a, **_k):
            """The chain's prices are fixed; `matches` compares them with what the server charges."""
            entries = [
                {"path": p, "price": v, "priceHuman": tab402.fmt(v), "published": True,
                 "matches": v == int(merchant.RESOURCES[p]["price"]), "updatedAt": 1_800_000_000}
                for p, v in chain_prices.items()
            ]
            return {"enforced": True, "supported": True, "payee": merchant.MERCHANT_ADDRESS,
                    "entries": entries, "inSync": True}

        cls._menu = menu_view
        merchant.CHAIN = SimpleNamespace(
            w3=SimpleNamespace(eth=SimpleNamespace(chain_id=44005, block_number=1_000)),
            menu_view=cls._menu,
            tab=SimpleNamespace(), lock=threading.Lock(),
            fee_view=lambda: {"bps": 0, "percent": 0, "facilitator": merchant.PAYEE, "collected": 0,
                              "collectedTusd8": "0", "charges": 0},
        )
        cls.httpd = merchant.Server(("127.0.0.1", 0), merchant.Handler)
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.httpd.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        merchant.CHAIN = cls._chain
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def _get(self, path):
        try:
            with urllib.request.urlopen(self.base + path, timeout=15) as resp:
                return resp.status, json.loads(resp.read() or b"{}")
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read() or b"{}")

    def test_the_menu_endpoint_answers_from_the_contract(self):
        code, body = self._get("/api/menu")
        self.assertEqual(code, 200)
        self.assertTrue(body["enforced"])
        self.assertEqual(body["payee"], merchant.MERCHANT_ADDRESS)
        prices = {e["path"]: e["price"] for e in body["entries"]}
        self.assertEqual(prices["/api/v1/market-signal"], 250_000)
        self.assertIn("priceOf", body["how"])

    def test_a_challenge_says_the_price_came_from_the_chain(self):
        code, _, headers = self._headers("/api/v1/market-signal")
        self.assertEqual(code, 402)
        terms = json.loads(base64.b64decode(headers["X-PAYMENT-REQUIRED"]))
        accept = terms["accepts"][0]
        self.assertTrue(accept["priceEnforcedOnChain"])
        self.assertTrue(accept["priceSource"].startswith("chain:priceOf"))
        self.assertEqual(accept["memo"], "0x" + tab402.resource_memo("/api/v1/market-signal").hex())

    def test_a_price_that_does_not_match_the_chain_is_never_quoted(self):
        saved = merchant.RESOURCES["/api/v1/sentiment"]["price"]
        merchant.RESOURCES["/api/v1/sentiment"]["price"] = 999_999
        self.addCleanup(lambda: merchant.RESOURCES["/api/v1/sentiment"].__setitem__("price", saved))
        code, body = self._get("/api/v1/sentiment")
        self.assertEqual(code, 503)
        self.assertIn("not the one published on chain", body["error"])
        self.assertFalse(body.get("charged", False))
        self.assertEqual(body["chainPrice"], "0.2")

    def _headers(self, path):
        try:
            with urllib.request.urlopen(self.base + path, timeout=15) as resp:
                return resp.status, json.loads(resp.read() or b"{}"), dict(resp.headers)
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read() or b"{}"), dict(exc.headers)



if __name__ == "__main__":
    unittest.main(verbosity=2)
