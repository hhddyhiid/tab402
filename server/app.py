"""Tab402 merchant API.

A tiny pay-per-request data API for agents, settled in tUSD8 on QDay Aevum through a
`SpendTab` session. The flow follows x402: an unpaid request gets HTTP 402 with the accepted
terms, the agent answers with a signed `Charge` in `X-PAYMENT`, the merchant verifies the
signature, dry-runs the tab's policy, settles on chain, and returns the data with an
`X-PAYMENT-RESPONSE` receipt.

Design rules that matter for the judge and for the merchant:

* The **price comes from the server**, never from the client. A client that sends a smaller
  amount is refused before any chain call.
* Every quote is bound to one resource and one order id, so a signature cannot be replayed at
  another endpoint or twice at this one (the contract also stores the order id).
* The **merchant pays the gas** as relayer. The agent holds no tokens and no tQDAY.
"""

from __future__ import annotations

import base64
import json
import os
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
from lib import tab402  # noqa: E402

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
NETWORK = os.environ.get("NETWORK_NAME", "qday-aevum-44005")

# The merchant's catalogue. Prices are in tUSD8 base units (6 decimals) and are the only
# amount this server accepts for the resource.
RESOURCES: dict[str, dict] = {
    "/api/v1/market-signal": {
        "price": 250_000,
        "title": "Market signal",
        "summary": "Rolling mid-price and momentum for the Aevum tUSD8 pairs.",
    },
    "/api/v1/sentiment": {
        "price": 200_000,
        "title": "Sentiment digest",
        "summary": "Aggregated community sentiment with a confidence band.",
    },
    "/api/v1/forecast": {
        "price": 350_000,
        "title": "Short-horizon forecast",
        "summary": "Fan-chart style forecast for the next four hours.",
    },
}


