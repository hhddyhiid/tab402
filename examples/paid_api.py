#!/usr/bin/env python3
"""A complete paid API in one file — the shortest real Tab402 integration.

    TAB=0x64b6549d64De6B51CC75948932135f9C4203E4AD \
    MERCHANT_KEY=0x… RPC_URL=https://rpc-test.qday.info \
    python3 examples/paid_api.py            # http://127.0.0.1:8403/quote costs 0.001 tUSD8

Then pay it with the buyer SDK:

    python3 sdk/tab402_cli.py pay --key $SESSION_KEY --tab $TAB --session 15 \
        --resource http://127.0.0.1:8403/quote

Nothing here knows about sessions, signatures or chains: the middleware does all of it, and the
handler is the three lines that produce the data you are selling.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sdk.tab402_merchant import Tab402Merchant, serve  # noqa: E402

PRICE = "0.001"


def quote(environ: dict, start_response) -> list[bytes]:
    """The resource itself. Anything you can answer, you can sell."""
    path = environ.get("PATH_INFO") or "/"
    body = json.dumps({
        "pair": "TUSD8/USDT",
        "price": "1.0000",
        "resource": path,
        "as_of": int(time.time()),
        "source": "example merchant — replace this with your own data",
    }).encode()
    start_response("200 OK", [("content-type", "application/json; charset=utf-8"),
                              ("content-length", str(len(body)))])
    return [body]


def main() -> int:
    tab = Tab402Merchant(
        tab=os.environ["TAB"],
        payee_key=os.environ["MERCHANT_KEY"],
        rpc_url=os.environ.get("RPC_URL"),
    )
    # behind a reverse proxy the path the client signs is the *public* one (/shop/...), so the
    # proxy must forward the URI unchanged and the price is set on the full path
    base = os.environ.get("BASE_PATH", "").rstrip("/")
    tab.price(f"{base}/quote", PRICE)
    # A second route at *exactly* the same price, on purpose: it is the case where matching a
    # payment by amount cannot tell the two apart, and only the signed memo can. Pay `/quote`, then
    # ask for `/signal` with the same order id — 403.
    tab.price(f"{base}/signal", PRICE)
    tab.price(f"{base}/health", "0.0001")  # a third route, priced differently
    serve(quote, tab, host=os.environ.get("HOST", "127.0.0.1"),
          port=int(os.environ.get("PORT", "8403")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
