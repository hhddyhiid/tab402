"""Tab402 agent client.

The agent owns a *session key* and nothing else: no tUSD8, no native gas, no access to the
owner's wallet. It reads a 402 challenge, checks its own budget locally (so it can explain a
refusal before spending a signature), signs an EIP-712 `Charge`, and lets the merchant settle
it on chain. The on-chain policy is the real guard; the local check only improves the UX.

Run standalone:

    python3 agent/agent.py --server http://127.0.0.1:8402 --agent a --resource /api/v1/market-signal
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import secrets
import sys
import time
from urllib.parse import urlparse as _urlparse
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from lib import tab402  # noqa: E402

MAX_RESPONSE = 1 << 20  # a merchant response larger than this is not a receipt we need
USER_AGENT = "Tab402Agent/1.0 (+https://tab402.amerb.com)"  # identify ourselves to bot filters


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A signed payment must never follow a redirect: the header would go to another origin."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401
        return None


@dataclass
class Step:
    n: int
    action: str
    detail: str
    ok: bool = True

    def as_dict(self) -> dict:
        return {"n": self.n, "action": self.action, "detail": self.detail, "ok": self.ok}


@dataclass
class BuyResult:
    ok: bool
    status: int
    steps: list[Step] = field(default_factory=list)
    reason: str = ""
    data: dict | None = None
    payment: dict | None = None
    order_id: str | None = None  # set once a charge was signed, so a lost answer can be recovered

    def as_dict(self) -> dict:
        return {
            "ok": self.ok,
            "status": self.status,
            "reason": self.reason,
            "steps": [s.as_dict() for s in self.steps],
            "data": self.data,
            "payment": self.payment,
            "orderId": self.order_id,
        }


class Agent:
    def __init__(self, label: str, private_key: str, session_id: int, rpc: str, tab_address: str):
        self.label = label
        self.key = private_key
        self.session_id = int(session_id)
        self.w3 = tab402.connect(rpc)
        self.tab_address = tab402.Web3.to_checksum_address(tab_address)
        self.tab = self.w3.eth.contract(
            address=tab402.Web3.to_checksum_address(tab_address), abi=tab402.artifact("SpendTab").abi
        )
        self.address = tab402.Account.from_key(private_key).address

    # ------------------------------------------------------------------
    def _http(self, url: str, payment: str | None = None, refetch: str | None = None) -> tuple[int, dict, dict]:
        req = urllib.request.Request(url, headers={"accept": "application/json", "user-agent": USER_AGENT})
        if payment:
            req.add_header("X-PAYMENT", payment)
        if refetch:
            req.add_header("X-PAYMENT-REFETCH", refetch)
        opener = urllib.request.build_opener(_NoRedirect)
        try:
            with opener.open(req, timeout=120) as resp:
                body = resp.read(MAX_RESPONSE).decode()
                return resp.status, dict(resp.headers), json.loads(body) if body else {}
        except urllib.error.HTTPError as exc:
            body = exc.read(MAX_RESPONSE).decode(errors="replace")
            try:
                payload = json.loads(body)
            except json.JSONDecodeError:
                payload = {"raw": body[:400]}
            return exc.code, dict(exc.headers), payload
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, ValueError) as exc:
            return 0, {}, {"error": f"request failed: {str(exc)[:200]}"}

    # ------------------------------------------------------------------
    def buy(self, server: str, resource: str, max_price: int | None = None) -> BuyResult:
        """Buy one resource. `max_price` is a local ceiling: a challenge above it is refused
        before signing, so a hostile or compromised merchant cannot quote a larger amount."""
        steps: list[Step] = []
        url = server.rstrip("/") + resource

        # 1. Ask for the resource without paying.
        status, _headers, body = self._http(url)
        steps.append(Step(1, "request", f"GET {resource} -> HTTP {status}"))
        if status != 402:
            return BuyResult(False, status, steps, reason="expected a 402 challenge, got something else")

        accepts = (body.get("accepts") or [{}])[0]
        if not isinstance(accepts, dict):
            return BuyResult(False, 402, steps, reason="challenge is not an object")
        try:
            price = int(accepts.get("maxAmountRequired", body.get("price", 0)))
        except (TypeError, ValueError):
            return BuyResult(False, 402, steps, reason="challenge has no usable price")
        payee = accepts.get("payTo") or body.get("payTo")
        network = accepts.get("network", "")
        steps.append(
            Step(
                2,
                "challenge",
                f"402 from {network}: {tab402.fmt(price)} tUSD8 to {str(payee)[:10]}… for {accepts.get('resource', resource)}",
            )
        )

        # 2a. The challenge must be for *this* tab on *this* chain, and it must carry the order id
        #     the merchant will remember. A merchant that cannot produce either is not one we pay.
        problems = []
        if max_price is not None and price > max_price:
            problems.append(f"challenge asks {tab402.fmt(price)}, above the {tab402.fmt(max_price)} ceiling")
        if price <= 0:
            problems.append(f"challenge asks a non-positive amount ({price})")
        if not payee or not isinstance(payee, str):
            problems.append("challenge has no payee")
        if accepts.get("chainId") != self.w3.eth.chain_id:
            problems.append(f"chain id {accepts.get('chainId')} is not {self.w3.eth.chain_id}")
        if not accepts.get("tab"):
            problems.append("challenge does not name the tab")
        elif str(accepts["tab"]).lower() != self.tab.address.lower():
            problems.append("challenge is for another tab")
        try:
            order_id = bytes.fromhex(str(accepts["orderId"]).removeprefix("0x"))
        except Exception:
            order_id = b""
        if len(order_id) != 32:
            problems.append("challenge has no usable orderId")
        if problems:
            steps.append(Step(3, "refuse", "challenge failed verification: " + "; ".join(problems), ok=False))
            return BuyResult(False, 402, steps, reason="; ".join(problems))

        # 2. Local budget guard (the chain enforces the same limits again).
        window_left, total_left, per_charge_left = tab402.remaining(self.tab, self.session_id)
        cap = min(window_left, total_left, per_charge_left)
        steps.append(
            Step(
                3,
                "budget",
                f"session {self.session_id}: per-charge {tab402.fmt(per_charge_left)}, "
                f"window {tab402.fmt(window_left)}, lifetime {tab402.fmt(total_left)} left",
            )
        )
        # Ask with the resource named: with the tab's price list enforced the amount alone is not
        # enough to clear the price gate, and the agent should refuse to sign rather than discover
        # the refusal after a gas-paying relay.
        # the path the merchant's challenge names, falling back to the one we asked for
        paid_path = _urlparse(accepts.get("resource") or resource).path or resource
        q = tab402.quote(self.tab, self.session_id, payee, price, tab402.resource_memo(paid_path))
        code, failing = int(q["code"]), int(q["failing"])
        if code != 0 or price > cap:
            reason = tab402.REASON.get(code) or "amount above the remaining budget"
            if tab402.REASON.get(code) == "ok" and price > cap:
                reason = "amount above the remaining budget"
            # name the session in the delegation chain that refused, not just our own
            who = f"session {failing}" if failing else f"session {self.session_id}"
            steps.append(Step(4, "refuse", f"local guard: {who} — {reason} (not signing)", ok=False))
            return BuyResult(False, 402, steps, reason=f"{reason} ({who})")

        # 3. Sign the charge (the key never leaves the agent). The memo commits to the resource
        #    path and is part of the signature, so the merchant can prove what this paid for.
        deadline = int(time.time()) + 240
        # the merchant signs and checks the memo against the *path*: a query string is not part of
        # the resource and must not change the hash
        memo = tab402.resource_memo(_urlparse(resource).path or resource)
        signature = tab402.sign_charge(
            self.key, tab402.Web3.to_checksum_address(self.tab.address), self.w3.eth.chain_id,
            self.session_id, payee, price, order_id, deadline, memo,
        )
        steps.append(
            Step(4, "sign", f"EIP-712 Charge signed by {self.address[:10]}… for order {order_id.hex()[:8]}… (no gas, no token)")
        )

        # 4. Retry with the payment inside the header.
        payload = {
            "x402Version": 1,
            "scheme": "tab402-exact",
            "sessionId": self.session_id,
            "payer": self.address,
            "payTo": payee,
            "amount": str(price),
            "orderId": "0x" + order_id.hex(),
            "deadline": deadline,
            "memo": "0x" + memo.hex(),
            "signature": signature,
        }
        header = base64.b64encode(json.dumps(payload).encode()).decode()
        # proves this agent still holds the key, so a retry can re-download a paid body
        proof = tab402.sign_refetch(
            self.key, self.tab_address, int(self.w3.eth.chain_id), int(self.session_id), order_id
        )
        refetch = base64.b64encode(json.dumps(proof).encode()).decode()
        status, headers, body = self._http(url, payment=header, refetch=refetch)
        steps.append(Step(5, "settle", f"GET with X-PAYMENT -> HTTP {status}"))

        if status != 200:
            reason = body.get("error") or body.get("reason") or f"HTTP {status}"
            detail = body.get("detail") or ""
            if status == 0 or status >= 500 or str(body.get("error", "")).startswith("settlement pending"):
                # the charge is signed and may have been broadcast: hand back the order id so the
                # caller recovers it instead of signing a second payment
                steps.append(Step(6, "settlement unknown", f"{reason}{(' - ' + detail) if detail else ''}", ok=False))
                return BuyResult(False, status or 504, steps, reason=reason + " (recover this order before paying again)",
                                 order_id="0x" + order_id.hex())
            steps.append(Step(6, "refused", f"{reason}{(' - ' + detail) if detail else ''}", ok=False))
            return BuyResult(False, status, steps, reason=reason, order_id="0x" + order_id.hex())

        receipt_raw = headers.get("X-PAYMENT-RESPONSE") or headers.get("x-payment-response")
        payment = json.loads(base64.b64decode(receipt_raw)) if receipt_raw else None
        if payment:
            fee = int(payment.get("fee", 0))
            net = int(payment.get("merchantAmount", price - fee))
            split = f"{tab402.fmt(price)} tUSD8 settled: merchant {tab402.fmt(net)}, tab fee {tab402.fmt(fee)}"
            # a tab without a facilitator fee reports the same numbers with a zero fee
            detail = f"settled in tx {payment['txHash'][:18]}… , {split}"
        else:
            detail = "paid, no receipt header"
        steps.append(Step(6, "receipt", detail))
        return BuyResult(True, 200, steps, data=body, payment=payment, order_id="0x" + order_id.hex())


def _main() -> int:
    ap = argparse.ArgumentParser(description="Buy one Tab402 resource as an agent")
    ap.add_argument("--server", default=os.environ.get("TAB402_SERVER", "http://127.0.0.1:8402"))
    ap.add_argument("--agent", default="a", choices=["a", "b"])
    ap.add_argument("--resource", default="/api/v1/market-signal")
    ap.add_argument("--max-price", type=float, default=None,
                    help="ceiling in tUSD8 (e.g. 0.30); defaults to the session's per-charge cap")
    args = ap.parse_args()

    suffix = args.agent.upper()
    key = os.environ[f"AGENT_{suffix}_KEY"]
    session_id = int(os.environ[f"AGENT_{suffix}_SESSION"])
    agent = Agent(args.agent, key, session_id, os.environ["RPC_URL"], os.environ["TAB_ADDRESS"])
    # A hand-run agent still gets a ceiling: never sign above the session's own per-charge cap.
    # `buy()` compares in base units (6 decimals), so both paths are converted here.
    if args.max_price is not None:
        ceiling = int(round(args.max_price * 1e6))
    else:
        try:
            ceiling = int(tab402.session(agent.tab, session_id)["perChargeCap"])
        except Exception as exc:
            print(f"refusing to buy: cannot read the session's per-charge cap ({exc}); "
                  "pass --max-price to set a ceiling explicitly", file=sys.stderr)
            return 2
    result = agent.buy(args.server, args.resource, max_price=ceiling)
    print(json.dumps(result.as_dict(), indent=2, ensure_ascii=False))
    return 0 if result.ok else 1


if __name__ == "__main__":
    raise SystemExit(_main())