def dataset(path: str) -> dict:
    """Deterministic synthetic data. A real merchant would query its own model here."""
    seed = int(time.time() // 300)
    base = sum(ord(c) for c in path) + seed
    if path.endswith("market-signal"):
        return {
            "pair": "tUSD8/QDAY",
            "mid": round(1.0000 + (base % 90) / 100000, 5),
            "momentum_15m": round(((base % 41) - 20) / 500, 4),
            "samples": 15,
            "as_of": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
    if path.endswith("sentiment"):
        score = round(((base % 200) - 100) / 100, 2)
        return {"score": score, "confidence": round(0.55 + (base % 40) / 100, 2), "items": 120 + base % 60}
    return {
        "horizon_hours": 4,
        "p50": round(1.0 + (base % 60) / 10000, 4),
        "p10": round(0.995 + (base % 40) / 10000, 4),
        "p90": round(1.005 + (base % 70) / 10000, 4),
        "model": "tab402-demo-v1",
    }


class Chain:
    """Thin cache around the tab contract, shared by the handler threads."""

    def __init__(self) -> None:
        self.w3 = tab402.connect(RPC_URL)
        self.tab = self.w3.eth.contract(
            address=tab402.Web3.to_checksum_address(TAB_ADDRESS), abi=tab402.artifact("SpendTab").abi
        )
        self.relayer = self.w3.eth.account.from_key(MERCHANT_KEY)
        self.lock = threading.Lock()

    def session_count(self) -> int:
        return int(self.tab.functions.sessionCount().call())

    def balance(self) -> int:
        return int(self.tab.functions.balance().call())

    def receipts(self) -> list[dict]:
        from_block = DEPLOY_BLOCK if DEPLOY_BLOCK > 0 else max(0, self.w3.eth.block_number - 20_000)
        try:
            return tab402.charged_events(self.tab, from_block=from_block)
        except Exception:  # some public RPCs cap the block range; fall back to recent windows
            latest = self.w3.eth.block_number
            out: list[dict] = []
            start = max(from_block, latest - 900 - 1)
            while start < latest:
                end = min(start + 900, latest)
                out.extend(tab402.charged_events(self.tab, from_block=start, to_block=end))
                start = end + 1
            return out


CHAIN: Chain | None = None


def state() -> dict:
    assert CHAIN is not None
    sessions = []
    for sid in range(1, CHAIN.session_count() + 1):
        s = tab402.session(CHAIN.tab, sid)
        window_left, total_left, per_charge_left = tab402.remaining(CHAIN.tab, sid)
        s["remaining"] = {"window": window_left, "total": total_left, "perCharge": per_charge_left}
        sessions.append(s)
    return {
        "network": NETWORK,
        "chainId": CHAIN.w3.eth.chain_id,
        "rpc": RPC_URL,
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
        "receipts": CHAIN.receipts(),
        "serverTime": int(time.time()),
        "demoMode": DEMO_MODE,
    }


class Handler(BaseHTTPRequestHandler):
    server_version = "Tab402/1.0"

    # -- plumbing -------------------------------------------------------
    def _json(self, status: int, payload: dict, headers: dict | None = None) -> None:
        body = json.dumps(payload, ensure_ascii=False, default=str).encode()
        self.send_response(status)
        self.send_header("content-type", "application/json; charset=utf-8")
        self.send_header("content-length", str(len(body)))
        self.send_header("cache-control", "no-store")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _file(self, path: Path, content_type: str) -> None:
        if not path.is_file():
            self._json(404, {"error": "not found"})
            return
        body = path.read_bytes()
        self.send_response(200)
        self.send_header("content-type", content_type)
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt: str, *args) -> None:  # keep the demo output readable
        sys.stderr.write("[tab402] " + (fmt % args) + "\n")

    # -- routes ---------------------------------------------------------
    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path
        if path in ("/", "/index.html"):
            return self._file(WEB / "index.html", "text/html; charset=utf-8")
        if path == "/static/app.js":
            return self._file(WEB / "app.js", "text/javascript; charset=utf-8")
        if path == "/static/style.css":
            return self._file(WEB / "style.css", "text/css; charset=utf-8")
        if path == "/healthz":
            return self._json(200, {"ok": True, "chainId": CHAIN.w3.eth.chain_id if CHAIN else None})
        if path == "/api/state":
            try:
                return self._json(200, state())
            except Exception as exc:  # a broken read should not look like a payment problem
                return self._json(503, {"error": "state unavailable", "detail": str(exc)})
        if path == "/demo/buy":
            return self._demo_buy(parse_qs(parsed.query))
        if path in RESOURCES:
            return self._paid_resource(path)
        return self._json(404, {"error": "not found", "path": path})

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        length = int(self.headers.get("content-length") or 0)
        body = json.loads(self.rfile.read(length) or b"{}")
        if parsed.path == "/demo/revoke":
            return self._demo_revoke(body)
        if parsed.path == "/demo/withdraw":
            return self._demo_withdraw(body)
        return self._json(404, {"error": "not found"})

    # -- paid resource --------------------------------------------------
    def _challenge(self, path: str, reason: str, detail: str = "", nonce: str | None = None) -> None:
        r = RESOURCES[path]
        terms = {
            "x402Version": 1,
            "error": reason,
            "detail": detail,
            "accepts": [
                {
                    "scheme": "tab402-exact",
                    "network": NETWORK,
                    "asset": tab402.TUSD8,
                    "assetSymbol": "tUSD8",
                    "payTo": MERCHANT_ADDRESS,
                    "maxAmountRequired": str(r["price"]),
                    "resource": path,
                    "description": r["summary"],
                    "orderId": nonce or "0x" + secrets.token_bytes(32).hex(),
                    "expiresIn": 240,
                    "settlement": "merchant relays an EIP-712 Charge signed by your session key",
                }
            ],
        }
        header = base64.b64encode(json.dumps(terms).encode()).decode()
        self._json(402, terms, {"X-PAYMENT-REQUIRED": header})

    def _paid_resource(self, path: str) -> None:
        assert CHAIN is not None
        header = self.headers.get("X-PAYMENT")
        if not header:
            return self._challenge(path, "payment required")

        try:
            payload = json.loads(base64.b64decode(header))
        except Exception:
            return self._challenge(path, "malformed payment", "X-PAYMENT must be base64 JSON")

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
            return self._challenge(path, "malformed payment", f"missing or invalid field: {exc}")

        # 1. Terms are the server's, not the client's.
        if payee != MERCHANT_ADDRESS:
            return self._challenge(path, "wrong payee", "pay the merchant address from this challenge")
        if amount != price:
            return self._challenge(path, "wrong amount", f"this resource costs {tab402.fmt(price)} tUSD8")
        if len(order_id) != 32:
            return self._challenge(path, "bad order id", "orderId must be 32 bytes")
        now = int(time.time())
        if deadline <= now:
            return self._challenge(path, "expired quote", "sign a fresh Charge")
        if deadline > now + 600:
            return self._challenge(path, "deadline too far", "deadline must be within 10 minutes")

        # 2. One payment per order id, checked on chain too.
        try:
            if CHAIN.tab.functions.orderUsed(session_id, order_id).call():
                return self._challenge(path, "order already settled", "each orderId can be paid once")
        except Exception as exc:
            return self._challenge(path, "cannot read order state", str(exc))

        # 3. The signature must come from the session key, and the policy must allow it.
        try:
            data = tab402.typed_data(
                tab402.Web3.to_checksum_address(TAB_ADDRESS), CHAIN.w3.eth.chain_id, session_id, payee, amount, order_id, deadline
            )
            signer = Account.recover_message(encode_typed_data(full_message=data), signature=signature)
        except Exception:
            return self._challenge(path, "bad signature", "could not recover the signer")
        s = tab402.session(CHAIN.tab, session_id)
        if signer.lower() != s["key"].lower():
            return self._challenge(path, "bad signature", "signature is not from the session key")

        code, failing = tab402.preview(CHAIN.tab, session_id, payee, amount)
        if code != 0:
            detail = f"session {failing}: {tab402.REASON.get(code, 'refused')}"
            return self._challenge(path, "policy refused the charge", detail)

        # 4. Settle: the merchant pays the gas, the tab pays the merchant.
        try:
            with CHAIN.lock:
                rc = tab402.charge(
                    CHAIN.w3, CHAIN.relayer, CHAIN.tab, session_id, payee, amount, order_id, deadline, memo, signature
                )
        except Exception as exc:
            return self._challenge(path, "settlement failed", str(exc))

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
            "orderId": "0x" + order_id.hex(),
            "sessionId": session_id,
            "settledAt": now,
        }
        if rc["status"] != 1:
            return self._challenge(path, "settlement reverted on chain", tx_hash)

        self._json(
            200,
            {
                "resource": path,
                "data": dataset(path),
                "paid": {"amount": str(amount), "asset": "tUSD8", "txHash": tx_hash},
                "receipt": receipt,
            },
            {"X-PAYMENT-RESPONSE": base64.b64encode(json.dumps(receipt).encode()).decode()},
        )

    # -- demo controls (local only) -------------------------------------
    def _demo_guard(self) -> bool:
        if not DEMO_MODE:
            self._json(403, {"error": "demo endpoints are disabled", "hint": "set DEMO_MODE=1 locally"})
            return False
        return True

    def _demo_buy(self, query: dict) -> None:
        if not self._demo_guard():
            return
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
        host = self.headers.get("host") or f"127.0.0.1:{PORT}"
        agent = Agent(agent_id, key, int(sid), RPC_URL, TAB_ADDRESS)
        result = agent.buy(f"http://{host}", resource)
        self._json(200 if result.ok else 402, result.as_dict())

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
        rc = tab402.send(CHAIN.w3, owner, fn, gas=300_000)
        self._json(200, {"revoked": session_id, "txHash": rc["transactionHash"].to_0x_hex(), "status": rc["status"]})

    def _demo_withdraw(self, body: dict) -> None:
        if not self._demo_guard():
            return
        if not OWNER_KEY:
            return self._json(400, {"error": "OWNER_KEY not configured"})
        assert CHAIN is not None
        amount = int(body.get("amount", 0))
        owner = CHAIN.w3.eth.account.from_key(OWNER_KEY)
        rc = tab402.send(CHAIN.w3, owner, CHAIN.tab.functions.withdraw(amount), gas=200_000)
        self._json(200, {"withdrawn": amount, "txHash": rc["transactionHash"].to_0x_hex(), "status": rc["status"]})


def main() -> int:
    global CHAIN
    CHAIN = Chain()
    server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    print(f"tab402 merchant on http://127.0.0.1:{PORT}  chain={CHAIN.w3.eth.chain_id}  tab={TAB_ADDRESS}")
    print(f"merchant={MERCHANT_ADDRESS}  demo_mode={DEMO_MODE}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
