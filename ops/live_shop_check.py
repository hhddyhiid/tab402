#!/usr/bin/env python3
"""The same binding, proved on the *other* process: the merchant SDK's shop, two routes at one price.

`/shop/signal` and `/shop/quote` both cost 0.001 tUSD8 — deliberately, because that is the case the
third review round broke: a re-download matched the chain receipt by amount, so a payment for one
route unlocked the other. This script pays `/shop/signal`, re-reads it (fine), then asks for
`/shop/quote` with the same order id: 403, from the `Charged` memo, on a merchant that is a
ten-line integration rather than the main server.

    python3 ops/live_shop_check.py          # one 0.001 charge, evidence in evidence/live-shop-run.json
"""

from __future__ import annotations

import base64
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from lib import tab402  # noqa: E402
from sdk.tab402_client import Tab402Client  # noqa: E402

BASE = "https://tab402.amerb.com"
PAID = "/shop/signal"          # 0.001
TWIN = "/shop/quote"           # 0.001 — the same price, a different resource
UA = "Tab402Client/1.0 (+https://tab402.amerb.com)"


def refetch(resource: str, key: str, tab: str, chain_id: int, session_id: int,
            order_id: str) -> tuple[int, dict]:
    proof = tab402.sign_refetch(key, tab, chain_id, session_id,
                                bytes.fromhex(order_id.removeprefix("0x")))
    req = urllib.request.Request(BASE + resource, headers={
        "X-PAYMENT-REFETCH": base64.b64encode(json.dumps(proof).encode()).decode(),
        "user-agent": UA,
    })
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            return resp.status, json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read() or b"{}")


def main() -> int:
    state = json.loads((ROOT / "secrets/testnet-state.json").read_text())
    keys = json.loads((ROOT / "secrets/testnet-keys.json").read_text())
    tab, chain_id = state["tab"], int(state["chainId"])
    session_id = int(state["agentA"]["sessionId"])
    key = keys["agentA"]

    client = Tab402Client(key, tab, session_id=session_id, network=BASE,
                          max_price=1_000, chain_id=chain_id)
    paid = client.pay(PAID)
    order = client.last_order_id
    out = {"resource": PAID, "orderId": order, "tx": paid.receipt.tx_hash,
           "amount": paid.receipt.amount, "sessionId": session_id,
           "body": paid.body.get("data")}
    print(f"1) paid {PAID}  tx={paid.receipt.tx_hash}  amount={paid.receipt.amount}  order={order}")

    code, body = refetch(PAID, key, tab, chain_id, session_id, order)
    out["sameResource"] = {"status": code, "same": body.get("data") == paid.body.get("data")}
    print(f"2) re-download {PAID}: {code}  same data={out['sameResource']['same']}")

    code, body = refetch(TWIN, key, tab, chain_id, session_id, order)
    out["twinResource"] = {"resource": TWIN, "status": code, "error": body.get("error", ""),
                           "detail": body.get("detail", "")}
    print(f"3) re-download {TWIN} (same price, same order): {code}  {body.get('error', '')}")

    path = ROOT / "evidence" / "live-shop-run.json"
    path.write_text(json.dumps(out, indent=2) + "\n")
    print(f"evidence: {path}")
    return 0 if (out["sameResource"]["status"] == 200 and out["twinResource"]["status"] == 403) else 1


if __name__ == "__main__":
    raise SystemExit(main())
