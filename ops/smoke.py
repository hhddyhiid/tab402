#!/usr/bin/env python3
"""Smoke-test a Tab402 deployment in one process: the real server, the real chain, no daemon.

    python3 ops/smoke.py                      # uses .env.testnet
    python3 ops/smoke.py --buy                # also pays one resource through the SDK

The server is started on an ephemeral port inside this process, so the check does not leave a
background service behind (and cannot be fooled by an old one). It answers the questions a judge
asks first: is the page up, does the API see the chain, does the menu match the server's prices,
does a 402 challenge come back with the chain's terms, and — with `--buy` — does a real SDK payment
settle.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def load_env(path: Path) -> None:
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k, v)


def get(base: str, path: str) -> tuple[int, str, dict]:
    try:
        with urllib.request.urlopen(base + path, timeout=60) as resp:
            return resp.status, resp.read().decode(errors="replace"), dict(resp.headers)
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode(errors="replace"), dict(exc.headers)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--env", default=str(ROOT / ".env.testnet"))
    ap.add_argument("--buy", action="store_true")
    args = ap.parse_args()
    load_env(Path(args.env))
    os.environ["HOST"] = "127.0.0.1"
    os.environ["DEMO_ADMIN_TOKEN"] = os.environ.get("DEMO_ADMIN_TOKEN", "smoke")

    from server import app as merchant  # noqa: E402

    merchant.CHAIN = merchant.Chain()
    merchant.QUOTES = merchant.Quotes()
    httpd = merchant.Server(("127.0.0.1", 0), merchant.Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    fails: list[str] = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        print(("  ok   " if ok else "  FAIL ") + name + (f"  {detail}" if detail else ""))
        if not ok:
            fails.append(name)

    try:
        code, body, _ = get(base, "/healthz")
        check("healthz", code == 200, str(code))
        code, body, _ = get(base, "/")
        check("dashboard", code == 200 and "Tab402" in body, str(code))
        code, body, _ = get(base, "/api/state")
        state = json.loads(body) if code == 200 else {}
        check("state", code == 200 and state.get("tab", "").lower() == merchant.TAB_ADDRESS.lower(),
              f"tab {state.get('tab')} balance {state.get('balance')}")
        menu = state.get("menu") or {}
        check("state carries the menu", bool(menu.get("entries")), f"{len(menu.get('entries') or [])} entries")
        code, body, _ = get(base, "/api/menu")
        m = json.loads(body) if code == 200 else {}
        check("menu endpoint", code == 200 and m.get("enforced") is True and m.get("inSync") is True,
              f"enforced={m.get('enforced')} inSync={m.get('inSync')}")
        code, body, headers = get(base, "/api/v1/market-signal")
        terms = {}
        if code == 402:
            import base64
            try:
                terms = json.loads(base64.b64decode(headers.get("X-PAYMENT-REQUIRED", "")))
            except Exception:
                terms = {}
        accept = (terms.get("accepts") or [{}])[0]
        check("402 challenge", code == 402 and accept.get("priceEnforcedOnChain") is True,
              f"{code} price={accept.get('maxAmountRequired')} source={accept.get('priceSource')}")
        code, body, _ = get(base, f"/api/lab?force=1")
        lab = json.loads(body) if code == 200 else {}
        scen = lab.get("scenarios") or []
        keys = {s.get("key"): (s.get("result") or {}).get("code") for s in scen}
        check("lab", code == 200 and len(scen) >= 4, f"{len(scen)} scenarios {keys}")
        if "price" in keys:
            check("lab shows the price refusal", keys["price"] == 14, f"code {keys['price']}")
        if "allowed" in keys:
            check("lab shows an accepted, priced charge", keys["allowed"] == 0, f"code {keys['allowed']}")
        code, body, _ = get(base, "/api/export/contract")
        check("export contract", code == 200, str(code))
        code, body, _ = get(base, "/api/tab?address=" + merchant.TAB_ADDRESS)
        snap = json.loads(body) if code == 200 else {}
        check("tab inspector", code == 200 and snap.get("deployed") is not False,
              f"sessions {len(snap.get('sessions') or [])}")

        if args.buy:
            from sdk.tab402_client import Tab402Client

            client = Tab402Client(os.environ["AGENT_A_KEY"], merchant.TAB_ADDRESS,
                                  session_id=int(os.environ["AGENT_A_SESSION"]),
                                  network=base, chain_id=merchant.CHAIN.w3.eth.chain_id)
            payment = client.pay(base + "/api/v1/sentiment")
            tx = payment.receipt.tx_hash if payment.receipt else ""
            check("sdk payment settled", bool(tx), f"tx {tx} order {payment.receipt.order_id if payment.receipt else ''}")
            print("    steps: " + " | ".join(payment.steps))
    finally:
        httpd.shutdown()
        httpd.server_close()
    print(f"\n{len(fails)} failed" + (": " + ", ".join(fails) if fails else ""))
    return 0 if not fails else 1


if __name__ == "__main__":
    raise SystemExit(main())
