"""Tab402 merchant API.

A tiny pay-per-request data API for agents, settled in tUSD8 on QDay Aevum through a
`SpendTab` session. The flow follows x402: an unpaid request gets HTTP 402 with the accepted
terms, the agent answers with a signed `Charge` in `X-PAYMENT`, the merchant verifies the
signature, dry-runs the tab's policy, settles on chain, and returns the data with an
`X-PAYMENT-RESPONSE` receipt.

Design rules that matter for the judge and for the merchant:

* The **price comes from the server**, never from the client. A client that sends a smaller
  amount is refused before any chain call.
* Every quote is bound to one resource and one order id: the challenge hands out the order id,
  the server remembers which resource it was issued for, and the signed memo must hash to that
  resource. A signature therefore cannot be moved to another endpoint, replayed twice, or paid
  with an order id the server never issued (the contract stores the order id as well).
* The **merchant pays the gas** as relayer. The agent holds no tokens and no tQDAY.
"""

from __future__ import annotations

import base64
import hashlib
import ipaddress
import json
import os
import re
import secrets
import sys
import threading
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from eth_account import Account  # noqa: E402
from eth_account.messages import encode_typed_data  # noqa: E402
from eth_abi import encode as abi_encode  # noqa: E402
from lib import tab402  # noqa: E402
from server import audit as audit_export  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"

CHAIN_ID = int(os.environ.get("CHAIN_ID", tab402.AEVUM_CHAIN_ID))
RPC_URL = os.environ.get("RPC_URL", tab402.AEVUM_RPC)
TAB_ADDRESS = os.environ["TAB_ADDRESS"]
MERCHANT_KEY = os.environ["MERCHANT_KEY"]
MERCHANT_ADDRESS = Account.from_key(MERCHANT_KEY).address
DEPLOY_BLOCK = int(os.environ.get("DEPLOY_BLOCK", "0"))
DEMO_MODE = os.environ.get("DEMO_MODE", "0") == "1"
OWNER_KEY = os.environ.get("OWNER_KEY", "")
PORT = int(os.environ.get("PORT", "8402"))
HOST = os.environ.get("HOST", "127.0.0.1")
DEMO_TOKEN = os.environ.get("DEMO_ADMIN_TOKEN", "")
# Let the public press "Agent A / Agent B" on the hosted demo without the owner token. Owner
# actions (revoke, withdraw) still require DEMO_ADMIN_TOKEN.
PUBLIC_BUY = os.environ.get("DEMO_PUBLIC_BUY", "1") == "1"
MAX_BODY = 8 * 1024
MAX_PAYMENT_HEADER = 16 * 1024  # a post-quantum signature is ~3.3 KB before base64
MAX_DETAIL = 300
MIN_DEADLINE = 30  # a quote that would settle with less than this left is not worth a tx
# A re-download of a paid body needs a fresh signature from the session key; it lives this long.
REFETCH_TTL = 300
RECONCILE_TTL = 3600  # how long a settled/pending quote is kept for a retry
IN_FLIGHT_TTL = 600  # a claimed quote must outlive the broadcast that follows it
NETWORK = os.environ.get("NETWORK_NAME", "qday-aevum-44005")
# SpendTabFactory: lets the owner console turn a connected wallet into that wallet's tab address
# (deterministic CREATE2) without trusting this server for the derivation.
FACTORY_ADDRESS = os.environ.get("FACTORY_ADDRESS", "").strip()

# The merchant's catalogue. Prices are in tUSD8 base units (6 decimals) and are the only
# amount this server accepts for the resource.
RESOURCES: dict[str, dict] = {
    "/api/v1/market-signal": {
        "price": 250_000,
        "title": "tUSD8 flow",
        "summary": "Live tUSD8 transfer count, volume, unique senders and block cadence from chain 44005.",
    },
    "/api/v1/sentiment": {
        "price": 200_000,
        "title": "Settlement health",
        "summary": "Network cadence plus this tab's settled charges and remaining balance, read from chain.",
    },
    "/api/v1/forecast": {
        "price": 350_000,
        "title": "Budget runway",
        "summary": "How many hours the paying session's budget lasts at its current burn rate.",
    },
}


CHARGED_TOPIC = None


def _has_charged_event(rc: dict, session_id: int, payee: str, amount: int, order_id: bytes) -> bool:
    """True when the receipt carries the Charged event this payment should have produced."""
    global CHARGED_TOPIC
    if CHARGED_TOPIC is None:
        CHARGED_TOPIC = "0x" + tab402.Web3.keccak(
            text="Charged(uint16,address,uint256,bytes32,address,uint256,uint256,bytes32)"
        ).hex()
    def hexstr(value) -> str:
        raw = value.hex() if hasattr(value, "hex") else str(value)
        return raw if raw.startswith("0x") else "0x" + raw

    want_order = "0x" + order_id.hex()
    tab_addr = int(TAB_ADDRESS, 16)
    want_payee = payee.lower().removeprefix("0x")
    for log in rc.get("logs", []):
        topics = log.get("topics") or []
        if len(topics) < 4:
            continue
        if hexstr(topics[0]).lower() != CHARGED_TOPIC.lower():
            continue
        if int(hexstr(topics[1]), 16) != session_id:
            continue
        # an indexed address topic is ABI-padded to 32 bytes; compare the 20 address bytes
        if hexstr(topics[2]).lower()[-40:] != want_payee[-40:]:
            continue
        if hexstr(topics[3]).lower() != want_order:
            continue
        if int(hexstr(log["address"]), 16) != tab_addr:
            continue
        # amount is the first word of the data (indexed: sessionId, payee, orderId)
        data = hexstr(log.get("data", "0x"))[2:]
        if len(data) < 64 or int(data[:64], 16) != amount:
            continue
        return True
    return False


_CHARGED_MEMO_CACHE: dict[str, tuple[float, bytes | None]] = {}
_CHARGED_MEMO_LOCK = threading.Lock()
CHARGED_MEMO_TTL = 3600
_CHARGED_BLOCK_CACHE: dict[int, int] = {}
CHARGED_BLOCK_SPAN = 24  # blocks scanned around the settlement's timestamp


def _charged_memo_for(session_id: int, payee: str, order_id: bytes,
                      settled_at: int = 0) -> tuple[str, bytes | None]:
    """What the contract itself says this order paid for: the memo of its `Charged` event.

    `receiptOf` knows the payee, the amount and the fee, but not the resource. The memo does: the
    session key signs it as part of the `Charge`, the contract emits it in `Charged`, and this
    server's challenges set it to `keccak256(resource path)`. Reading it back is what makes
    "one payment, one resource" a fact of the chain rather than a fact of this process's memory —
    so a merchant whose quote store was lost or restarted still refuses to answer a second URL
    with the first URL's payment.

    The event is found by turning the settlement timestamp (also from `receiptOf`) into a block
    number and querying a narrow window: a public RPC refuses a `eth_getLogs` range that wide.

    Returns `("ok", memo)` when the log is there, `("none", None)` when the chain has no such
    event, and `("error", None)` when the log could not be read at all. The two failures are kept
    apart on purpose: a caller may fall back to its own record for `error`, never for `none`.
    """
    order_hex = "0x" + order_id.hex()
    key = f"{int(session_id)}:{payee.lower()}:{order_hex}"
    now = time.time()
    with _CHARGED_MEMO_LOCK:
        hit = _CHARGED_MEMO_CACHE.get(key)
        if hit is not None and now - hit[0] < CHARGED_MEMO_TTL:
            return ("ok", hit[1]) if hit[1] is not None else ("none", None)
    if CHAIN is None:
        return "error", None
    first = DEPLOY_BLOCK if DEPLOY_BLOCK > 0 else 0
    try:
        latest = int(CHAIN.w3.eth.block_number)
        if settled_at:
            anchor = tab402.block_at_timestamp(CHAIN.w3, int(settled_at), first, latest,
                                               _CHARGED_BLOCK_CACHE)
        else:
            anchor = latest
        start = max(first, anchor - CHARGED_BLOCK_SPAN)
        end = min(latest, anchor + CHARGED_BLOCK_SPAN)
        logs = []
        step = max(1, end - start + 1)
        while True:  # halve the range if this node still refuses it
            try:
                logs = CHAIN.tab.events.Charged().get_logs(
                    from_block=start, to_block=end,
                    argument_filters={"sessionId": int(session_id), "payee": payee,
                                      "orderId": order_id},
                )
                break
            except Exception:
                if step <= 1:
                    raise
                step = max(1, step // 4)
                start = max(first, anchor - step // 2)
                end = min(latest, anchor + step // 2)
    except Exception as exc:
        _warn("could not read the Charged log for order %s (%s)", order_hex[:12], _short(exc))
        return "error", None
    memo = None
    for log in logs or []:
        args = log.get("args") or {}
        try:
            if int(args["sessionId"]) != int(session_id):
                continue
            if str(args["payee"]).lower() != payee.lower():
                continue
            if bytes(args["orderId"]) != order_id:
                continue
            memo = bytes(args["memo"])
        except Exception:
            continue
        break
    with _CHARGED_MEMO_LOCK:
        _CHARGED_MEMO_CACHE[key] = (now, memo)
    return ("ok", memo) if memo is not None else ("none", None)


def _sig_hash(signature: str) -> str:
    return hashlib.sha256(signature.encode("utf-8", "replace")).hexdigest()


ERC1271_MAGIC = bytes.fromhex("1626ba7e")
# IERC1271.isValidSignature returns a bytes4 selector, which ABI encoding right-pads to a
# 32-byte word: OpenZeppelin `SignatureChecker` accepts only `returndata.length >= 32` and a
# decoded `bytes32` equal to the padded magic. A wallet that answers with 4 raw bytes, or with
# the magic followed by junk, is *not* compliant and is rejected here as well, so the merchant
# never relays a charge the contract would refuse.
ERC1271_WORD = ERC1271_MAGIC + b"\x00" * 28
ERC1271_GAS = 100_000  # a staticcall from the contract is gas-bounded; the pre-check is too


def _typed_digest(data: dict) -> bytes:
    """The 32-byte EIP-712 digest a wallet signs for a `full_message` typed-data dict."""
    message = encode_typed_data(full_message=data)
    return tab402.Web3.keccak(b"\x19" + message.version + (message.header or b"") + message.body)


def _erc1271_ok(w3, tab, session_id: int, payee: str, amount: int, order_id: bytes, deadline: int,
                memo: bytes, wallet: str, signature: str) -> bool:
    """True when a contract wallet (Safe, ERC-4337 account, PQ wallet) approves this digest.

    `SpendTab.charge` accepts ERC-1271 signers through OpenZeppelin `SignatureChecker`; the
    merchant has to agree, so a contract session key is verified the same way on chain.
    """
    try:
        digest = tab.functions.chargeDigest(session_id, payee, amount, order_id, deadline, memo).call()
        raw = bytes.fromhex(signature.removeprefix("0x"))
        selector = w3.keccak(text="isValidSignature(bytes32,bytes)")[:4]
        data = selector + abi_encode(["bytes32", "bytes"], [digest, raw])
        out = w3.eth.call({"to": w3.to_checksum_address(wallet), "data": data, "gas": ERC1271_GAS})
    except Exception:
        return False
    return len(out) >= 32 and bytes(out[:32]) == ERC1271_WORD


def _refetch_ok(w3, tab, header: str | None, session_id: int, order_id: bytes, session_key: str) -> bool:
    """True when the caller proves it still holds the session key for this settled order.

    The `charge` signature is public chain data, so a stored body is never released on the strength
    of it. The caller signs a short-lived `Refetch(sessionId, orderId, issuedAt)` message instead;
    an EOA key is recovered, a contract wallet is asked through ERC-1271, exactly like a charge.
    """
    if not header:
        return False
    try:
        payload = json.loads(base64.b64decode(header))
        issued_at = int(payload["issuedAt"])
        signature = str(payload["signature"])
        if payload.get("orderId") and str(payload["orderId"]).lower() != "0x" + bytes(order_id).hex():
            return False
        if payload.get("sessionId") is not None and int(payload["sessionId"]) != int(session_id):
            return False
    except Exception:
        return False
    if abs(int(time.time()) - issued_at) > REFETCH_TTL:
        return False
    try:
        data = tab402.refetch_typed_data(
            TAB_ADDRESS, int(w3.eth.chain_id), int(session_id), order_id, issued_at
        )
    except Exception:
        return False
    try:
        signer = Account.recover_message(encode_typed_data(full_message=data), signature=signature)
        if signer and signer.lower() == session_key.lower():
            return True
    except Exception:
        pass
    # a contract session key has no EOA to recover: ask it the ERC-1271 way, about the digest the
    # wallet actually signs (keccak(0x19 ‖ version ‖ header ‖ body) — NOT `SignableMessage.body`,
    # which is only the encoded body; a wallet would reject every refetch proof otherwise)
    try:
        digest = _typed_digest(data)
        raw = bytes.fromhex(signature.removeprefix("0x"))
        selector = w3.keccak(text="isValidSignature(bytes32,bytes)")[:4]
        data_bytes = selector + abi_encode(["bytes32", "bytes"], [digest, raw])
        out = w3.eth.call({"to": w3.to_checksum_address(session_key), "data": data_bytes, "gas": ERC1271_GAS})
    except Exception:
        return False
    return len(out) >= 32 and bytes(out[:32]) == ERC1271_WORD


def _short(exc: Exception | str) -> str:
    """Keep RPC error text useful but bounded and single-line."""
    text = " ".join(str(exc).split())
    return text[:MAX_DETAIL]


def _warn(fmt: str, *args) -> None:
    """Say out loud that something money-relevant did not go as planned."""
    sys.stderr.write("[tab402] WARN " + (fmt % args) + "\n")


def _quote_store_path() -> Path:
    """Where settled/claimed orders live across restarts (override with TAB402_STATE_DIR)."""
    base = Path(os.environ.get("TAB402_STATE_DIR") or (Path(__file__).resolve().parent.parent / ".tab402-state"))
    return base / "quotes.json"


class Quotes:
    """Order ids this merchant issued, bound to the resource they were quoted for.

    The contract already refuses to settle the same order id twice, but it has no idea which
    resource the payment was bought for. Remembering the quote here closes that gap and stops a
    client from inventing its own order id or reusing one across endpoints.

    This file is the merchant's only memory of money that moved, so a write failure is never
    swallowed: a claim that cannot be written down is rolled back and refused *before* anything is
    charged (`claim`), and the records written after a charge is on chain keep the sale recoverable
    and are reported through `health()` instead of disappearing into an `except: pass`.
    """

    MAX_ENTRIES = 4096

    def __init__(self, path: Path | None = None) -> None:
        self._lock = threading.Lock()
        self._quotes: dict[str, dict] = {}
        self._path = path if path is not None else _quote_store_path()
        self.last_error: str | None = None
        self._load()

    # -- durability -----------------------------------------------------
    # Only orders that were actually used are persisted: a quote that was merely issued is worth
    # nothing to a restarted server (the buyer can ask for another 402), but a *claimed* or
    # *settled* order must survive a restart, or money moved and the data would be lost.
    def _load(self) -> None:
        try:
            if not self._path.exists():
                return
            raw = json.loads(self._path.read_text())
            if not isinstance(raw, dict):
                raise ValueError("quote store is not a JSON object")
            now = int(time.time())
            fresh = {
                order_id: q for order_id, q in raw.items()
                if isinstance(q, dict) and q.get("expiresAt", 0) > now
            }
        except Exception as exc:
            # A damaged store is kept aside, never overwritten: until now it may be the only record
            # of a charge that already settled. The next write starts a new file.
            self.last_error = _short(exc)
            _warn("quote store %s could not be read (%s); keeping it aside as a .corrupt file",
                  self._path, self.last_error)
            try:
                self._path.replace(self._path.with_name(f"{self._path.name}.corrupt-{int(time.time())}"))
            except OSError:
                pass
            return
        self._quotes = fresh

    def _save(self) -> None:
        """Write the used/settled entries atomically. Called with `self._lock` held.

        Raises `StoreError` on a failed write. A claimed order that never reached the disk is
        forgotten by a restart, so the caller has to decide what the failure means: before any
        money moved that is a refusal (`claim`), after it is a warning (`_save_after_payment`).
        """
        # `durable` is a property of this process's memory, not of the file: the copy on disk is by
        # definition the one that survived, so writing the flag would only record a stale fault.
        payload = {
            k: {kk: vv for kk, vv in v.items() if kk != "durable"}
            for k, v in self._quotes.items() if v.get("used") or v.get("result") or v.get("tx")
        }
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._path.with_suffix(".tmp")
            tmp.write_text(json.dumps(payload))
            tmp.replace(self._path)
        except Exception as exc:
            self.last_error = _short(exc)
            raise StoreError(self.last_error) from exc
        try:
            self._path.chmod(0o600)
        except OSError:
            pass
        self.last_error = None
        # the write covered every entry it serialized, so none of them is memory-only any more
        for key in payload:
            if key in self._quotes:
                self._quotes[key]["durable"] = True

    def _save_after_payment(self, order_id: str, what: str) -> None:
        """Persist a fact about a charge that is already on chain.

        A write failure here must not fail the delivery — the money moved, so withholding the data
        would be worse than a lost cache — but it must not be silent either: it is logged, flagged
        on the entry as `durable: False`, and surfaced by `health()` (a later successful save clears
        the flag again, in `_save`).
        """
        try:
            self._save()
        except StoreError as exc:
            if order_id in self._quotes:
                self._quotes[order_id]["durable"] = False
            _warn("could not persist the %s of order %s (%s); serving it from memory and falling "
                  "back to the chain for recovery", what, order_id[:12], exc)

    def issue(self, resource: str, price: int, ttl: int) -> str:
        now = int(time.time())
        with self._lock:
            # only expired quotes are ever dropped: evicting a live one would break a buyer
            # that is in the middle of paying
            for k in [k for k, v in self._quotes.items() if v["expiresAt"] <= now]:
                self._quotes.pop(k, None)
            if len(self._quotes) >= self.MAX_ENTRIES:
                raise RoomError()
            order_id = "0x" + secrets.token_bytes(32).hex()
            self._quotes[order_id] = {"resource": resource, "price": price, "expiresAt": now + ttl, "used": False}
        return order_id

    def check(self, order_id: str, resource: str, price: int) -> tuple[bool, str]:
        """Cheap validation used before any chain call."""
        now = int(time.time())
        with self._lock:
            q = self._quotes.get(order_id)
            if q is None:
                return False, "order id was not issued by this merchant"
            if q["resource"] != resource:
                return False, "this order id was quoted for another resource"
            if q["price"] != price:
                return False, "this order id was quoted at another price"
            if q["used"]:
                return False, "order id already settled"
            if q["expiresAt"] <= now:
                self._quotes.pop(order_id, None)
                return False, "quote expired, ask for a fresh 402"
            return True, ""

    def claim(self, order_id: str, resource: str, price: int, session_id: int | None = None) -> tuple[bool, str]:
        """Reserve a quote for settlement. Returns (ok, reason).

        Raises `StoreError` when the reservation cannot be written: the claim is rolled back first,
        so a caller that sees the error knows no money moved and the quote is exactly as it was.
        """
        now = int(time.time())
        with self._lock:
            q = self._quotes.get(order_id)
            if q is None:
                return False, "order id was not issued by this merchant"
            if q["resource"] != resource:
                return False, "this order id was quoted for another resource"
            if q["price"] != price:
                return False, "this order id was quoted at another price"
            if q["used"]:
                return False, "order id already settled"
            if q["expiresAt"] <= now:
                self._quotes.pop(order_id, None)
                return False, "quote expired, ask for a fresh 402"
            expires_at = q["expiresAt"]
            had_session = "sessionId" in q
            prev_session = q.get("sessionId")
            q["used"] = True
            if session_id is not None:
                q["sessionId"] = int(session_id)  # who is paying: the only key that may read the body
            # a claim is followed by a broadcast that can take a minute: do not let a concurrent
            # issue() evict the in-flight quote on its original 240 s expiry
            q["expiresAt"] = max(q["expiresAt"], now + IN_FLIGHT_TTL)
            try:
                self._save()
            except StoreError:
                # nothing has been charged yet. Put the quote back exactly as it was: a reservation
                # a restart cannot see would make the buyer's retry look like a brand new payment.
                q["used"] = False
                q["expiresAt"] = expires_at
                if had_session:
                    q["sessionId"] = prev_session
                else:
                    q.pop("sessionId", None)
                raise
            return True, ""
    def note_tx(self, order_id: str, tx_hash: str) -> None:
        """Remember the hash of a transaction that is being broadcast right now.

        Called between signing and sending, so it must never raise: the transaction is about to
        leave whatever happens to this file, and a store hiccup must not abort a payment.
        """
        with self._lock:
            q = self._quotes.get(order_id)
            if q is not None:
                q["tx"] = tx_hash
                q["expiresAt"] = max(q["expiresAt"], int(time.time()) + RECONCILE_TTL)
                self._save_after_payment(order_id, "broadcast")

    def pending_tx(self, order_id: str) -> str | None:
        with self._lock:
            q = self._quotes.get(order_id)
            return q.get("tx") if q else None

    def release(self, order_id: str) -> None:
        with self._lock:
            q = self._quotes.get(order_id)
            if q is not None:
                q["used"] = False
                q.pop("tx", None)  # the old broadcast is not this attempt's
                q.pop("settled", None)
                self._save_after_payment(order_id, "release")

    # settled payments are kept so a retry after a lost response returns the original result
    def remember(self, order_id: str, body: dict, receipt: dict, signature: str = "",
                 session_id: int | None = None) -> None:
        with self._lock:
            q = self._quotes.get(order_id)
            if q is not None:
                q["result"] = {"body": body, "receipt": receipt, "sig": _sig_hash(signature)}
                q["settled"] = receipt
                if session_id is not None:
                    q["result"]["sessionId"] = int(session_id)
                q.pop("tx", None)
                # a settled payment must still be answerable after the quote TTL
                q["expiresAt"] = max(q["expiresAt"], int(time.time()) + RECONCILE_TTL)
                self._save_after_payment(order_id, "settled answer")

    def remember_settlement(self, order_id: str, receipt: dict, signature: str = "",
                            session_id: int | None = None) -> None:
        """Record that `order_id` settled, *before* the paid body exists.

        The body is assembled from an RPC read that can fail. Writing the receipt first is what
        makes such a failure recoverable: the order stays settled, the transaction is no longer
        "pending", and `_rebuild_from_chain` can deliver the sale later instead of the buyer being
        told nothing was paid (which is how a paid order turns into a second charge).
        """
        with self._lock:
            q = self._quotes.get(order_id)
            if q is None:
                return
            q["used"] = True
            q["settled"] = receipt
            q["sigHash"] = _sig_hash(signature)
            if session_id is not None:
                q["sessionId"] = int(session_id)
            q.pop("tx", None)
            q["expiresAt"] = max(q["expiresAt"], int(time.time()) + RECONCILE_TTL)
            self._save_after_payment(order_id, "settlement")

    def adopt(self, order_id: str, receipt: dict, resource: str, price: int, session_id: int) -> bool:
        """Write down a sale the chain proves but this store had no record of.

        Called only from `_rebuild_from_chain` after `receiptOf` showed this merchant was paid.
        The entry matters: it binds the order to the resource it was redeemed for, so one payment
        cannot then be used to read a second resource, and a later retry answers from the cache.
        Returns False when the order is already bound to a *different* resource — two recoveries of
        the same receipt racing for two endpoints must not both deliver.
        """
        with self._lock:
            existing = self._quotes.get(order_id)
            if existing is not None:
                # same resource *and* same paying session: a recovery may not take over another
                # session's sale (nor let a retry of the first one fail later)
                return (existing.get("resource") == resource
                        and (existing.get("sessionId") is None
                             or int(existing["sessionId"]) == int(session_id)))
            self._quotes[order_id] = {
                "resource": resource,
                "price": int(price),
                "used": True,
                "sessionId": int(session_id),
                "expiresAt": int(time.time()) + RECONCILE_TTL,
                "settled": receipt,
                "adopted": True,  # the resource came from this recovery, not from a quote
            }
            self._save_after_payment(order_id, "recovered settlement")
            return True

    def health(self) -> dict:
        """What `/healthz` says about the store: are money records actually reaching the disk?"""
        with self._lock:
            return {
                "ok": self.last_error is None,
                "lastError": self.last_error,
                "entries": len(self._quotes),
                "notDurable": sum(1 for v in self._quotes.values() if v.get("durable") is False),
            }

    def entry(self, order_id: str) -> dict | None:
        """The stored record for an order (resource, price, who paid, whether it was claimed)."""
        with self._lock:
            q = self._quotes.get(order_id)
            return dict(q) if q else None

    def recall_any(self, order_id: str, resource: str) -> dict | None:
        """A settled result for this order and resource, with no signature check.

        Used only after the caller proved it holds the session key with a fresh `Refetch` proof
        (see `_redownload`); the order id + resource binding is still enforced here.
        """
        with self._lock:
            q = self._quotes.get(order_id)
            if q is None or q["resource"] != resource:
                return None
            return q.get("result")

    def recall(self, order_id: str, resource: str, signature: str | None = None) -> dict | None:
        """The stored answer for a retry of the *same* signed payment, or None.

        The order id and the resource are public (the id is an indexed topic in `Charged`), so a
        cached body is only handed back when the caller also presents the exact signature that
        paid for it. Without this, anyone reading the chain could read the paid data for free
        for the lifetime of the quote.
        """
        with self._lock:
            q = self._quotes.get(order_id)
            if q is None or q["resource"] != resource:
                return None
            result = q.get("result")
            if result is None or signature is None:
                return None
            if result.get("sig") != _sig_hash(signature):
                return None
            return result


CHALLENGE_MAX = 120  # new quotes per address per window
CHALLENGE_WINDOW = 60
DEMO_BUY_MAX = 20     # demo purchases per client per window (a purchase spends real testnet funds)
DEMO_BUY_WINDOW = 3600
# The visitor path: the demo owner opens a small session for the address a visitor connected, so
# that person can sign charges with their own wallet and needs no test tokens and no gas.
DEMO_SESSION_MAX = int(os.environ.get("DEMO_SESSION_MAX", "3"))      # sessions per visitor per hour
DEMO_SESSION_CAP = int(os.environ.get("DEMO_SESSION_CAP", "300000"))  # 0.30 tUSD8 per visitor session
DEMO_SESSION_FLOOR = int(os.environ.get("DEMO_SESSION_FLOOR", "600000"))  # keep the tab above 0.60
_RL: dict[str, tuple[int, int]] = {}
_RL_LOCK = threading.Lock()


_EXPORT_CACHE: dict[str, tuple[float, list[dict], list[dict]]] = {}
_EXPORT_LOCK = threading.Lock()
_EXPORT_TTL = 30.0


def _tab_logs(address: str, from_block: int | None = None, to_block: int | None = None) -> tuple[list[dict], list[dict]]:
    """Every `Charged` and `FeePaid` row of one tab, scanned in windows that public RPCs accept.

    A judge clicking "download" on a stranger's tab is a read of that tab's own logs, not of ours,
    so it cannot use the demo tab's forward cursor. The address is in the cache key; the TTL is
    short because an export is expected to include the charge that just settled.
    """
    key = f"{address.lower()}:{from_block}:{to_block}"
    now = time.time()
    with _EXPORT_LOCK:
        hit = _EXPORT_CACHE.get(key)
        if hit and now - hit[0] < _EXPORT_TTL:
            return hit[1], hit[2]
    if CHAIN is None:
        raise RuntimeError("chain not ready")
    tab = CHAIN.w3.eth.contract(address=tab402.Web3.to_checksum_address(address), abi=_tab_abi())
    latest = int(to_block if to_block is not None else CHAIN.w3.eth.block_number)
    start = int(from_block) if from_block is not None else (DEPLOY_BLOCK if DEPLOY_BLOCK > 0 else max(0, latest - 50_000))
    charges: list[dict] = []
    fees: list[dict] = []
    # public RPCs cap `eth_getLogs` ranges (this one at 1,000 blocks); walk in windows and halve
    # the window on a range error instead of failing the whole export.
    step = 1_000
    first = start
    while first <= latest:
        last = min(first + step - 1, latest)
        try:
            charges.extend(tab402.charged_events(tab, from_block=first, to_block=last))
            fees.extend(tab402.fee_paid_logs(tab, from_block=first, to_block=last))
        except Exception:
            if step > 100:
                step //= 2
                latest_step = min(first + step - 1, latest)
                charges.extend(tab402.charged_events(tab, from_block=first, to_block=latest_step))
                fees.extend(tab402.fee_paid_logs(tab, from_block=first, to_block=latest_step))
                last = latest_step
            else:
                raise
        first = last + 1
    with _EXPORT_LOCK:
        _EXPORT_CACHE[key] = (now, charges, fees)
    return charges, fees


def _client_ip(handler) -> str:
    """The address to rate-limit on, seen through the reverse proxy in front of the demo.

    Behind nginx every request arrives from 127.0.0.1, so limiting on that would let one client
    exhaust the budget of every other visitor. Cloudflare puts the real address in
    `CF-Connecting-IP`; nginx adds `X-Forwarded-For`; otherwise use the socket address.
    """
    if handler.client_address and handler.client_address[0] not in ("127.0.0.1", "::1"):
        return handler.client_address[0]
    def valid(value: str) -> bool:
        try:
            ipaddress.ip_address(value)
            return True
        except ValueError:
            return False

    cf = (handler.headers.get("CF-Connecting-IP") or "").strip()
    if cf and valid(cf):
        return cf
    xff = handler.headers.get("X-Forwarded-For") or ""
    parts = [p.strip() for p in xff.split(",") if p.strip()]
    # the rightmost entry is the one our own proxy appended; the leftmost is client-controlled
    for candidate in reversed(parts):
        if valid(candidate):
            return candidate
    return handler.client_address[0] if handler.client_address else "?"


def _demo_buy_rate_ok(ip: str) -> bool:
    return _challenge_rate_ok("buy:" + ip, limit=DEMO_BUY_MAX, window=DEMO_BUY_WINDOW)


def _demo_session_rate_ok(ip: str) -> bool:
    return _challenge_rate_ok("session:" + ip, limit=DEMO_SESSION_MAX, window=DEMO_BUY_WINDOW)


def _challenge_rate_ok(ip: str, limit: int = CHALLENGE_MAX, window: int = CHALLENGE_WINDOW) -> bool:
    """A 402 hands out a quote that lives for minutes: without a limit, a few thousand requests
    would fill the store and lock every real buyer out."""
    now = int(time.time())
    with _RL_LOCK:
        if len(_RL) > 8192:
            _RL.clear()
        start, n = _RL.get(ip, (now, 0))
        if now - start >= window:
            start, n = now, 0
        n += 1
        _RL[ip] = (start, n)
        return n <= limit


def _eip712_template() -> dict:
    """Domain and types for the `Charge` a browser wallet signs with eth_signTypedData_v4.

    Taken from the same `tab402.typed_data` the Python SDK signs, so a wallet signature and an SDK
    signature are the same bytes. The message is left to the caller: it holds the order id, the
    amount and the deadline from the challenge.
    """
    data = tab402.typed_data(TAB_ADDRESS, CHAIN_ID, 0, MERCHANT_ADDRESS, 0, b"\x00" * 32, 0)
    return {
        "domain": data["domain"],
        "types": {"Charge": data["types"]["Charge"]},
        "primaryType": "Charge",
    }


class RoomError(Exception):
    """Too many live quotes; the caller should retry rather than evict someone else's."""


class StoreError(RuntimeError):
    """The quote store could not be written, so a claim would not survive a restart."""


QUOTES = Quotes()


_DATASET_CACHE: dict[str, tuple[float, dict]] = {}
_DATASET_LOCK = threading.Lock()
TRANSFER_TOPIC = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"


def _token_flow(blocks: int = 400) -> dict:
    """Real tUSD8 flow on chain 44005, read from the token's Transfer logs."""
    assert CHAIN is not None
    latestframe = CHAIN.w3.eth.block_number
    start = max(0, latestframe - blocks)
    try:
        logs = CHAIN.w3.eth.get_logs({
            "address": tab402.Web3.to_checksum_address(tab402.TUSD8),
            "fromBlock": start,
            "toBlock": latestframe,
            "topics": [TRANSFER_TOPIC],
        })
    except Exception:
        logs = []
    volume = 0
    senders = set()
    for log in logs:
        data = log["data"]
        raw = data.hex() if hasattr(data, "hex") else str(data).removeprefix("0x")
        try:
            volume += int(raw[:64], 16)
        except (ValueError, IndexError):
            continue
        topics = log.get("topics") or []
        if len(topics) >= 2:
            senders.add(str(topics[1].hex() if hasattr(topics[1], "hex") else topics[1])[-40:])
    head = CHAIN.w3.eth.get_block(latestframe)
    prev = CHAIN.w3.eth.get_block(max(0, latestframe - 20))
    span = max(1, latestframe - max(0, latestframe - 20))
    return {
        "fromBlock": start,
        "toBlock": latestframe,
        "transfers": len(logs),
        "volume": str(volume),
        "volumeTusd8": tab402.fmt(volume),
        "uniqueSenders": len(senders),
        "gasPriceWei": str(CHAIN.w3.eth.gas_price),
        "secondsPerBlock": round((head["timestamp"] - prev["timestamp"]) / span, 2),
        "headTimestamp": int(head["timestamp"]),
    }


def dataset(path: str, session_id: int | None = None) -> dict:
    """The paid resource. Everything here is read from chain 44005, not generated.

    The three endpoints are real analytics a paying agent could act on: token flow over recent
    blocks, how healthy settlement is right now, and how long the caller's own budget will last at
    its current burn rate.
    """
    key = f"{path}:{session_id}"
    now = time.time()
    with _DATASET_LOCK:
        hit = _DATASET_CACHE.get(key)
        if hit and now - hit[0] < 20:
            return hit[1]
    assert CHAIN is not None
    as_of = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    if path.endswith("market-signal"):
        try:
            flow = _token_flow()
        except Exception as exc:
            flow = {"unavailable": _short(exc)}
        out = {"source": "chain 44005 · tUSD8 Transfer logs", **flow, "as_of": as_of}
    elif path.endswith("sentiment"):
        try:
            flow = _token_flow(blocks=200)
        except Exception as exc:
            flow = {"transfers": 0, "volumeTusd8": "0", "secondsPerBlock": None, "unavailable": _short(exc)}
        receipts = CHAIN.receipts() if CHAIN else []
        out = {
            "source": "chain 44005 · settlement health",
            "transfers200": flow["transfers"],
            "volume200Tusd8": flow["volumeTusd8"],
            "secondsPerBlock": flow["secondsPerBlock"],
            "tabCharges": len(receipts),
            "tabVolumeTusd8": tab402.fmt(sum(int(r.get("amount", 0)) for r in receipts)),
            "tabBalanceTusd8": tab402.fmt(CHAIN.balance()),
            "as_of": as_of,
        }
    else:  # forecast: the caller's own runway
        if session_id is None:
            out = {"source": "chain 44005 · budget runway", "sessionId": None, "note": "pay from a session to get a runway", "as_of": as_of}
        else:
            s_row = tab402.session(CHAIN.tab, session_id)  # live: a cached row can hide an epoch rollover
            window_left, total_left, per_charge = tab402.remaining(CHAIN.tab, session_id)
            epoch = max(1, int(s_row["epochLength"]))
            elapsed = max(1, min(epoch, int(time.time()) - int(s_row["windowStart"])))
            spent = int(s_row["windowSpent"])
            burn = spent / elapsed if spent else 0.0
            hours_left = (total_left / burn / 3600) if burn > 0 else None
            out = {
                "source": "chain 44005 · this session's budget",
                "sessionId": int(session_id),
                "windowLeftTusd8": tab402.fmt(window_left),
                "lifetimeLeftTusd8": tab402.fmt(total_left),
                "perChargeCapTusd8": tab402.fmt(per_charge),
                "burnPerHourTusd8": tab402.fmt(int(burn * 3600)),
                "runwayHours": round(hours_left, 1) if hours_left is not None else None,
                "expiresAt": int(s_row["expiresAt"]),
                "as_of": as_of,
            }
    with _DATASET_LOCK:
        _DATASET_CACHE[key] = (now, out)
    return out


class Chain:
    """Thin cache around the tab contract, shared by the handler threads."""

    def __init__(self) -> None:
        self.w3 = tab402.connect(RPC_URL)
        self.tab = self.w3.eth.contract(
            address=tab402.Web3.to_checksum_address(TAB_ADDRESS), abi=tab402.artifact("SpendTab").abi
        )
        self.relayer = self.w3.eth.account.from_key(MERCHANT_KEY)
        self.lock = threading.Lock()
        self._receipts: list[dict] = []
        self._receipts_at = 0.0
        self._receipt_cursor: int | None = None  # the last block the event scan reached
        self._fees: list[dict] = []
        self._fees_at = 0.0
        self._fee_cursor: int | None = None
        self._receipts_lock = threading.Lock()
        self._snapshot: dict | None = None
        self._snapshot_at = 0.0
        self._snapshot_lock = threading.Lock()
        self._rows: dict[int, tuple[float, dict]] = {}
        self._rows_lock = threading.Lock()

    def invalidate(self) -> None:
        """Drop the cached snapshot and receipt log: a settlement just changed both."""
        with self._receipts_lock:
            self._receipts_at = 0.0
            self._fees_at = 0.0
        with self._snapshot_lock:
            self._snapshot = None
            self._snapshot_at = 0.0
        self.invalidate_rows()
        with _DATASET_LOCK:
            _DATASET_CACHE.clear()

    def session_row(self, sid: int, ttl: float = 30.0) -> dict:
        """One session's state, cached briefly: a page poll must not re-read every session."""
        now = time.time()
        with self._rows_lock:
            hit = self._rows.get(sid)
            if hit and now - hit[0] < ttl:
                return hit[1]
        s = tab402.session(self.tab, sid)
        window_left, total_left, per_charge_left = tab402.remaining(self.tab, sid)
        s["remaining"] = {"window": window_left, "total": total_left, "perCharge": per_charge_left}
        s["status"] = tab402.status(self.tab, sid)
        # a revoked, blocked or expired session can never change again: keep it until a mutation
        st = s["status"]
        terminal = (not st.get("live") and (s.get("active") is False or int(st.get("code", 0)) in (1, 2)))
        with self._rows_lock:
            self._rows[sid] = (now if not terminal else now + 86400 * 365, s)
        return s

    def invalidate_rows(self, sid: int | None = None) -> None:
        with self._rows_lock:
            if sid is None:
                self._rows.clear()
            else:
                self._rows.pop(sid, None)

    def session_count(self) -> int:
        return int(self.tab.functions.sessionCount().call())

    def balance(self) -> int:
        return int(self.tab.functions.balance().call())

    def _page_logs(self, read, start: int, end: int) -> tuple[list[dict], int]:
        """Read a log over a block range the RPC will accept, window by window.

        Returns the rows and the last block actually read, so a caller that hits an error mid-page
        does not advance past it.

        QDay's RPC refuses a `getLogs` range wider than 1,000 blocks. Asking for the whole history
        at once therefore fails, and then costs ~600 sequential calls to page through - which is
        what used to make the site slow for every visitor whenever a cache entry expired.
        """
        out: list[dict] = []
        cursor = max(0, start)
        while cursor <= end:
            stop = min(cursor + 900, end)
            try:
                out.extend(read(from_block=cursor, to_block=stop))
            except Exception:
                # Stop here and report where we got to: the caller keeps that as its cursor, so the
                # blocks this window covered are read again next time rather than silently dropped.
                break
            cursor = stop + 1
        return out, min(cursor - 1, end)

    def receipts(self, ttl: float = 5.0) -> list[dict]:
        """Cached charge log, scanned forward instead of from the deploy block every time.

        `/api/state` is polled every few seconds by every viewer, so a full re-scan per poll (600
        RPC calls) is not an option: the cursor below keeps the rows already found and reads only
        the blocks mined since.
        """
        now = time.time()
        with self._receipts_lock:
            if self._receipts_at and now - self._receipts_at < ttl:
                return self._receipts
            rows = list(self._receipts)
            cursor = self._receipt_cursor
        latest = int(self.w3.eth.block_number)
        read = lambda **kw: tab402.charged_events(self.tab, **kw)  # noqa: E731
        if cursor is None:
            start = DEPLOY_BLOCK if DEPLOY_BLOCK > 0 else max(0, latest - 20_000)
            rows, cursor = self._page_logs(read, start, latest)
        elif latest > cursor:
            new_rows, cursor = self._page_logs(read, cursor + 1, latest)
            rows += new_rows
        with self._receipts_lock:
            self._receipts = rows
            self._receipts_at = now
            self._receipt_cursor = cursor
        return rows

    def fees(self, ttl: float = 5.0) -> list[dict]:
        """Cached FeePaid log, scanned forward like `receipts()`."""
        now = time.time()
        with self._receipts_lock:
            if self._fees_at and now - self._fees_at < ttl:
                return self._fees
            rows = list(self._fees)
            cursor = self._fee_cursor
        latest = int(self.w3.eth.block_number)
        read = lambda **kw: tab402.fee_paid_logs(self.tab, **kw)  # noqa: E731
        if cursor is None:
            start = DEPLOY_BLOCK if DEPLOY_BLOCK > 0 else max(0, latest - 20_000)
            rows, cursor = self._page_logs(read, start, latest)
        elif latest > cursor:
            new_rows, cursor = self._page_logs(read, cursor + 1, latest)
            rows += new_rows
        with self._receipts_lock:
            self._fees = rows
            self._fees_at = now
            self._fee_cursor = cursor
        return rows

    def fee_view(self) -> dict:
        """Rate, payee and what has been collected so far, read from the contract and its logs."""
        tab = self.tab
        bps = int(tab.functions.feeBps().call())
        facilitator = tab.functions.facilitator().call()
        rows = self.fees()
        collected = sum(int(r["fee"]) for r in rows)
        return {
            "bps": bps,
            "percent": bps / 100,
            "facilitator": facilitator,
            "collected": collected,
            "collectedTusd8": tab402.fmt(collected),
            "charges": len(rows),
        }

    def is_registered(self, payee: str) -> bool | None:
        """Ask the tab's payee registry whether an address is a registered agent (None if no registry)."""
        address = self.tab.functions.payeeRegistry().call()
        if int(address, 16) == 0:
            return None
        registry = self.w3.eth.contract(
            address=tab402.Web3.to_checksum_address(address), abi=tab402.artifact("PayeeRegistry").abi
        )
        return bool(registry.functions.isRegistered(tab402.Web3.to_checksum_address(payee)).call())

    def registry_view(self) -> dict:
        """The payee registry the tab consults, and whether the merchant itself is registered."""
        address = self.tab.functions.payeeRegistry().call()
        out = {"address": address, "enforced": int(address, 16) != 0, "merchantRegistered": None}
        if out["enforced"]:
            registry = self.w3.eth.contract(
                address=tab402.Web3.to_checksum_address(address), abi=tab402.artifact("PayeeRegistry").abi
            )
            try:
                out["merchantRegistered"] = bool(registry.functions.isRegistered(MERCHANT_ADDRESS).call())
            except Exception as exc:
                out["error"] = _short(exc)
        return out

    def menu_view(self, ttl: float = 15.0) -> dict:
        """The merchant's published menu, read from the tab rather than from this file.

        `enforced` is the tab's own flag; each row is what the contract holds for that resource, and
        `matches` says whether it equals the price this server would quote. A row that does not
        match is a price the contract would refuse to settle, so the server stops quoting it
        instead of taking a payment it cannot honour.
        """
        now = time.time()
        cached = getattr(self, "_menu", None)
        if cached and now - cached[0] < ttl:
            return cached[1]
        enforced = bool(self.tab.functions.priceListEnforced().call())
        entries = []
        for path, meta in RESOURCES.items():
            try:
                amount, active, updated_at = self.tab.functions.priceOf(
                    tab402.Web3.to_checksum_address(MERCHANT_ADDRESS), tab402.resource_memo(path)
                ).call()
            except Exception as exc:  # a tab deployed before v3 has no menu at all
                cached = (now, {"enforced": False, "supported": False, "entries": [], "error": _short(exc)})
                self._menu = cached
                return cached[1]
            entries.append({
                "path": path,
                "price": int(amount),
                "priceHuman": tab402.fmt(int(amount)),
                "published": bool(active) and int(amount) > 0,
                "matches": bool(active) and int(amount) == int(meta["price"]),
                "updatedAt": int(updated_at),
            })
        out = {
            "enforced": enforced,
            "supported": True,
            "payee": MERCHANT_ADDRESS,
            "entries": entries,
            "inSync": all(e["matches"] for e in entries) if enforced else True,
        }
        self._menu = (now, out)
        return out

CHAIN: Chain | None = None


_REFRESH_LOCK = threading.Lock()
_REFRESHING = False


def refresh_state_async() -> None:
    """Rebuild the snapshot in the background right after a mutation.

    A rebuild reads every session from the chain (~6-9 s with a dozen sessions); doing it here means
    the next page poll gets the new numbers instead of waiting for a cold build of its own. Only one
    rebuild runs at a time: a page polled by several viewers must not spawn a thread per poll while
    the snapshot is still stale.
    """
    global _REFRESHING
    with _REFRESH_LOCK:
        if _REFRESHING:
            return
        _REFRESHING = True

    def work() -> None:
        global _REFRESHING
        try:
            # Build directly: state() would answer from the stale snapshot it is meant to replace.
            if CHAIN is None:
                return
            snap = _build_state()
            with CHAIN._snapshot_lock:
                CHAIN._snapshot = snap
                CHAIN._snapshot_at = time.time()
            _save_state_cache(snap)  # a restart must serve this one, not the boot-time copy
        except Exception:
            pass
        finally:
            with _REFRESH_LOCK:
                _REFRESHING = False

    threading.Thread(target=work, daemon=True).start()


def _state_cache_path() -> Path:
    return Path(os.environ.get("TAB402_STATE_DIR", str(ROOT / ".tab402-state"))) / "state-snapshot.json"


def _save_state_cache(snap: dict) -> None:
    """Keep the last good page snapshot on disk.

    A restart (a deploy, a crash, `Restart=always`) used to meet the first visitor with a cold
    cache and a scan of every Charged receipt. The previous snapshot is a minute stale at worst and
    is served while the fresh one builds, so a restarted demo never looks broken.
    """
    try:
        path = _state_cache_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(snap))
        tmp.replace(path)
    except Exception as exc:
        _warn("could not persist the state cache: %s", _short(exc))


def _load_state_cache() -> dict | None:
    try:
        path = _state_cache_path()
        if not path.exists():
            return None
        snap = json.loads(path.read_text())
        return snap if isinstance(snap, dict) and "sessions" in snap else None
    except Exception:
        return None


def state() -> dict:
    """Whole-page snapshot, cached: the dashboard polls it every few seconds per viewer and each
    build costs a handful of RPC calls per session."""
    if CHAIN is None:
        raise RuntimeError("chain not ready")
    now = time.time()
    if CHAIN._snapshot is None:
        warm = _load_state_cache()
        if warm is not None and str(warm.get("tab", "")).lower() == TAB_ADDRESS.lower():
            with CHAIN._snapshot_lock:
                CHAIN._snapshot = warm
                CHAIN._snapshot_at = 0.0  # stale on purpose: a background rebuild follows
    with CHAIN._snapshot_lock:
        cached = CHAIN._snapshot
        age = now - CHAIN._snapshot_at if CHAIN._snapshot_at else 1e9
    if cached is not None:
        if age >= 12.0:
            refresh_state_async()  # serve what we have and rebuild behind the request
        return cached
    # A cold cache: exactly one build runs, and every request that arrives meanwhile waits for it
    # instead of starting a second scan of the same logs.
    with _STATE_BUILD_LOCK:
        with CHAIN._snapshot_lock:
            cached = CHAIN._snapshot
        if cached is not None:
            return cached
        snap = _build_state()
        with CHAIN._snapshot_lock:
            CHAIN._snapshot = snap
            CHAIN._snapshot_at = time.time()
        _save_state_cache(snap)
    return snap


def _build_state() -> dict:
    sessions = []
    for sid in range(1, CHAIN.session_count() + 1):
        sessions.append(CHAIN.session_row(sid))
    fee = CHAIN.fee_view()
    receipts = CHAIN.receipts()
    # One transaction may settle several charges, so a key alone is not enough: each fee row is
    # consumed once, matched to the first receipt with the same (tx, session, payee).
    pending = list(CHAIN.fees())
    merged = []
    for r in receipts:
        hit = next(
            (f for f in pending
             if str(f["txHash"]).lower() == str(r["txHash"]).lower()
             and int(f["sessionId"]) == int(r["sessionId"])
             and str(f["payee"]).lower() == str(r.get("payee", "")).lower()),
            None,
        )
        if hit is not None:
            pending.remove(hit)
        merged.append(
            {**r, **{k: hit[k] for k in ("fee", "merchantAmount", "facilitator")}}
            if hit else {**r, "fee": 0, "merchantAmount": int(r.get("amount", 0))}
        )
    receipts = merged
    return {
        "network": NETWORK,
        "chainId": CHAIN.w3.eth.chain_id,
        "rpc": "redacted" if any(part in RPC_URL for part in ("key=", "token=", "apikey")) else RPC_URL,
        "explorer": tab402.AEVUM_EXPLORER if CHAIN.w3.eth.chain_id == tab402.AEVUM_CHAIN_ID else "",
        "tab": TAB_ADDRESS,
        "token": tab402.TUSD8,
        "tokenSymbol": "tUSD8",
        "balance": CHAIN.balance(),
        "merchant": MERCHANT_ADDRESS,
        "merchantBalance": int(
            CHAIN.w3.eth.contract(
                address=tab402.Web3.to_checksum_address(tab402.TUSD8),
                abi=[
                    {
                        "name": "balanceOf",
                        "type": "function",
                        "stateMutability": "view",
                        "inputs": [{"name": "a", "type": "address"}],
                        "outputs": [{"name": "", "type": "uint256"}],
                    }
                ],
            ).functions.balanceOf(MERCHANT_ADDRESS).call()
        ),
        "resources": [
            {"path": p, **{k: v for k, v in r.items() if k != "price"}, "price": r["price"]} for p, r in RESOURCES.items()
        ],
        "sessions": sessions,
        "receipts": receipts[-50:],
        "receiptCount": len(receipts),
        "tabReceived": sum(int(r.get("merchantAmount", r.get("amount", 0))) for r in receipts),
        "fee": fee,
        "registry": CHAIN.registry_view(),
        "menu": CHAIN.menu_view(),
        "factory": FACTORY_ADDRESS or None,
        "publicBuy": bool(DEMO_MODE and PUBLIC_BUY),
        "serverTime": int(time.time()),
        "demoMode": DEMO_MODE,
    }


def receipt_split(tab, rc: dict, session_id: int, order_id: bytes, amount: int, payee: str = "") -> dict:
    """The fee side of a settlement: what the merchant netted, the tab's fee, and the stored receipt.

    Read from the transaction itself (FeePaid) and from the contract (receiptOf), so the numbers a
    buyer sees in the receipt header are the ones the chain holds.
    """
    fees = tab402.fee_paid_events(tab, rc)
    mine = next(
        (f for f in fees if int(f["sessionId"]) == int(session_id)
         and str(f["payee"]).lower() == str(payee).lower()),
        fees[0] if len(fees) == 1 else None,
    )
    fee = int(mine["fee"]) if mine else 0
    facilitator = mine["facilitator"] if mine else None
    try:
        r = tab.functions.receiptOf(int(session_id), order_id).call()
        on_chain = {
            "payee": r[0],
            "signer": r[1],
            "amount": str(r[2]),
            "fee": str(r[3]),
            "settledAt": int(r[4]),
        }
    except Exception as exc:
        on_chain = {"error": _short(exc)}
    return {
        "fee": str(fee),
        "merchantAmount": str(int(amount) - fee),
        "facilitator": facilitator,
        "receiptOnChain": on_chain,
    }


TX_RE = re.compile(r"^0x[0-9a-fA-F]{64}$")


def verify_receipt(tx_hash: str) -> dict:
    """Re-read one transaction from the chain — the check a judge can run without trusting us.

    Returns the receipt as the node reports it plus every `Charged` event it carries, decoded from
    the tab's own ABI. Nothing here comes from the merchant's cache or database.
    """
    if not TX_RE.match(tx_hash.strip()):
        raise ValueError("a transaction hash is 0x followed by 64 hex characters")
    assert CHAIN is not None
    tx_hash = tx_hash.strip().lower()
    rc = CHAIN.w3.eth.get_transaction_receipt(tx_hash)
    charges = []
    for ev in CHAIN.tab.events.Charged().process_receipt(rc):
        # a same-signature event from another contract must not be read as this tab's payment
        if str(ev.get("address", "")).lower() != TAB_ADDRESS.lower():
            continue
        a = dict(ev["args"])
        charges.append({
            "sessionId": int(a["sessionId"]),
            "payee": a["payee"],
            "amount": str(a["amount"]),
            "asset": "tUSD8",
            "assetAddress": tab402.TUSD8,
            "signer": a["signer"],
            "orderId": "0x" + a["orderId"].hex(),
            "memo": "0x" + a["memo"].hex(),
            "windowSpent": str(a["windowSpent"]),
            "totalSpent": str(a["totalSpent"]),
            "emittedBy": str(ev.get("address", "")),
        })
    fees = []
    for ev in CHAIN.tab.events.FeePaid().process_receipt(rc):
        if str(ev.get("address", "")).lower() != TAB_ADDRESS.lower():
            continue
        a = dict(ev["args"])
        fees.append({
            "sessionId": int(a["sessionId"]),
            "payee": a["payee"],
            "merchantAmount": str(a["merchantAmount"]),
            "fee": str(a["fee"]),
            "facilitator": a["facilitator"],
            "paired": False,
        })
    # Pair each settled charge with *its own* FeePaid event, in log order, not with the first fee
    # of the same session: one transaction may legitimately settle several charges.
    for c in charges:
        match = next(
            (f for f in fees if not f["paired"] and f["sessionId"] == c["sessionId"] and f["payee"] == c["payee"]),
            None,
        )
        if match is None:
            match = next((f for f in fees if not f["paired"] and f["sessionId"] == c["sessionId"]), None)
        if match is not None:
            match["paired"] = True
        c["fee"] = (match or {}).get("fee", "0")
        # The tab stores a receipt per settled order: re-read it from the contract, not from a log.
        try:
            r = CHAIN.tab.functions.receiptOf(
                c["sessionId"], bytes.fromhex(str(c["orderId"]).removeprefix("0x"))
            ).call()
            c["receiptOnChain"] = {
                "payee": r[0],
                "signer": r[1],
                "amount": str(r[2]),
                "fee": str(r[3]),
                "settledAt": int(r[4]),
            }
        except Exception as exc:
            c["receiptOnChain"] = {"error": _short(exc)}

    return {
        "chainId": CHAIN.w3.eth.chain_id,
        "network": NETWORK,
        "txHash": tx_hash,
        "explorer": tab402.explorer_tx(tx_hash) if CHAIN.w3.eth.chain_id == tab402.AEVUM_CHAIN_ID else "",
        "blockNumber": int(rc["blockNumber"]),
        "status": int(rc["status"]),
        "from": rc["from"],
        "to": rc["to"],
        "gasUsed": int(rc["gasUsed"]),
        "tab": TAB_ADDRESS,
        "isThisTab": str(rc["to"]).lower() == TAB_ADDRESS.lower(),
        "charges": charges,
        "fees": [{k: v for k, v in f.items() if k != "paired"} for f in fees],
        "verifiedAt": int(time.time()),
    }


# ---------------------------------------------------------------------------
# Read-only tab inspection: what an owner (or a judge) sees in the browser.
# Nothing here writes, signs or spends; every field is a `view` call on chain.
# ---------------------------------------------------------------------------

ADDRESS_RE = re.compile(r"^0x[0-9a-fA-F]{40}$")
TAB_SESSIONS_LIMIT = 48  # an inspector page must stay one cheap read, not a scan of a huge tab
_TAB_VIEWS: dict[str, tuple[float, dict]] = {}
_TAB_INFLIGHT: dict[str, threading.Event] = {}
_TAB_VIEW_LOCK = threading.Lock()
TAB_VIEW_TTL = 90.0     # a fresh read is reused this long (the demo tab is pre-warmed every minute)
TAB_VIEW_STALE = 300.0  # a stale read may still be served when a refresh fails
TAB_INFLIGHT_WAIT = 25.0
_TAB_ABI = None


def _tab_abi():
    global _TAB_ABI
    if _TAB_ABI is None:
        _TAB_ABI = tab402.artifact("SpendTab").abi
    return _TAB_ABI


def _label_text(hexstr: str) -> str:
    """Session labels are free-form bytes32; show the text when it is readable, else keep quiet."""
    try:
        raw = bytes.fromhex((hexstr or "").removeprefix("0x"))
    except ValueError:
        return ""
    text = raw.rstrip(b"\x00")
    if not text or len(text) > 32:
        return ""
    try:
        decoded = text.decode("utf-8")
    except UnicodeDecodeError:
        return ""
    return decoded if all(ch.isprintable() for ch in decoded) else ""


def _token_meta(w3, token: str) -> dict:
    abi = [
        {"name": "symbol", "type": "function", "stateMutability": "view", "inputs": [],
         "outputs": [{"name": "", "type": "string"}]},
        {"name": "decimals", "type": "function", "stateMutability": "view", "inputs": [],
         "outputs": [{"name": "", "type": "uint8"}]},
    ]
    out = {"symbol": "", "decimals": tab402.TUSD8_DECIMALS}
    try:
        c = w3.eth.contract(address=tab402.Web3.to_checksum_address(token), abi=abi)
        out["symbol"] = str(c.functions.symbol().call())
        out["decimals"] = int(c.functions.decimals().call())
    except Exception:  # a token that does not answer metadata must not break the inspector
        pass
    return out


def factory_lookup(w3, owner: str, factory_address: str | None = None) -> dict:
    """Resolve one wallet's tab from SpendTabFactory (CREATE2, so it exists before deployment)."""
    address = (factory_address or FACTORY_ADDRESS or "").strip()
    if not address:
        return {"factory": None, "tab": None, "derived": None, "deployed": False}
    f = w3.eth.contract(
        address=tab402.Web3.to_checksum_address(address), abi=tab402.artifact("SpendTabFactory").abi
    )
    owner = tab402.Web3.to_checksum_address(owner)
    tab_of = f.functions.tabOf(owner).call()
    derived = None
    try:
        derived = f.functions.computeTabAddress(owner).call()
    except Exception:  # needs the creation bytecode in the artifact; tabOf still answers
        derived = None
    resolved = tab_of if str(tab_of) != "0x" + "00" * 20 else (derived or None)
    deployed = False
    if resolved:
        try:
            deployed = len(w3.eth.get_code(tab402.Web3.to_checksum_address(resolved))) > 0
        except Exception:
            deployed = False
    return {"factory": tab402.Web3.to_checksum_address(address), "tab": resolved,
            "derived": derived, "deployed": deployed}


def tab_snapshot(w3, address: str, sessions_limit: int = TAB_SESSIONS_LIMIT) -> dict:
    """Read one SpendTab from chain: rules, balance and the whole session tree."""
    tab_address = tab402.Web3.to_checksum_address(address)
    tab = w3.eth.contract(address=tab_address, abi=_tab_abi())
    owner = tab.functions.owner().call()
    token = tab.functions.token().call()
    token_meta = _token_meta(w3, token)
    count = int(tab.functions.sessionCount().call())
    first = max(1, count - sessions_limit + 1)
    sessions = []
    for sid in range(first, count + 1):
        row = tab402.session(tab, sid)
        window_left, total_left, per_charge_left = tab402.remaining(tab, sid)
        row["remaining"] = {"window": window_left, "total": total_left, "perCharge": per_charge_left}
        row["status"] = tab402.status(tab, sid)
        row["labelText"] = _label_text(row.get("label", ""))
        try:
            row["hasAllowlist"] = bool(tab.functions.hasAllowlist(sid).call())
            row["allowlistCount"] = int(tab.functions.allowlistCount(sid).call())
        except Exception:
            row["hasAllowlist"] = None
            row["allowlistCount"] = None
        sessions.append(row)
    registry = tab.functions.payeeRegistry().call()
    return {
        "address": tab_address,
        "owner": owner,
        "token": token,
        "tokenSymbol": token_meta["symbol"],
        "tokenDecimals": token_meta["decimals"],
        "balance": int(tab.functions.balance().call()),
        "feeBps": int(tab.functions.feeBps().call()),
        "facilitator": tab.functions.facilitator().call(),
        "payeeRegistry": registry,
        "registryEnforced": str(registry) != "0x" + "00" * 20,
        "sessionCount": count,
        "lastSessionId": int(tab.functions.lastSessionId().call()),
        "maxDepth": int(tab.functions.MAX_DEPTH().call()),
        "sessions": sessions,
        "truncated": first > 1,
        "asOfBlock": int(w3.eth.block_number),
        "serverTime": int(time.time()),
    }


def _decorate(snap: dict, lookup: dict | None, owner: str) -> dict:
    out = dict(snap)
    out["tab"] = out["address"]
    out["explorer"] = tab402.AEVUM_EXPLORER if CHAIN is not None and CHAIN.w3.eth.chain_id == tab402.AEVUM_CHAIN_ID else ""
    out["factory"] = (lookup or {}).get("factory") or (FACTORY_ADDRESS or None)
    out["deployed"] = True
    if owner:
        out["owner"] = tab402.Web3.to_checksum_address(owner)
    return out


def inspect_tab(address: str, owner: str = "") -> dict:
    """Cached, read-only inspector payload. `owner` resolves the tab through the factory.

    One build costs a few dozen `eth_call`s (two extra `eth_chainId` per call in this web3 build),
    so concurrent viewers of the same tab wait for the one build in flight instead of each starting
    their own: that is what keeps `/healthz` fast while a page is being inspected.
    """
    if CHAIN is None:
        raise RuntimeError("chain not ready")
    resolved = None
    lookup = None
    if owner:
        lookup = factory_lookup(CHAIN.w3, owner)
        resolved = lookup.get("tab")
        if not resolved:
            return {"owner": tab402.Web3.to_checksum_address(owner), "deployed": False,
                    "factory": (lookup or {}).get("factory"), "tab": None}
        if not lookup.get("deployed"):
            return {"owner": tab402.Web3.to_checksum_address(owner), "deployed": False,
                    "factory": lookup.get("factory"), "tab": resolved}
    address = str(resolved or address).strip()
    if not ADDRESS_RE.match(address):
        raise ValueError("a tab address is 0x followed by 40 hex characters")
    if len(CHAIN.w3.eth.get_code(tab402.Web3.to_checksum_address(address))) == 0:
        raise LookupError("no contract at that address on this chain")

    key = address.lower()
    now = time.time()
    with _TAB_VIEW_LOCK:
        hit = _TAB_VIEWS.get(key)
        if hit and now - hit[0] < TAB_VIEW_TTL:
            return _decorate(hit[1], lookup, owner)
        stale = hit[1] if hit and now - hit[0] < TAB_VIEW_STALE else None
        flight = _TAB_INFLIGHT.get(key)
        leader = flight is None
        if leader:
            flight = threading.Event()
            _TAB_INFLIGHT[key] = flight
    if not leader:
        # another request is already reading this tab: wait for its answer instead of duplicating it
        flight.wait(timeout=TAB_INFLIGHT_WAIT)
        with _TAB_VIEW_LOCK:
            again = _TAB_VIEWS.get(key)
        if again is not None:
            return _decorate(again[1], lookup, owner)
        if stale is not None:
            return _decorate(stale, lookup, owner)
        raise RuntimeError("the tab read is taking longer than expected; retry in a moment")
    try:
        snap = tab_snapshot(CHAIN.w3, address)
        with _TAB_VIEW_LOCK:
            _TAB_VIEWS[key] = (time.time(), snap)
            if len(_TAB_VIEWS) > 64:  # bounded: an anonymous endpoint must not grow forever
                for old in sorted(_TAB_VIEWS, key=lambda k: _TAB_VIEWS[k][0])[:16]:
                    _TAB_VIEWS.pop(old, None)
        return _decorate(snap, lookup, owner)
    except Exception:
        # a failed refresh must not turn a tab that was readable a minute ago into an error page
        if stale is not None:
            return _decorate(stale, lookup, owner)
        raise
    finally:
        with _TAB_VIEW_LOCK:
            _TAB_INFLIGHT.pop(key, None)
        flight.set()


# --- the policy lab --------------------------------------------------------
# The strongest claim - a sub-agent can never outspend the agent that hired it - is enforced by the
# contract, so a reader should be able to check it too: without a wallet, a session key or any gas.
# `previewCharge` is a free `eth_call` that runs the same checks, in the same order, as `charge`.
# Each scenario below is picked from the tab's *real* session tree, evaluated against the live
# contract, and paired with a mined transaction where that same answer happened for real.
LAB_BURNED = "0x000000000000000000000000000000000000dEaD"
LAB_UNISSUED = 65535  # an id this tab never issued
LAB_TTL = 20.0
LAB_EVIDENCE = {
    0: {"error": "Charged (status 1)",
        "tx": "0x0d2114455550f10ff3a5c2130a351615a3f05f5ebfc007692f395b345d9db3ef",
        "of": "agent A buys /api/v1/market-signal at the 0.25 the merchant published, and the tab settles 0.2425 to the merchant plus 0.0075 fee"},
    1: {"error": "SessionInactive(5)",
        "tx": "0xa36ce5be468268f57af49aa9004b158f8c8549058559e62eadc221b32a9cd2d0",
        "of": "a sub-agent with its whole budget untouched keeps spending after only its parent was revoked"},
    3: {"error": "PayeeNotAllowed(6, 0x…bEEF)",
        "tx": "0x78204b177b7b5a8565c81c8e8d47fe144381b56c92df5c4d9c779975c2b0d1cc",
        "of": "agent A pays a registered agent that is not on its allowlist (v2 deployment)"},
    4: {"error": "PerChargeCapExceeded(2, 200000, 50000)",
        "tx": "0x07a6c9a0c8af9405ca2bad2395bcc91f9bd552d254c9126a216baa60520b11f9",
        "of": "the owner cut a live sub-session's per-charge cap to 0.05, and the next 0.20 at a published price was refused by the new cap"},
    5: {"error": "WindowCapExceeded(7, 200000, 500000)",
        "tx": "0x10667ea8e53f57d7a2511068cc03173fb389504b08e37c4354b8d4e3605aef56",
        "of": "two sub-agents spent 0.45 of their parent's 0.50, and the next 0.20 — inside the paying sub-agent's own caps — was refused by the parent"},
    6: {"error": "TotalCapExceeded(7, 200000, 500000)",
        "tx": "0x4507a9277ca012d990e63be5055f970db14c4f8b8868b32e841b97837d0a4b90",
        "of": "two sub-agents spent 0.45 of their parent's 0.50 lifetime budget, and the next 0.20 was refused by the parent"},
    11: {"error": "PayeeNotRegistered(0x…dEaD)",
         "tx": "0xb90c52e2df961acc9dc7886cf8e8cbd5effdb08a56e35def22ccd2b919740120",
         "of": "an agent tries to pay an address the payee registry does not know"},
    12: {"error": "UnknownSession(65535)",
         "tx": "0x689ee09dded2a184b7ae6819ffe4154e791832ce32d3b4f40b5c1e69613b8fcc",
         "of": "a charge was relayed for session 65535, which this tab never issued"},
    13: {"error": "ResourceNotPriced(0x9fc0…7720, keccak(\"/api/v1/not-on-the-menu\"))",
         "tx": "0x3c9f4930d7708ec4034e7433db4167f4d926aca7fd59522caec8ea461e9e94ba",
         "of": "a charge at a real price but for a resource the merchant never published: refused before any budget is touched"},
    14: {"error": "PriceMismatch(0x9fc0…7720, keccak(\"/api/v1/market-signal\"), 300000, 250000)",
         "tx": "0x2ce2655a725d1d3e7d2f7e77bb4ee34c0b0143b8282e989cd708a275bd97e3c1",
         "of": "the same session offers 0.30 for a resource the merchant published at 0.25, with the budget to cover it"},
}
# The tree claim, proven with a mined transaction instead of a Foundry test: two sub-agents settle
# 0.20 and 0.25 of their parent's 0.50 budget, and the next 0.20 — inside the paying child's own
# caps — is refused by the parent. ops/deploy_v3.py reproduces it.
SIBLING_EVIDENCE = {
    "error": "TotalCapExceeded(7, 200000, 500000)",
    "tx": "0x4507a9277ca012d990e63be5055f970db14c4f8b8868b32e841b97837d0a4b90",
    "sessionId": 9, "parent": 7, "amount": 200_000, "code": 6,
    "of": "two sub-sessions settled 0.20 and 0.25 of their parent's 0.50; the next 0.20 was "
          "refused by the parent, though the paying sub-agent's own caps all cleared it",
}
LAB_SNAP_TTL = 120.0
_STATE_BUILD_LOCK = threading.Lock()
_LAB_LOCK = threading.Lock()
_LAB: dict = {"at": 0.0, "payload": None}
_LAB_SNAP: dict = {"at": 0.0, "snap": None}
_LAB_BUILD = threading.Lock()      # one tree read at a time: a cold start cost two copies otherwise
_LAB_BUILT = threading.Event()
_LAB_BUILT.set()


def _session_name(sid: int, parent: int = 0) -> str:
    return f"sub-session #{sid}" if parent else f"session #{sid}"


def _window_spent(row: dict) -> int:
    """Spent inside the current window: a rolled-over epoch counts as zero even before the next charge."""
    epoch = int(row.get("epochLength") or 0)
    start = int(row.get("windowStart") or 0)
    if epoch and start + epoch <= time.time():
        return 0
    return int(row.get("windowSpent") or 0)


def lab_plan(snap: dict) -> list[dict]:
    """Pick what this tab can demonstrate right now, from its real tree and its real menu.

    Pure function over a `/api/state`-shaped snapshot, so the selection can be tested against a
    recorded tree instead of a live chain.

    Every scenario asks the contract about a **named resource at its published price**, because
    that is the only kind of charge the tab can settle once its price list is enforced: an amount
    with no resource behind it is refused before any budget is looked at (code 13). So the shape of
    the question is fixed (which resource, at its price) and what changes is the session, the payee
    and the state of the tree — which is exactly what makes each refusal unambiguous.
    """
    sessions = [s for s in (snap.get("sessions") or []) if isinstance(s, dict) and s.get("id")]
    by_id = {int(s["id"]): s for s in sessions}
    live = [s for s in sessions if (s.get("status") or {}).get("live")]
    menu = snap.get("menu") or {}
    priced = [
        e for e in (menu.get("entries") or [])
        if isinstance(e, dict) and e.get("published") and int(e.get("price") or 0) > 0
    ]
    priced.sort(key=lambda e: int(e["price"]))
    scenarios: list[dict] = []
    enforced = bool(menu.get("enforced"))

    def rem(row: dict, key: str) -> int:
        return max(0, int((row.get("remaining") or {}).get(key) or 0))

    def budget(row: dict) -> int:
        return min(rem(row, "perCharge"), rem(row, "window"), rem(row, "total"))

    def add(key: str, title: str, ask: str, note: str, session_id: int, parent: int, payee: str,
            payee_label: str, amount: int, expect: int, evidence: dict | None = None,
            resource: str | None = None) -> None:
        scenarios.append({
            "key": key, "title": title, "ask": ask, "note": note,
            "sessionId": int(session_id), "sessionName": _session_name(int(session_id), parent),
            "parent": int(parent), "payee": payee, "payeeLabel": payee_label,
            "amount": int(amount), "amountHuman": tab402.fmt(int(amount)), "expect": int(expect),
            "resource": resource,
            **({"evidence": evidence} if evidence else {}),
        })

    def cheapest(maximum: int | None = None, at_least: int = 1) -> dict | None:
        for e in priced:
            price = int(e["price"])
            if price < at_least:
                continue
            if maximum is not None and price > maximum:
                continue
            return e
        return None

    def own_budget(row: dict) -> int:
        """What this session could spend if its chain were live.

        `remaining` answers zero for a session under a revoked ancestor — correct for spending, but
        the revocation card needs the *dead* session's own untouched budget to show that its permit
        is fine and only the ancestor refuses.
        """
        window_left = max(0, int(row.get("windowCap") or 0) - _window_spent(row))
        total_left = max(0, int(row.get("totalCap") or 0) - int(row.get("totalSpent") or 0))
        return min(window_left, total_left, int(row.get("perChargeCap") or 0))

    def best_fit(maximum: int) -> dict | None:
        """The most expensive published price the session can still afford: a purchase worth asking."""
        fits = [e for e in priced if int(e["price"]) <= maximum]
        return fits[-1] if fits else None

    # 1. Something that works: a live session (a delegated one first) buys a real resource at the
    #    price the merchant published for it.
    for s in sorted(live, key=lambda r: (-int(r.get("depth") or 0), -budget(r))):
        e = best_fit(budget(s))
        if e is None:
            continue
        add("allowed", "A live agent buys one priced resource",
            f"{_session_name(int(s['id']), int(s.get('parent') or 0))} pays {tab402.fmt(int(e['price']))} tUSD8 "
            f"for `{e['path']}` — the price the merchant published on chain",
            "Accepted: the split below is what the contract would apply in the same transaction.",
            int(s["id"]), int(s.get("parent") or 0), MERCHANT_ADDRESS, "this merchant",
            int(e["price"]), 0, resource=e["path"])
        break

    # 1b. The menu itself: the same resource, one base unit past the published price.
    live_for_price = sorted(live, key=lambda r: -int(r.get("depth") or 0))
    for s in live_for_price:
        e = best_fit(max(0, budget(s) - 1))
        if e is None:
            continue
        offered = int(e["price"]) + 1
        add("price", "A price the merchant never published",
            f"{_session_name(int(s['id']), int(s.get('parent') or 0))} offers {tab402.fmt(offered)} tUSD8 "
            f"for `{e['path']}`, published at {tab402.fmt(int(e['price']))}",
            "The resource is on the menu and the session has the budget; only the amount differs "
            "from the price the contract holds. The refusal comes from the tab, not from this server.",
            int(s["id"]), int(s.get("parent") or 0), MERCHANT_ADDRESS, "this merchant",
            offered, 14, resource=e["path"])
        break

    # 1c. A resource the merchant never put on the menu at all.
    if enforced and live_for_price:
        s = live_for_price[0]
        e = cheapest(maximum=budget(s)) or (priced[0] if priced else None)
        if e is not None:
            add("unpriced", "A resource with no menu entry",
                f"{_session_name(int(s['id']), int(s.get('parent') or 0))} pays {tab402.fmt(int(e['price']))} "
                "tUSD8 for `/api/v1/not-on-the-menu`, a path the merchant never priced",
                "The contract can only settle a charge whose memo names a published resource, so an "
                "unlisted endpoint is refused before any budget is touched.",
                int(s["id"]), int(s.get("parent") or 0), MERCHANT_ADDRESS, "this merchant",
                int(e["price"]), 13, resource="/api/v1/not-on-the-menu")

    # 2. The tree claim: a sibling with budget of its own, refused by the parent it shares.
    #    Preferred parameters are the ones the mined transaction used (#19 asking 0.10 of #17), so
    #    the card and its evidence agree exactly; otherwise the live tree decides and the evidence
    #    is only "the same kind of refusal".
    def _sibling_own(kid: dict) -> tuple[int, int]:
        own_window = max(0, int(kid.get("windowCap") or 0) - _window_spent(kid))
        own_total = max(0, int(kid.get("totalCap") or 0) - int(kid.get("totalSpent") or 0))
        return own_total, min(own_window, own_total, int(kid.get("perChargeCap") or 0))

    for p in sorted(live, key=lambda r: int(r.get("depth") or 0)):
        pid = int(p["id"])
        kids = [s for s in live if int(s.get("parent") or 0) == pid and int(s["id"]) != pid]
        if len(kids) < 2:
            continue
        p_window_left = max(0, int(p.get("windowCap") or 0) - _window_spent(p))
        p_total_left = max(0, int(p.get("totalCap") or 0) - int(p.get("totalSpent") or 0))
        chain_left = min(p_window_left, p_total_left)
        expected = 5 if p_window_left < p_total_left else 6
        spent = sum(int(k.get("totalSpent") or 0) for k in kids)
        choice = None
        # a) the mined evidence's own charge, if this tree would still refuse exactly that
        for kid in kids:
            if int(kid["id"]) == SIBLING_EVIDENCE["sessionId"] and pid == SIBLING_EVIDENCE["parent"]:
                own_total, own_cap = _sibling_own(kid)
                e = next((x for x in priced if int(x["price"]) == SIBLING_EVIDENCE["amount"]), None)
                if e is not None and chain_left < int(e["price"]) <= own_cap:
                    choice = (kid, int(e["price"]), SIBLING_EVIDENCE["code"], True, own_total, e["path"])
        # b) otherwise a priced resource the parent can no longer cover but the sibling can
        if choice is None:
            for kid in sorted(kids, key=lambda r: -int(r.get("totalSpent") or 0)):
                own_total, own_cap = _sibling_own(kid)
                e = next((x for x in priced if chain_left < int(x["price"]) <= own_cap), None)
                if e is not None:
                    choice = (kid, int(e["price"]), expected, False, own_total, e["path"])
                    break
        if choice is None:
            continue
        kid, amount, expect, exact, own_left, resource = choice
        add("siblings", "Two siblings cannot jointly overdraw the parent",
            f"{_session_name(int(kid['id']), pid)} buys `{resource}` for {tab402.fmt(amount)} tUSD8 "
            f"after the two siblings together spent {tab402.fmt(spent)} of their parent's "
            f"{tab402.fmt(int(p.get('totalCap') or 0))} — it still has {tab402.fmt(own_left)} of its own",
            "Its own permit allows the charge: the per-charge cap, its window and its lifetime "
            f"budget all clear it, and the price is the published one. The parent has "
            f"{tab402.fmt(chain_left)} left, and the contract names the parent, not the sibling.",
            int(kid["id"]), pid, MERCHANT_ADDRESS, "this merchant", amount,
            expect, evidence=SIBLING_EVIDENCE if exact else None, resource=resource)
        break

    # 3. One charge above the per-charge cap, with a published resource that costs more than it.
    for s in sorted(live, key=lambda r: -int(r.get("depth") or 0)):
        cap = int(s.get("perChargeCap") or 0)
        if cap <= 0:
            continue
        e = cheapest(at_least=cap + 1)
        if e is None:
            continue
        add("per-charge", "One charge above the per-charge cap",
            f"{_session_name(int(s['id']), int(s.get('parent') or 0))} buys `{e['path']}` for "
            f"{tab402.fmt(int(e['price']))} tUSD8, past its per-charge cap of {tab402.fmt(cap)}",
            "The price is the published one and the budget may even be there; only the per-charge "
            "rule refuses, so the reason is unambiguous.",
            int(s["id"]), int(s.get("parent") or 0), MERCHANT_ADDRESS, "this merchant",
            int(e["price"]), 4, resource=e["path"])
        break

    # 4. One call more than a budget still holds (the window or the lifetime cap bites first).
    #    The session must be out of *its own* budget, or the answer would be its parent's refusal
    #    and the card would repeat the tree scenario instead of showing the deadline the budget is.
    for s in sorted(live, key=lambda r: -int(r.get("depth") or 0)):
        left = min(rem(s, "window"), rem(s, "total"))
        own_left = own_budget(s)
        e = cheapest(at_least=left + 1)
        if e is None or int(e["price"]) > int(s.get("perChargeCap") or 0):
            continue  # above the per-charge cap too: scenario 3 already covers that refusal
        if own_left >= int(e["price"]):
            continue  # this session could still afford it on its own: not its budget that refuses
        expected = 5 if rem(s, "window") <= rem(s, "total") else 6
        add("budget", "One call more than the budget left",
            f"{_session_name(int(s['id']), int(s.get('parent') or 0))} buys `{e['path']}` for "
            f"{tab402.fmt(int(e['price']))} tUSD8 with {tab402.fmt(left)} tUSD8 left",
            "At the published price, under the per-charge cap, over what remains: whichever session "
            "in the chain is exhausted is the one named as the refusal.",
            int(s["id"]), int(s.get("parent") or 0), MERCHANT_ADDRESS, "this merchant",
            int(e["price"]), expected, resource=e["path"])
        break

    # 5. A payee the identity gate does not know (before that, the allowlist would catch it).
    if (snap.get("registry") or {}).get("enforced") and live and priced:
        s = sorted(live, key=lambda r: -int(r.get("depth") or 0))[0]
        e = cheapest(maximum=budget(s))
        if e is not None:
            add("payee", "A payee the identity gate does not know",
                f"{_session_name(int(s['id']), int(s.get('parent') or 0))} pays {tab402.fmt(int(e['price']))} "
                "tUSD8 to 0x…dEaD, an address no registry entry owns",
                "Identity is checked before any budget: an unregistered payee never gets as far as the caps.",
                int(s["id"]), int(s.get("parent") or 0), LAB_BURNED, "0x…dEaD (unregistered)",
                int(e["price"]), 11, resource=e["path"])

    # 6. A sub-agent whose own row is fine but whose ancestor was revoked - the cascade.
    #    The candidate must still have budget of its own for a published price, or the tab would
    #    refuse it for its own cap first and the card would name the wrong rule.
    for s in sessions:
        st = s.get("status") or {}
        failing = int(st.get("failing") or 0)
        if int(st.get("code") or 0) == 1 and failing and failing != int(s["id"]) and priced:
            e = cheapest(maximum=own_budget(s))
            if e is None:
                continue  # this dead session can no longer afford anything: not a clean example
            add("revoked", "A sub-agent under a revoked ancestor",
                f"{_session_name(int(s['id']), int(s.get('parent') or 0))} tries to buy `{e['path']}` for "
                f"{tab402.fmt(int(e['price']))} tUSD8 after {_session_name(failing)} was revoked",
                "Its own permit is untouched (still active, still unexpired): the refusal comes from "
                "the ancestor, and the contract says which one.",
                int(s["id"]), int(s.get("parent") or 0), MERCHANT_ADDRESS, "this merchant",
                int(e["price"]), 1, resource=e["path"])
            break

    # 7. An agent that was never issued a session at all.
    if priced:
        e = cheapest()
        add("unknown", "A session id the tab never issued",
            f"someone presents session #{LAB_UNISSUED}, which does not exist on this tab, for `{e['path']}`",
            "No row, no budget, no fallback: the tab answers UNKNOWN instead of treating a stranger "
            "as a zero-cap session.",
            LAB_UNISSUED, 0, MERCHANT_ADDRESS, "this merchant", int(e["price"]), 12, resource=e["path"])

    return scenarios


def _lab_snapshot(force: bool = False) -> dict:
    """Just what the lab needs: the session tree, the fee rate and whether identity is enforced.

    Deliberately not `state()`: that also scans every `Charged` receipt, which is the expensive
    part and tells the lab nothing. The tree itself changes slowly, so it is cached for two
    minutes and warmed at startup; the verdicts are re-asked on every lab request.
    """
    now = time.time()
    with _LAB_LOCK:
        snap = _LAB_SNAP["snap"]
        age = now - float(_LAB_SNAP["at"]) if _LAB_SNAP["at"] else 1e9
    if snap is not None and not force:
        if age < LAB_SNAP_TTL:
            return snap
        # stale: answer with the previous reading and rebuild behind the request, so a visitor
        # never waits for the tree (the rows are the expensive part)
        if _LAB_BUILD.acquire(blocking=False):
            def work() -> None:
                try:
                    _read_lab_snapshot()
                except Exception:
                    pass
                finally:
                    _LAB_BUILD.release()
            threading.Thread(target=work, daemon=True).start()
        return snap
    if not _LAB_BUILD.acquire(blocking=False):
        # another request (or the startup warm) is reading the tree: wait for its answer instead
        # of paying for a second read of every session
        _LAB_BUILT.wait(timeout=25)
        with _LAB_LOCK:
            if _LAB_SNAP["snap"] is not None:
                return _LAB_SNAP["snap"]
        _LAB_BUILD.acquire()
    try:
        return _read_lab_snapshot()
    finally:
        _LAB_BUILD.release()


def _read_lab_snapshot() -> dict:
    _LAB_BUILT.clear()
    try:
        ids = range(1, CHAIN.session_count() + 1)
        # each row is three `eth_call`s and the public RPC answers in ~100 ms, so a nineteen-session
        # tree read serially took ~7 s on a cold start; eight at a time is under a second and the
        # rows are immutable reads
        try:
            from concurrent.futures import ThreadPoolExecutor

            with ThreadPoolExecutor(max_workers=8) as pool:
                sessions = list(pool.map(CHAIN.session_row, ids))
        except Exception:
            sessions = [CHAIN.session_row(sid) for sid in ids]
        # feeBps straight from the contract: `fee_view()` also scans the FeePaid log, which is the one
        # expensive read the lab does not need (and must not wait behind on a cold server).
        fresh = {
            "sessions": sessions,
            "registry": CHAIN.registry_view(),
            "menu": CHAIN.menu_view(),
            "fee": {"bps": int(CHAIN.tab.functions.feeBps().call())},
        }
        with _LAB_LOCK:
            _LAB_SNAP["snap"] = fresh
            _LAB_SNAP["at"] = time.time()
        return fresh
    finally:
        _LAB_BUILT.set()  # waiters stop waiting even when the read failed


def lab_payload(force: bool = False) -> dict:
    """Ask the live contract about every scenario the tree can support, with the mined proof."""
    if CHAIN is None:
        raise RuntimeError("chain not ready")
    now = time.time()
    with _LAB_LOCK:
        if not force and _LAB["payload"] is not None and now - float(_LAB["at"]) < LAB_TTL:
            return _LAB["payload"]
    snap = _lab_snapshot()
    by_id = {int(s.get("id") or 0): s for s in snap.get("sessions") or [] if isinstance(s, dict)}
    plan = lab_plan(snap)

    def ask(sc: dict) -> dict:
        row = dict(sc)
        own_evidence = row.pop("evidence", None)
        try:
            q = tab402.quote(CHAIN.tab, sc["sessionId"], sc["payee"], sc["amount"],
                             tab402.resource_memo(sc["resource"]) if sc.get("resource") else bytes(32))
            st = tab402.status(CHAIN.tab, sc["sessionId"])
            failing = int(q["failing"])
            row["result"] = {
                "allowed": q["code"] == 0,
                "code": int(q["code"]), "reason": q["reason"],
                "gross": q["gross"], "grossHuman": tab402.fmt(q["gross"]),
                "fee": q["fee"], "feeHuman": tab402.fmt(q["fee"]),
                "merchantNet": q["merchantNet"], "merchantNetHuman": tab402.fmt(q["merchantNet"]),
                "published": int(q.get("published") or 0),
                "publishedHuman": tab402.fmt(int(q.get("published") or 0)),
                "failingSession": failing,
                "failingSessionName": _session_name(failing, int((by_id.get(failing) or {}).get("parent") or 0)) if failing else "",
                "refusedByAncestor": bool(failing and failing != int(sc["sessionId"])),
                "status": st,
            }
            code = int(q["code"])
        except Exception as exc:  # a flaky read must not take the whole lab down
            row["error"] = _short(exc)
            code = -1
        ev = own_evidence or LAB_EVIDENCE.get(code)
        exact = bool(own_evidence) and (
            int(own_evidence.get("code", -1)) == code
            and int(own_evidence.get("parent", -1)) == int(row.get("result", {}).get("failingSession", -1))
            and int(own_evidence.get("sessionId", -1)) == int(sc["sessionId"])
            and int(own_evidence.get("amount", -1)) == int(sc["amount"]))
        row["evidence"] = ({**ev, "exact": exact,
                            "explorer": tab402.explorer_tx(ev["tx"])} if ev else None)
        return row

    # the verdicts are independent reads: asking them one after another cost ~1.5 s
    try:
        from concurrent.futures import ThreadPoolExecutor

        with ThreadPoolExecutor(max_workers=len(plan) or 1) as pool:
            out = list(pool.map(ask, plan))
    except Exception:
        out = [ask(sc) for sc in plan]
    payload = {
        "network": NETWORK,
        "chainId": CHAIN.w3.eth.chain_id,
        "tab": TAB_ADDRESS,
        "explorer": tab402.AEVUM_EXPLORER if CHAIN.w3.eth.chain_id == tab402.AEVUM_CHAIN_ID else "",
        "merchant": MERCHANT_ADDRESS,
        "feeBps": int((snap.get("fee") or {}).get("bps") or 0),
        "asOfBlock": int(CHAIN.w3.eth.block_number),
        "serverTime": int(time.time()),
        "scenarios": out,
        "how": "quote() is a view call: the contract runs the same checks, in the same order, as charge() — including the payee's published menu — and nothing is signed or spent.",
    }
    with _LAB_LOCK:
        _LAB["payload"] = payload
        _LAB["at"] = time.time()
    return payload


def preview_answer(session_id: int, payee: str, amount: int, resource: str | None = None) -> dict:
    """One free preview of one charge, for a reader who wants to probe a number of their own.

    `resource` is the path the charge would be for. With the tab's menu enforced, the amount alone
    cannot be answered (the contract needs to know which resource the price belongs to), so the
    answer without one says exactly that.
    """
    if CHAIN is None:
        raise RuntimeError("chain not ready")
    if not 0 <= int(session_id) <= 65_535:
        raise ValueError("session ids are 0 to 65535")
    if amount <= 0:
        raise ValueError("amount must be greater than zero")
    if amount >= 2 ** 128:
        raise ValueError("amount does not fit uint128")
    if not ADDRESS_RE.match(payee or ""):
        raise ValueError("payee must be a 0x address")
    memo = tab402.resource_memo(resource) if resource else bytes(32)
    q = tab402.quote(CHAIN.tab, int(session_id), payee, int(amount), memo)
    st = tab402.status(CHAIN.tab, int(session_id))
    failing = int(q["failing"])
    return {
        "sessionId": int(session_id), "payee": payee, "amount": str(int(amount)),
        "amountHuman": tab402.fmt(int(amount)),
        "resource": resource or None,
        "published": int(q.get("published") or 0),
        "publishedHuman": tab402.fmt(int(q.get("published") or 0)),
        "priceListEnforced": bool(q.get("priceListEnforced")),
        "allowed": q["code"] == 0, "code": int(q["code"]), "reason": q["reason"],
        "failingSession": failing,
        "failingSessionName": f"session #{failing}" if failing else "",
        "refusedByAncestor": bool(failing and failing != int(session_id)),
        "gross": q["gross"], "fee": q["fee"], "merchantNet": q["merchantNet"],
        "status": st, "asOfBlock": int(CHAIN.w3.eth.block_number),
    }


class Handler(BaseHTTPRequestHandler):
    server_version = "Tab402/1.0"
    # a client that opens a connection and sends nothing, or half a request, is dropped
    timeout = 15

    # -- plumbing -------------------------------------------------------
    def _json(self, status: int, payload: dict, headers: dict | None = None) -> None:
        body = json.dumps(payload, ensure_ascii=False, default=str).encode()
        self.send_response(status)
        self.send_header("content-type", "application/json; charset=utf-8")
        self.send_header("content-length", str(len(body)))
        self.send_header("cache-control", "no-store")
        self.send_header("x-content-type-options", "nosniff")
        self.send_header("referrer-policy", "no-referrer")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if not getattr(self, "_head_only", False):
            self.wfile.write(body)

    def _file(self, path: Path, content_type: str) -> None:
        if not path.is_file():
            self._json(404, {"error": "not found"})
            return
        body = path.read_bytes()
        self.send_response(200)
        self.send_header("content-type", content_type)
        self.send_header("content-length", str(len(body)))
        self.send_header("x-content-type-options", "nosniff")
        self.send_header("referrer-policy", "no-referrer")
        # the page ships with its own scripts and styles only
        self.send_header(
            "content-security-policy",
            "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
            "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
        )
        self.end_headers()
        if not getattr(self, "_head_only", False):
            self.wfile.write(body)

    def _media(self, path: Path, content_type: str) -> None:
        """Serve a media file, honouring a Range request so a player can seek."""
        if not path.is_file():
            return self._json(404, {"error": "not found"})
        size = path.stat().st_size
        start, end = 0, size - 1
        rng = self.headers.get("Range")
        status = 200
        if rng and rng.startswith("bytes="):
            try:
                first, _, last = rng[6:].partition("-")
                if first:
                    start = max(0, int(first))
                    end = min(size - 1, int(last)) if last else size - 1
                else:  # suffix range: the last N bytes
                    start = max(0, size - int(last or 0))
                status = 206
            except ValueError:
                start, end = 0, size - 1
                status = 200
        length = max(0, end - start + 1)
        self.send_response(status)
        self.send_header("content-type", content_type)
        self.send_header("content-length", str(length))
        self.send_header("accept-ranges", "bytes")
        if status == 206:
            self.send_header("content-range", f"bytes {start}-{end}/{size}")
        self.send_header("cache-control", "public, max-age=3600")
        self.send_header("x-content-type-options", "nosniff")
        self.end_headers()
        if getattr(self, "_head_only", False):
            return
        with path.open("rb") as fh:
            fh.seek(start)
            remaining = length
            while remaining > 0:
                chunk = fh.read(min(65536, remaining))
                if not chunk:
                    break
                self.wfile.write(chunk)
                remaining -= len(chunk)

    def log_message(self, fmt: str, *args) -> None:  # keep the demo output readable
        sys.stderr.write("[tab402] " + (fmt % args) + "\n")

    # -- routes ---------------------------------------------------------
    def _too_big(self, header_value: str | None, limit: int) -> bool:
        return header_value is not None and len(header_value) > limit

    def do_HEAD(self) -> None:  # noqa: N802
        """Same status and headers as GET, no body: link checkers probe with HEAD and a 501 used
        to make a live deployment look offline. A probe must never *spend*, so the one GET route
        that moves demo funds is answered 405 instead of being executed."""
        self._head_only = True
        try:
            path = urlparse(self.path).path
            # Routes whose GET spends money (a demo purchase, or a paid resource carrying X-PAYMENT)
            # must not be reachable by a probe: a checker would pay and get no body.
            if path == "/demo/buy" or path in RESOURCES:
                return self._json(405, {"error": "HEAD is not available for an action endpoint"}, {"allow": "GET"})
            self.do_GET()
        finally:
            self._head_only = False

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path
        if path in ("/", "/index.html"):
            return self._file(WEB / "index.html", "text/html; charset=utf-8")
        if path == "/static/app.js":
            return self._file(WEB / "app.js", "text/javascript; charset=utf-8")
        if path == "/static/style.css":
            return self._file(WEB / "style.css", "text/css; charset=utf-8")
        if path in ("/demo-v3.mp4", "/demo.mp4", "/static/demo.mp4"):
            # the current cut: the 2:57 tour with the one-take live payment in front of it
            return self._media(WEB / "demo-v3.mp4", "video/mp4")
        if path == "/demo-v2.mp4":
            # the previous cut, kept because the 2–4 December updates on the submission page link it
            return self._media(WEB / "demo.mp4", "video/mp4")
        if path == "/healthz":
            return self._json(200, {"ok": True, "chainId": CHAIN.w3.eth.chain_id if CHAIN else None,
                                   "quoteStore": QUOTES.health()})
        if path == "/api/state":
            try:
                snap = dict(state())
                snap["demoAuthorized"] = self._demo_authorized()
                return self._json(200, snap)
            except Exception as exc:  # a broken read should not look like a payment problem
                return self._json(503, {"error": "state unavailable", "detail": str(exc)})
        if path == "/api/verify":
            if not _challenge_rate_ok(_client_ip(self), limit=120, window=60):
                return self._json(429, {"error": "too many verification requests from this address"})
            tx = (parse_qs(parsed.query).get("tx") or [""])[0]
            try:
                return self._json(200, verify_receipt(tx))
            except ValueError as exc:
                return self._json(400, {"error": str(exc)})
            except Exception as exc:
                return self._json(404, {"error": "no receipt for that hash on this chain", "detail": _short(exc)})
        if path == "/api/tab":
            if not _challenge_rate_ok(_client_ip(self), limit=60, window=60):
                return self._json(429, {"error": "too many tab reads from this address"})
            q = parse_qs(parsed.query)
            owner = (q.get("owner") or [""])[0].strip()
            address = (q.get("address") or [""])[0].strip()
            if owner and not ADDRESS_RE.match(owner):
                return self._json(400, {"error": "owner must be a 0x address"})
            if not owner and not ADDRESS_RE.match(address):
                return self._json(400, {"error": "address must be a 0x address"})
            if CHAIN is None:
                return self._json(503, {"error": "chain not ready"})
            try:
                return self._json(200, inspect_tab(address, owner=owner))
            except ValueError as exc:
                return self._json(400, {"error": str(exc)})
            except LookupError as exc:
                return self._json(404, {"error": str(exc)})
            except Exception as exc:
                return self._json(503, {"error": "could not read that tab", "detail": _short(exc)})
        if path == "/api/export/contract":
            # The shape of the export, served so a client can code against it without a sample:
            # field names, types, the CSV column order, the status codes and the invariants.
            if not _challenge_rate_ok("export-contract:" + _client_ip(self), limit=60, window=60):
                return self._json(429, {"error": "too many contract reads from this address"})
            return self._json(200, audit_export.contract())
        if path == "/api/export":
            if not _challenge_rate_ok("export:" + _client_ip(self), limit=30, window=60):
                return self._json(429, {"error": "too many export requests from this address"})
            q = parse_qs(parsed.query)
            address = (q.get("address") or [""])[0].strip()
            fmt = (q.get("format") or ["json"])[0].strip().lower()
            try:
                from_block = int((q.get("from") or [""])[0]) if (q.get("from") or [""])[0] else None
                to_block = int((q.get("to") or [""])[0]) if (q.get("to") or [""])[0] else None
            except ValueError:
                return self._json(400, {"error": "from and to must be block numbers"})
            if not ADDRESS_RE.match(address):
                return self._json(400, {"error": "address must be a 0x address"})
            if fmt not in ("json", "csv"):
                return self._json(400, {"error": "format must be json or csv"})
            if CHAIN is None:
                return self._json(503, {"error": "chain not ready"})
            try:
                snapshot = inspect_tab(address)
                if not snapshot.get("deployed", True):
                    return self._json(404, {"error": "no tab at that address on this chain"})
                charges, fees = _tab_logs(address, from_block, to_block)
                export = audit_export.ledger(
                    snapshot, charges, fees,
                    chain_id=CHAIN.w3.eth.chain_id if CHAIN else 0,
                    window={"from": from_block, "to": to_block},
                )
            except ValueError as exc:
                return self._json(400, {"error": str(exc)})
            except LookupError as exc:
                return self._json(404, {"error": str(exc)})
            except Exception as exc:
                return self._json(503, {"error": "could not build the export", "detail": _short(exc)})
            if fmt == "csv":
                body = audit_export.to_csv(export).encode()
                name = f"tab402-audit-{address[2:10].lower()}.csv"
                self.send_response(200)
                self.send_header("content-type", "text/csv; charset=utf-8")
                self.send_header("content-length", str(len(body)))
                self.send_header("content-disposition", f'attachment; filename="{name}"')
                self.send_header("cache-control", "no-store")
                self.send_header("x-content-type-options", "nosniff")
                self.end_headers()
                if not getattr(self, "_head_only", False):
                    self.wfile.write(body)
                return
            return self._json(200, export)
        if path == "/api/registry":
            q = parse_qs(parsed.query)
            payee = (q.get("payee") or [MERCHANT_ADDRESS])[0].strip()
            if not re.match(r"^0x[0-9a-fA-F]{40}$", payee):
                return self._json(400, {"error": "payee must be a 0x address"})
            if not _challenge_rate_ok(_client_ip(self), limit=120, window=60):
                return self._json(429, {"error": "too many registry lookups from this address"})
            try:
                view = CHAIN.registry_view()
                registered = CHAIN.is_registered(payee)
            except Exception as exc:
                return self._json(503, {"error": "registry unavailable", "detail": _short(exc)})
            return self._json(200, {
                "payee": payee,
                "registered": registered,
                "enforced": view.get("enforced"),
                "registry": view.get("address"),
                "explorer": tab402.explorer_address(view.get("address")) if view.get("address") else "",
                "note": "the tab refuses every charge to a payee the registry does not list",
            })
        if path == "/api/lab":
            if not _challenge_rate_ok("lab:" + _client_ip(self), limit=60, window=60):
                return self._json(429, {"error": "too many lab requests from this address"})
            try:
                force = (parse_qs(parsed.query).get("force") or [""])[0] == "1"
                return self._json(200, lab_payload(force=force))
            except Exception as exc:
                return self._json(503, {"error": "the contract could not be asked right now", "detail": _short(exc)})
        if path == "/api/menu":
            if not _challenge_rate_ok("menu:" + _client_ip(self), limit=120, window=60):
                return self._json(429, {"error": "too many menu reads from this address"})
            if CHAIN is None:
                return self._json(503, {"error": "chain not ready"})
            try:
                menu = CHAIN.menu_view()
            except Exception as exc:
                return self._json(503, {"error": "the menu could not be read", "detail": _short(exc)})
            return self._json(200, {
                **menu,
                "tab": TAB_ADDRESS,
                "chainId": CHAIN.w3.eth.chain_id,
                "how": "priceOf(payee, keccak256(path)) on the tab; with enforcement on, a charge "
                       "settles only at exactly the published price for exactly that resource",
            })
        if path == "/api/preview":
            if not _challenge_rate_ok("preview:" + _client_ip(self), limit=120, window=60):
                return self._json(429, {"error": "too many previews from this address"})
            q = parse_qs(parsed.query)
            try:
                sid = int((q.get("session") or ["0"])[0])
                amount = tab402.parse((q.get("amount") or ["0"])[0])
            except (ValueError, TypeError):
                return self._json(400, {"error": "session must be an integer and amount a decimal number"})
            payee = (q.get("payee") or [MERCHANT_ADDRESS])[0].strip() or MERCHANT_ADDRESS
            resource = (q.get("resource") or [""])[0].strip()
            try:
                return self._json(200, preview_answer(sid, payee, amount, resource or None))
            except ValueError as exc:
                return self._json(400, {"error": str(exc)})
            except Exception as exc:
                return self._json(503, {"error": "could not ask the contract", "detail": _short(exc)})
        if path == "/demo/buy":
            return self._demo_buy(parse_qs(parsed.query))
        if path in RESOURCES:
            return self._paid_resource(path)
        return self._json(404, {"error": "not found", "path": path})

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        try:
            length = int(self.headers.get("content-length") or 0)
        except ValueError:
            return self._json(400, {"error": "bad content-length"})
        if length < 0 or length > MAX_BODY:
            return self._json(413, {"error": "request body too large"})
        raw = self.rfile.read(length) if length else b"{}"
        try:
            body = json.loads(raw or b"{}")
        except Exception:
            return self._json(400, {"error": "body must be JSON"})
        if not isinstance(body, dict):
            return self._json(400, {"error": "body must be a JSON object"})
        if parsed.path == "/demo/session":
            return self._demo_session(body)
        if parsed.path == "/demo/revoke":
            return self._demo_revoke(body)
        if parsed.path == "/demo/withdraw":
            return self._demo_withdraw(body)
        return self._json(404, {"error": "not found"})

    # -- paid resource --------------------------------------------------
    def _challenge(self, path: str, reason: str, detail: str = "", order_id: str | None = None,
                   issue_quote: bool = True) -> None:
        r = RESOURCES[path]
        # Fail closed when the tab enforces its menu and this merchant's price is not the one on
        # chain: the contract would refuse the settlement, so quoting it would take a payment the
        # merchant cannot honour. The buyer gets a 503 with the reason instead.
        try:
            menu = CHAIN.menu_view() if CHAIN else {"enforced": False}
        except Exception:
            menu = {"enforced": False}
        if menu.get("enforced") and menu.get("supported"):
            row = next((e for e in menu.get("entries", []) if e["path"] == path), None)
            if row is None or not row["matches"]:
                on_chain = tab402.fmt(int(row["price"])) if row and row["published"] else "not published"
                return self._json(503, {
                    "error": "the merchant's price for this resource is not the one published on chain; "
                             "nothing was charged",
                    "resource": path,
                    "merchantPrice": tab402.fmt(int(r["price"])),
                    "chainPrice": on_chain,
                    "menu": menu,
                })
        if order_id is None and issue_quote:
            if not _challenge_rate_ok(_client_ip(self)):
                return self._json(429, {"error": "too many quotes from this address, retry in a minute"})
            try:
                order_id = QUOTES.issue(path, r["price"], ttl=240)
            except RoomError:
                return self._json(503, {"error": "too many open quotes, retry shortly"})
        try:  # the split is a convenience for the buyer: never fail a challenge over it
            fee = CHAIN.fee_view() if CHAIN else {"bps": 0}
        except Exception:
            fee = {"bps": 0}
        terms = {
            "x402Version": 1,
            "error": reason,
            "detail": detail,
            "accepts": [
                {
                    "scheme": "tab402-exact",
                    "network": NETWORK,
                    "chainId": CHAIN.w3.eth.chain_id if CHAIN else None,
                    "tab": TAB_ADDRESS,
                    "asset": tab402.TUSD8,
                    "assetSymbol": "tUSD8",
                    "payTo": MERCHANT_ADDRESS,
                    "maxAmountRequired": str(r["price"]),
                    "resource": path,
                    "description": r["summary"],
                    "orderId": order_id,
                    "expiresIn": 240,
                    # the buyer can see the split the contract will apply before signing
                    "feeBps": fee.get("bps") if CHAIN else None,
                    "merchantReceives": str(r["price"] - int(r["price"] * (fee.get("bps") or 0) // 10_000)),
                    "settlement": "merchant relays an EIP-712 Charge signed by your session key",
                    # ready-to-sign values, so a browser wallet needs no hashing of its own
                    "memo": "0x" + tab402.resource_memo(path).hex(),
                    "memoNote": "must equal keccak256(resource path); the signature covers it",
                    "deadline": int(time.time()) + 300,
                    # the price is a fact the contract holds, not only this server's opinion
                    "priceSource": ("chain:priceOf(%s)" % path) if menu.get("enforced") else "merchant",
                    "priceEnforcedOnChain": bool(menu.get("enforced")),
                    "eip712": _eip712_template(),
                }
            ],
        }
        header = base64.b64encode(json.dumps(terms).encode()).decode()
        self._json(402, terms, {"X-PAYMENT-REQUIRED": header})

    def _paid_resource(self, path: str) -> None:
        if CHAIN is None:
            return self._json(503, {"error": "chain not ready"})
        header = self.headers.get("X-PAYMENT")
        if not header:
            refetch = self.headers.get("X-PAYMENT-REFETCH")
            if refetch:
                return self._redownload(path, refetch)
            return self._challenge(path, "payment required")
        if len(header) > MAX_PAYMENT_HEADER:
            return self._json(413, {"error": "X-PAYMENT too large"})

        parsed_ok = False

        def refuse(reason: str, detail: str = "") -> None:
            """402 for a payment we already looked at: no new quote, echo the client's order id."""
            oid = ("0x" + order_id.hex()) if parsed_ok else None  # noqa: F821 - set below
            return self._challenge(path, reason, detail, order_id=oid, issue_quote=False)

        try:
            payload = json.loads(base64.b64decode(header))
        except Exception:
            return refuse("malformed payment", "X-PAYMENT must be base64 JSON")

        price = RESOURCES[path]["price"]
        try:
            session_id = int(payload["sessionId"])
            payee = tab402.Web3.to_checksum_address(payload["payTo"])
            amount = int(payload["amount"])
            order_id = bytes.fromhex(str(payload["orderId"]).removeprefix("0x"))
            deadline = int(payload["deadline"])
            signature = payload["signature"]
            memo = bytes.fromhex(str(payload.get("memo", "0x")).removeprefix("0x"))
        except Exception as exc:
            return refuse("malformed payment", f"missing or invalid field: {exc}")
        parsed_ok = True

        # 1. Terms are the server's, not the client's.
        if payee != MERCHANT_ADDRESS:
            return refuse("wrong payee", "pay the merchant address from this challenge")
        if amount != price:
            return refuse("wrong amount", f"this resource costs {tab402.fmt(price)} tUSD8")
        if len(order_id) != 32:
            return refuse("bad order id", "orderId must be 32 bytes")
        # 1b. The order id must be one this merchant quoted for this resource, and the signature
        #     must commit to that resource through the memo.
        if memo != tab402.resource_memo(path):
            return self._challenge(
                path, "memo does not match", "sign the charge with memo = keccak256(resource path)"
            )

        # 1c. The id must be one this merchant quoted for this resource. Done before any chain
        #     read so a flood of invented ids costs nothing.
        order_hex = "0x" + order_id.hex()
        quote_ok, quote_why = QUOTES.check(order_hex, path, price)
        now = int(time.time())
        if not quote_ok and quote_why == "order id was not issued by this merchant":
            # an id we never handed out can never be a retry: refuse before any chain read
            return refuse("quote not usable", quote_why)
        if not 1 <= session_id <= 65535:
            return refuse("bad session id", "sessionId must fit in uint16")

        # 3. The signature must come from the session key, and the policy must allow it.
        s = tab402.session(CHAIN.tab, session_id)
        try:
            data = tab402.typed_data(
                tab402.Web3.to_checksum_address(TAB_ADDRESS),
                CHAIN.w3.eth.chain_id,
                session_id,
                payee,
                amount,
                order_id,
                deadline,
                memo,
            )
            signer = Account.recover_message(encode_typed_data(full_message=data), signature=signature)
        except Exception:
            signer = None
        if signer is None or signer.lower() != s["key"].lower():
            # a contract session key has no EOA to recover; ask it the ERC-1271 way instead
            try:
                has_code = len(CHAIN.w3.eth.get_code(s["key"])) > 0
            except Exception:
                has_code = False
            if not has_code or not _erc1271_ok(
                CHAIN.w3, CHAIN.tab, session_id, payee, amount, order_id, deadline, memo, s["key"], signature
            ):
                return refuse("bad signature", "signature is not from the session key")

        # Only now that the signature is known to be the session key's may a cached answer be
        # released (see Quotes.recall).
        settled = QUOTES.recall(order_hex, path, signature)
        if settled is not None:
            # The same payment arriving again (lost response, client retry): same answer, no second
            # charge. The `charge` signature is public chain data, so the body is only released
            # together with a *fresh* signature from the session key over this order.
            if not _refetch_ok(
                CHAIN.w3, CHAIN.tab, self.headers.get("X-PAYMENT-REFETCH"),
                session_id, order_id, s["key"],
            ):
                return self._challenge(
                    path,
                    "payment already settled — re-download needs a fresh signature",
                    "add X-PAYMENT-REFETCH: base64({issuedAt, signature}) signed by the session key "
                    "over Refetch(sessionId, orderId, issuedAt)",
                    order_id=order_hex,
                )
            return self._json(
                200,
                settled["body"],
                {"X-PAYMENT-RESPONSE": base64.b64encode(json.dumps(settled["receipt"]).encode()).decode()},
            )
        if not quote_ok:
            if quote_why == "order id already settled":
                entry = QUOTES.entry(order_hex) or {}
                settled = entry.get("settled") is not None
                # a settlement that is (or just was) in flight is still a paid body: it is released
                # only with the same fresh-signature proof as a cached one
                if not _refetch_ok(
                    CHAIN.w3, CHAIN.tab, self.headers.get("X-PAYMENT-REFETCH"),
                    session_id, order_id, s["key"],
                ):
                    return self._challenge(
                        path,
                        ("payment settled — re-download needs a fresh signature" if settled
                         else "settlement pending — re-download needs a fresh signature"),
                        "add X-PAYMENT-REFETCH: base64({sessionId, orderId, issuedAt, signature})",
                        order_id=order_hex,
                    )
                # recorded as settled but no body cached (the data read failed on the first try):
                # rebuild it now, instead of answering "pending" for a transaction that is mined
                if settled and self._rebuild_from_chain(path, order_hex, session_id) is None:
                    return
                if self._serve_if_pending(
                    order_hex, path, price, session_id, payee, amount, order_id, signature
                ):
                    return
                return self._challenge(
                    path, "settlement pending",
                    "a transaction for this order id was broadcast; retry in a moment",
                    order_id=order_hex, issue_quote=False,
                )
            return refuse("quote not usable", quote_why)

        # a retry of a settled payment was answered above; only a *new* payment needs time left
        if deadline <= now + MIN_DEADLINE:
            return refuse("expired quote", "sign a fresh Charge with a later deadline")
        if deadline > now + 600:
            return refuse("deadline too far", "deadline must be within 10 minutes")

        # 2. One payment per order id: the contract has the final word. Checked after the cached
        #    answer above, because a landed payment is exactly what makes the order id used.
        try:
            if CHAIN.tab.functions.orderUsed(session_id, order_id).call():
                return refuse("order already settled", "each orderId can be paid once")
        except Exception as exc:
            return refuse("cannot read order state", str(exc))

        q = tab402.quote(CHAIN.tab, session_id, payee, amount, memo)
        code, failing = int(q["code"]), int(q["failing"])
        if code != 0:
            detail = f"session {failing}: {tab402.REASON.get(code, 'refused')}"
            if code in (13, 14):
                detail += f" (published {tab402.fmt(int(q.get('published') or 0))})"
            return refuse("policy refused the charge", detail)

        # 3b. Reserve the quote before touching the chain; release it again if settlement fails
        #     for a reason that is not the payment's fault. A reservation that cannot be written
        #     down is rolled back inside `claim`, so refusing here costs nobody anything.
        try:
            claimed, why = QUOTES.claim(order_hex, path, price, session_id=session_id)
        except StoreError as exc:
            return self._json(503, {
                "error": "the merchant cannot record this order right now; nothing was charged",
                "detail": _short(exc),
                "charged": False,
            })
        if not claimed:
            return refuse("quote not usable", why)

        # 4. Settle: the merchant pays the gas, the tab pays the merchant. The policy, deadline
        #    and replay checks that ran before the lock are repeated inside it, because another
        #    payment may have landed in between.
        try:
            with CHAIN.lock:
                q2 = tab402.quote(CHAIN.tab, session_id, payee, amount, memo)
                code2, failing2 = int(q2["code"]), int(q2["failing"])
                if code2 != 0:
                    QUOTES.release(order_hex)
                    extra = f" (published {tab402.fmt(int(q2.get('published') or 0))})" if code2 in (13, 14) else ""
                    return self._challenge(
                        path,
                        "policy refused the charge",
                        f"session {failing2}: {tab402.REASON.get(code2, 'refused')}{extra}",
                    )
                if int(time.time()) > deadline - MIN_DEADLINE:
                    QUOTES.release(order_hex)
                    return refuse("expired quote", "the deadline passed before settlement")
                # dry-run the exact call first: a contract-wallet signature that the chain will
                # refuse costs the relayer gas, so it is caught here instead of in a mined revert
                try:
                    CHAIN.tab.functions.charge(
                        session_id, payee, amount, order_id, deadline, memo, signature
                    ).call({"from": CHAIN.relayer.address})
                except Exception as exc:
                    QUOTES.release(order_hex)
                    return refuse("settlement would revert", _short(exc))
                rc = tab402.charge(
                    CHAIN.w3, CHAIN.relayer, CHAIN.tab, session_id, payee, amount, order_id, deadline, memo, signature,
                    on_broadcast=lambda h: QUOTES.note_tx(order_hex, h),
                )
        except Exception as exc:
            pending = QUOTES.pending_tx(order_hex)
            if pending:
                rc = self._receipt_or_none(pending)
                if rc is not None and int(rc.get("status", 0)) != 1:
                    QUOTES.release(order_hex)
                    return refuse("settlement reverted on chain", pending)
                if rc is not None and _has_charged_event(rc, session_id, payee, amount, order_id):
                    if self._deliver_settled(order_hex, path, payee, amount, order_id, session_id, pending, signature):
                        return
                # the transaction may still land: keep the quote reserved and say so
                return self._challenge(
                    path, "settlement pending",
                    f"transaction {pending} was broadcast; retry in a moment",
                    order_id=order_hex, issue_quote=False,
                )
            QUOTES.release(order_hex)
            return refuse("settlement failed", _short(exc))

        if rc["status"] == 1 and not _has_charged_event(rc, session_id, payee, amount, order_id):
            QUOTES.release(order_hex)
            return refuse("settlement not confirmed", "no matching Charged event in the receipt")
        if rc["status"] != 1:
            QUOTES.release(order_hex)
        tx_hash = rc["transactionHash"].to_0x_hex()
        receipt = {
            "success": rc["status"] == 1,
            "network": NETWORK,
            "txHash": tx_hash,
            "explorer": tab402.explorer_tx(tx_hash) if CHAIN.w3.eth.chain_id == tab402.AEVUM_CHAIN_ID else "",
            "blockNumber": int(rc["blockNumber"]),
            "amount": str(amount),
            "asset": "tUSD8",
            "payTo": payee,
            **receipt_split(CHAIN.tab, rc, session_id, order_id, amount, payee),
            "orderId": "0x" + order_id.hex(),
            "sessionId": session_id,
            "settledAt": now,
        }
        if rc["status"] != 1:
            return refuse("settlement reverted on chain", tx_hash)

        # 5. The money has moved. Record the settlement *before* reading the data: `dataset()` goes
        #    to the RPC and can fail, and if it did before this record existed the order would look
        #    unsettled to `recover()` — the buyer would be told nothing was paid and pay again.
        #    Recorded first, the same failure leaves a settled order whose body can be rebuilt.
        CHAIN.invalidate()  # the bars and the receipt table just changed
        self._deliver_paid(order_hex, path, receipt, tx_hash, signature, session_id)
        refresh_state_async()

    # -- demo controls (local only) -------------------------------------
    def _redownload(self, path: str, header: str) -> None:
        """Deliver a settled body to the key holder, addressed by the order id alone.

        This is the "my response was lost" path: the buyer's agent knows the order id it paid for,
        signs a fresh `Refetch` proof, and gets the same body back without paying again. The public
        `charge` signature is never enough on its own, and only the session that paid may read it.
        """
        try:
            payload = json.loads(base64.b64decode(header))
            order_hex = str(payload["orderId"]).lower()
            session_id = int(payload["sessionId"])
            order_id = bytes.fromhex(order_hex.removeprefix("0x"))
        except Exception:
            return self._json(400, {"error": "X-PAYMENT-REFETCH must be base64 JSON with sessionId, orderId, issuedAt, signature"})
        if len(order_id) != 32:
            return self._json(400, {"error": "orderId must be 32 bytes"})
        # 1. the caller must hold the key of the session it names
        try:
            key = tab402.session(CHAIN.tab, session_id)["key"]
        except Exception as exc:
            return self._json(503, {"error": "cannot read the session", "detail": _short(exc)})
        if not _refetch_ok(CHAIN.w3, CHAIN.tab, header, session_id, order_id, key):
            return self._json(403, {
                "error": "that proof does not convince the merchant you hold the session key",
                "detail": "sign Refetch(sessionId, orderId, issuedAt) with the session key, within 5 minutes",
            })
        # 2. …and it must be the session that paid, not merely any session on this tab
        result = QUOTES.recall_any(order_hex, path)
        if result is not None:
            paid_by = result.get("sessionId")
            if paid_by is None or int(paid_by) != session_id:
                return self._json(403, {
                    "error": "this order was settled by another session",
                    "detail": "recover with the session that paid for it",
                })
            return self._json(
                200, result["body"],
                {"X-PAYMENT-RESPONSE": base64.b64encode(json.dumps(result["receipt"]).encode()).decode()},
            )
        # 2b. the order record itself may name a different resource: that is not a recovery
        entry = QUOTES.entry(order_hex)
        if entry is not None:
            bound = entry.get("resource")
            if bound not in (None, path):
                return self._json(403, {
                    "error": "that order was settled for another resource",
                    "detail": f"order {order_hex[:12]}… paid for {bound}; a re-download reads the "
                              f"resource that was paid for, never a second one",
                    "resource": bound,
                })
            if entry.get("sessionId") is not None and int(entry["sessionId"]) != session_id:
                return self._json(403, {
                    "error": "this order was settled by another session",
                    "detail": "recover with the session that paid for it",
                })
        # 3. the answer may have been lost after the charge landed: the chain knows
        rebuilt = self._rebuild_from_chain(path, order_hex, session_id)
        if rebuilt is None:
            return  # `_rebuild_from_chain` already wrote the 200
        if rebuilt == "foreign-resource":
            return self._json(403, {
                "error": "that order was paid for another resource",
                "detail": ("the payment is bound to a different resource: the session key signed "
                           "memo = keccak256(path) for the path it bought, and the Charged event "
                           "on chain keeps that binding"),
            })
        if rebuilt == "unreadable":
            return self._json(503, {
                "error": "the merchant cannot check that order right now; nothing was charged again",
                "detail": "retry the re-download in a moment",
            })
        # 4. a broadcast this order is still waiting on: say so, with the same order id, so the
        # client retries the recovery instead of taking a fresh quote and paying a second time
        pending = QUOTES.pending_tx(order_hex)
        if pending:
            return self._challenge(
                path, "settlement pending",
                f"transaction {pending} was broadcast for this order; retry the re-download in a moment",
                order_id=order_hex, issue_quote=False,
            )
        return self._challenge(
            path, "no settled payment for that order id",
            "the order must have been settled under this resource; ask for a fresh 402 to pay",
            order_id=order_hex,
        )

    # -- delivering a paid order -----------------------------------------
    def _paid_body(self, order_hex: str, path: str, receipt: dict, tx_hash: str | None,
                   signature: str, session_id: int) -> dict:
        """Assemble the paid answer once the settlement itself is recorded.

        The only step that can fail here is the data read, and it must not cost the buyer the sale:
        when `dataset()` raises, the receipt still goes out (200) with `dataUnavailable` and a retry
        hint, and no body is cached, so a `X-PAYMENT-REFETCH` for the same order re-reads the data
        instead of telling the buyer that nothing was paid.
        """
        unavailable = None
        try:
            data = dataset(path, session_id)
        except Exception as exc:
            # never an empty marker: an empty string reads as "fine" to the client below
            data = None
            unavailable = _short(exc) or exc.__class__.__name__ or "the data source failed"
            _warn("paid order %s settled but its data read failed (%s); handing back the receipt",
                  order_hex[:12], unavailable)
        body = {
            "resource": path,
            "data": data,
            "paid": {"amount": receipt["amount"], "asset": "tUSD8", "txHash": tx_hash},
            "receipt": receipt,
        }
        if unavailable is None:
            QUOTES.remember(order_hex, body, receipt, signature, session_id=session_id)
        else:
            body["dataUnavailable"] = unavailable
            body["retry"] = (
                "the charge is settled and will not be taken again: GET this resource with "
                "X-PAYMENT-REFETCH for the same orderId to fetch the data"
            )
        return body

    def _deliver_paid(self, order_hex: str, path: str, receipt: dict, tx_hash: str | None,
                      signature: str, session_id: int) -> bool:
        """Write the settlement down, then the body, then the 200. Returns True when it was sent.

        The order of the two writes is the point: the receipt is durable before anything that can
        fail, so a crash or an RPC error here leaves a settled order that `recover()` can finish,
        never an order that looks unpaid.
        """
        QUOTES.remember_settlement(order_hex, receipt, signature, session_id=session_id)
        body = self._paid_body(order_hex, path, receipt, tx_hash, signature, session_id)
        self._json(
            200,
            body,
            {"X-PAYMENT-RESPONSE": base64.b64encode(json.dumps(receipt).encode()).decode()},
        )
        return True

    def _rebuild_from_chain(self, path: str, order_hex: str, session_id: int) -> str | None:
        """Deliver a body the chain says was paid, even if the cached answer was lost.

        Three things must agree before anything is delivered, and each one answers a different
        question. `receiptOf` says this session paid this merchant for this order id. The `Charged`
        log says *which resource* that payment bought: its memo is `keccak256(path)`, signed by the
        session key and emitted by the contract. The local quote, when it survived, may only make
        the test stricter.

        The memo is what closes "buy A, re-download B": an order paid for one path cannot be
        redeemed for another even when the store has no record of it and the other path happens to
        cost the same, because the chain itself carries the binding.

        Returns `None` when the body was delivered, otherwise a reason code — `foreign-resource`
        (the payment is bound to another path), `not-paid` (no sale this server can see) or
        `unreadable` (the chain could not be asked and no local record fills the gap).
        """
        entry = QUOTES.entry(order_hex)
        if entry is not None:
            if entry.get("resource") != path:
                return "foreign-resource"
            if entry.get("sessionId") is not None and int(entry["sessionId"]) != int(session_id):
                return "foreign-resource"
        order_id = bytes.fromhex(order_hex.removeprefix("0x"))
        try:
            r = CHAIN.tab.functions.receiptOf(int(session_id), order_id).call()
            amount, fee = int(r[2]), int(r[3])
        except Exception:
            return "unreadable"
        if amount <= 0:
            return "not-paid"  # no stored receipt: nothing was settled under this order
        if str(r[0]).lower() != MERCHANT_ADDRESS.lower():
            return "not-paid"  # not our sale: anyone can call charge() with an order id we issued
        # 1. The chain's own resource binding: the memo of the `Charged` event for this order.
        #    Read only when the local record cannot answer (a lost store): when the order record is
        #    there, it already names the resource, and a chain round trip would only cost latency.
        if entry is None:
            state, chain_memo = _charged_memo_for(session_id, r[0], order_id, int(r[4]))
            if state == "none":
                # receiptOf holds an amount, yet the tab never emitted Charged for it: not a sale
                # this server can reason about, so nothing is delivered.
                return "not-paid"
            if state == "error":
                # with no local record and no log, nothing proves which resource was bought
                return "unreadable"
            if chain_memo != tab402.resource_memo(path):
                return "foreign-resource"  # paid for another resource
            binding = "memo keccak256(path) verified in the Charged event"
        else:
            chain_memo = None
            binding = "merchant's own order record (the order was quoted for this path)"
        catalogue = int(RESOURCES[path]["price"])
        floor = catalogue if entry is None else max(catalogue, int(entry.get("price") or 0))
        if amount < floor:
            return "not-paid"
        receipt = {
            "scheme": "tab402-exact",
            "network": NETWORK,
            "sessionId": int(session_id),
            "payee": r[0],
            "amount": str(amount),
            "fee": str(fee),
            "merchantAmount": str(amount - fee),
            "orderId": order_hex,
            "settledAt": int(r[4]),
            "memo": "0x" + chain_memo.hex() if chain_memo is not None else None,
            "resourceBinding": binding,
            "recovered": "rebuilt from receiptOf after a lost response",
        }
        # the entry bound this sale to one resource: if two recoveries raced, only the one that
        # wrote the entry (or asked for the same resource) may deliver
        if not QUOTES.adopt(order_hex, receipt, path, amount, session_id):
            return "foreign-resource"
        # `_deliver_paid` writes the response, so the caller must not fall through to a 402
        self._deliver_paid(order_hex, path, receipt, None, "", session_id)
        return None

    def _receipt_or_none(self, tx_hash: str) -> dict | None:
        try:
            return CHAIN.w3.eth.get_transaction_receipt(tx_hash)
        except Exception:
            return None

    def _deliver_settled(self, order_hex: str, path: str, payee: str, amount: int, order_id: bytes,
                         session_id: int, tx_hash: str, signature: str) -> bool:
        """Answer a payment whose transaction is already mined.

        Used when the response of the original request was lost: the order id is `used` and the
        transaction is on chain, so the money is spent and the data must still be delivered.
        """
        rc = self._receipt_or_none(tx_hash)
        if rc is None:
            return False
        if int(rc.get("status", 0)) != 1:
            QUOTES.release(order_hex)  # a reverted broadcast is terminal, not pending
            return False
        if not _has_charged_event(rc, session_id, payee, amount, order_id):
            return False
        receipt = {
            "success": True,
            "network": NETWORK,
            "txHash": tx_hash,
            "explorer": tab402.explorer_tx(tx_hash) if CHAIN.w3.eth.chain_id == tab402.AEVUM_CHAIN_ID else "",
            "blockNumber": int(rc.get("blockNumber", 0)),
            "amount": str(amount),
            "asset": "tUSD8",
            "payTo": payee,
            **receipt_split(CHAIN.tab, rc, session_id, order_id, amount, payee),
            "orderId": "0x" + order_id.hex(),
            "sessionId": session_id,
            "settledAt": int(time.time()),
        }
        CHAIN.invalidate()
        return self._deliver_paid(order_hex, path, receipt, tx_hash, signature, session_id)

    def _serve_if_pending(self, order_hex: str, path: str, price: int, session_id: int, payee: str,
                          amount: int, order_id: bytes, signature: str) -> bool:
        """A broadcast settlement may have landed after the client gave up: deliver it."""
        pending = QUOTES.pending_tx(order_hex)
        if not pending:
            return False
        return self._deliver_settled(order_hex, path, payee, amount, order_id, session_id, pending, signature)

    def _demo_authorized(self) -> bool:
        """True when this request carries the demo token (or none is configured)."""
        return not DEMO_TOKEN or self.headers.get("X-Demo-Token") == DEMO_TOKEN

    def _demo_guard(self, owner_action: bool = True) -> bool:
        if not DEMO_MODE:
            self._json(403, {"error": "demo endpoints are disabled", "hint": "set DEMO_MODE=1 locally"})
            return False
        if owner_action and not self._demo_authorized():
            self._json(401, {
                "error": "the owner controls (revoke / withdraw) need the demo token",
                "hint": "open the dashboard with ?token=… ; buying is open to everyone",
            })
            return False
        return True

    def _demo_buy(self, query: dict) -> None:
        if not self._demo_guard(owner_action=False):
            return
        if not self._demo_authorized() and not PUBLIC_BUY:
            return self._json(401, {"error": "demo purchases are token-gated", "hint": "open the dashboard with ?token=…"})
        if not self._demo_authorized() and not _demo_buy_rate_ok(_client_ip(self)):
            return self._json(429, {"error": f"this demo allows {DEMO_BUY_MAX} purchases per hour per visitor"})
        from agent.agent import Agent

        agent_id = (query.get("agent") or ["a"])[0]
        resource = (query.get("resource") or ["/api/v1/market-signal"])[0]
        if resource not in RESOURCES:
            return self._json(400, {"error": "unknown resource", "resource": resource})
        suffix = agent_id.upper()
        key = os.environ.get(f"AGENT_{suffix}_KEY")
        sid = os.environ.get(f"AGENT_{suffix}_SESSION")
        if not key or not sid:
            return self._json(400, {"error": f"agent {agent_id} is not configured on this server"})
        # the agent talks to this server over loopback: never to a host the request supplied
        agent = Agent(agent_id, key, int(sid), RPC_URL, TAB_ADDRESS)
        result = agent.buy(f"http://127.0.0.1:{PORT}", resource, max_price=RESOURCES[resource]["price"])
        self._json(200 if result.ok else 402, result.as_dict())

    def _demo_session(self, body: dict) -> None:
        """Open a small session on the demo tab for the address the visitor connected.

        This is the "be the agent" path: the demo owner key opens a 0.30 tUSD8 session for a
        wallet the visitor controls, and the visitor then signs charges with that wallet. Their
        key never leaves their wallet, they need no tUSD8 and no gas, and the caps are real: one
        0.20 purchase settles, the 0.35 resource is refused by the per-charge cap, and a second
        purchase is refused by the window budget. Rate limited per visitor, and refused once the
        tab drops to the floor kept for the demo buttons.
        """
        if not self._demo_guard(owner_action=False):
            return
        if not OWNER_KEY:
            return self._json(400, {"error": "OWNER_KEY not configured"})
        assert CHAIN is not None
        raw = str(body.get("address") or body.get("key") or "").strip()
        if not tab402.Web3.is_address(raw):
            return self._json(400, {"error": "address must be a 0x… EVM address"})
        key = tab402.Web3.to_checksum_address(raw)
        owner = CHAIN.w3.eth.account.from_key(OWNER_KEY)
        try:
            tab_owner = CHAIN.tab.functions.owner().call()
        except Exception as exc:
            return self._json(502, {"error": _short(exc)})
        if owner.address.lower() != tab_owner.lower():
            return self._json(400, {"error": "OWNER_KEY does not control this tab"})
        balance = CHAIN.balance()
        if balance < DEMO_SESSION_FLOOR:
            return self._json(
                503,
                {"error": "the demo tab is below the floor kept for its buttons", "balance": balance,
                 "hint": "try the demo agents instead, or come back after a top-up"},
            )
        if not _demo_session_rate_ok(_client_ip(self)):
            return self._json(429, {"error": f"this demo opens {DEMO_SESSION_MAX} sessions per visitor per hour"})
        policy = (
            DEMO_SESSION_CAP,          # perChargeCap
            DEMO_SESSION_CAP,          # windowCap
            DEMO_SESSION_CAP,          # totalCap
            3600,                      # epochLength: one hour
            int(time.time()) + 7200,   # expiresAt: two hours
            False,                     # allowDelegate
            b"visitor session".ljust(32, b"\x00"),  # ASCII label: keccak() output is not readable text
        )
        try:
            fn = CHAIN.tab.functions.openSession(key, 0, policy, [MERCHANT_ADDRESS])
            rc = tab402.send(CHAIN.w3, owner, fn, gas=700_000)
        except Exception as exc:
            return self._json(502, {"error": _short(exc), "status": 0})
        ok = rc["status"] == 1
        session_id = None
        if ok:
            CHAIN.invalidate()
            refresh_state_async()
            try:
                session_id = int(CHAIN.tab.functions.lastSessionId().call())
            except Exception:
                session_id = None
        self._json(
            200 if ok else 502,
            {
                "sessionId": session_id,
                "key": key,
                "tab": TAB_ADDRESS,
                "payee": MERCHANT_ADDRESS,
                "policy": {
                    "perChargeCap": DEMO_SESSION_CAP,
                    "windowCap": DEMO_SESSION_CAP,
                    "totalCap": DEMO_SESSION_CAP,
                    "epochLength": 3600,
                    "expiresIn": 7200,
                },
                "txHash": rc["transactionHash"].to_0x_hex(),
                "status": rc["status"],
                "error": None if ok else "transaction reverted on chain",
            },
        )

    def _demo_revoke(self, body: dict) -> None:
        if not self._demo_guard():
            return
        if not OWNER_KEY:
            return self._json(400, {"error": "OWNER_KEY not configured"})
        assert CHAIN is not None
        session_id = int(body.get("sessionId", 1))
        owner = CHAIN.w3.eth.account.from_key(OWNER_KEY)
        if owner.address.lower() != CHAIN.tab.functions.owner().call().lower():
            return self._json(400, {"error": "OWNER_KEY does not control this tab"})
        fn = CHAIN.tab.functions.revokeSession(session_id)
        try:
            rc = tab402.send(CHAIN.w3, owner, fn, gas=300_000)
        except Exception as exc:
            return self._json(502, {"error": _short(exc), "revoked": session_id, "status": 0})
        ok = rc["status"] == 1
        if ok:
            CHAIN.invalidate()
            refresh_state_async()
        self._json(
            200 if ok else 502,
            {
                "revoked": session_id,
                "txHash": rc["transactionHash"].to_0x_hex(),
                "status": rc["status"],
                "error": None if ok else "transaction reverted on chain",
            },
        )

    def _demo_withdraw(self, body: dict) -> None:
        if not self._demo_guard():
            return
        if not OWNER_KEY:
            return self._json(400, {"error": "OWNER_KEY not configured"})
        assert CHAIN is not None
        amount = int(body.get("amount", 0))
        if amount <= 0:
            return self._json(400, {"error": "amount must be positive"})
        available = CHAIN.balance()
        if amount > available:
            # withdraw what is there instead of reverting on a hard-coded amount
            amount = available
        if amount <= 0:
            return self._json(400, {"error": "nothing left to withdraw", "balance": 0})
        owner = CHAIN.w3.eth.account.from_key(OWNER_KEY)
        try:
            rc = tab402.send(CHAIN.w3, owner, CHAIN.tab.functions.withdraw(amount), gas=200_000)
        except Exception as exc:
            return self._json(502, {"error": _short(exc), "withdrawn": 0, "status": 0})
        ok = rc["status"] == 1
        if ok:
            CHAIN.invalidate()
            refresh_state_async()
        self._json(
            200 if ok else 502,
            {
                "withdrawn": amount if ok else 0,
                "txHash": rc["transactionHash"].to_0x_hex(),
                "status": rc["status"],
                "error": None if ok else "transaction reverted on chain",
            },
        )


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 32

    def __init__(self, *args, max_workers: int = 16, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._slots = threading.BoundedSemaphore(max_workers)

    def process_request(self, request, client_address):  # bound the number of live handlers
        if not self._slots.acquire(blocking=False):
            try:
                request.sendall(b"HTTP/1.1 503 Service Unavailable\r\ncontent-length: 0\r\nconnection: close\r\n\r\n")
            except OSError:
                pass
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except Exception:
            self._slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._slots.release()


def _preflight(chain: "Chain") -> None:
    """Fail fast if the RPC is not the network we think, or the tab is not there."""
    chain_id = chain.w3.eth.chain_id
    if CHAIN_ID and chain_id != CHAIN_ID:
        raise SystemExit(f"refusing to start: RPC is chain {chain_id}, expected {CHAIN_ID}")
    if not chain.w3.eth.get_code(chain.tab.address):
        raise SystemExit(f"refusing to start: no contract at {TAB_ADDRESS} on chain {chain_id}")
    token = chain.tab.functions.token().call()
    if token.lower() != tab402.TUSD8.lower():
        raise SystemExit(f"refusing to start: tab settles in {token}, this server prices tUSD8")


def main() -> int:
    global CHAIN
    CHAIN = Chain()
    _preflight(CHAIN)
    if not DEMO_MODE:
        print("demo endpoints disabled (DEMO_MODE=0)")
    # build the first snapshot in the background: the first visitor should not wait for 16 sessions
    threading.Thread(target=lambda: state() if True else None, daemon=True).start()
    # the lab reads the tree a second time; warm it too, so its first visitor gets an answer at once
    def warm_lab() -> None:
        """Build the tree and the six verdicts once, so the first visitor gets a finished answer."""
        try:
            _lab_snapshot(force=True)
            lab_payload(force=True)
        except Exception:
            pass

    threading.Thread(target=warm_lab, daemon=True).start()

    def warm_inspector() -> None:
        """Keep the demo tab's inspector payload warm: a cold read is 70 `eth_call`s over a session
        tree of a dozen sessions, and the page asks for it on load.

        Rebuilds directly rather than calling `inspect_tab()`: that would answer from its own cache
        on the tick before the TTL expires, leaving a window where a visitor pays for the rebuild.
        """
        key = TAB_ADDRESS.lower()
        while True:
            try:
                snap = tab_snapshot(CHAIN.w3, TAB_ADDRESS)
                with _TAB_VIEW_LOCK:
                    _TAB_VIEWS[key] = (time.time(), snap)
            except Exception:
                pass
            time.sleep(45)

    threading.Thread(target=warm_inspector, daemon=True).start()
    server = Server((HOST, PORT), Handler)
    print(f"tab402 merchant on http://{HOST}:{PORT}  chain={CHAIN.w3.eth.chain_id}  tab={TAB_ADDRESS}")
    print(f"merchant={MERCHANT_ADDRESS}  demo_mode={DEMO_MODE}")
    exposed = HOST not in ("127.0.0.1", "localhost", "::1")
    # A reverse proxy in front hides `exposed`, so the owner key is the real tell: if it is on this
    # server, the withdraw/revoke buttons must be behind a token no matter what HOST says.
    if DEMO_MODE and not DEMO_TOKEN and (exposed or OWNER_KEY):
        print("refusing to start: demo owner controls (withdraw/revoke) would be reachable without a token")
        print("set DEMO_ADMIN_TOKEN, drop OWNER_KEY from this host, or run with DEMO_MODE=0")
        return 2
    if exposed:
        print(f"serving on {HOST}:{PORT} (demo controls: {'token-protected' if DEMO_TOKEN else 'off'})")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
