#!/usr/bin/env python3
"""Ask a merchant for its 402 and print the terms it is charging — no key, no signature, no spend.

    python3 ops/shop_probe.py                                      # /shop/quote on the live shop
    python3 ops/shop_probe.py https://tab402.amerb.com/shop/signal

This is the first half of a paid call: the answer a buyer SDK reads *before* it decides to sign. The
amount is printed together with where it comes from, because the merchant's word is not the point —
`priceEnforcedOnChain` says the tab itself will refuse any other amount at settlement, and the memo
is the resource the signature commits to.

Read-only: nothing here signs anything or moves a token. Paying is `sdk/tab402_client.py`.
"""

from __future__ import annotations

import argparse
import base64
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from lib import tab402  # noqa: E402

DEFAULT = "https://tab402.amerb.com/shop/quote"
UA = "Tab402Client/1.0 (+https://tab402.amerb.com)"


def fetch(url: str) -> tuple[int, str, dict, dict]:
    """(status, reason, headers, json body) — an HTTPError is an answer here, not a failure."""
    req = urllib.request.Request(url, headers={"accept": "application/json", "user-agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            raw = resp.read(1 << 20).decode(errors="replace")
            return resp.status, resp.reason or "", dict(resp.headers), _json(raw)
    except urllib.error.HTTPError as exc:
        raw = exc.read(1 << 20).decode(errors="replace")
        return exc.code, exc.reason or "", dict(exc.headers), _json(raw)


def _json(raw: str) -> dict:
    try:
        return json.loads(raw) if raw.strip() else {}
    except json.JSONDecodeError:
        return {"raw": raw[:400]}


def terms_of(headers: dict, body: dict) -> dict:
    """The challenge: the `X-PAYMENT-REQUIRED` header, else the JSON body."""
    for key, value in headers.items():
        if str(key).lower() == "x-payment-required":
            try:
                return (json.loads(base64.b64decode(value)).get("accepts") or [{}])[0]
            except Exception:
                break
    return (body.get("accepts") or [{}])[0]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("url", nargs="?", default=DEFAULT)
    args = ap.parse_args()
    url = args.url

    status, reason, headers, body = fetch(url)
    if status != 402:
        print(f"GET {url}\n  HTTP {status} {reason} — no payment was asked for")
        return 1 if status == 200 else 0

    t = terms_of(headers, body)
    if not t:
        print(f"GET {url}\n  HTTP 402 without terms")
        return 1

    amount = int(t.get("maxAmountRequired") or 0)
    fee_bps = int(t.get("feeBps") or 0)
    memo = str(t.get("memo") or "")
    path = str(t.get("resource") or "")
    want = "0x" + tab402.resource_memo(path).hex() if path else ""
    same = memo.lower() == want.lower() if want else None
    merchant = t.get("merchantReceives")
    fee = None
    if merchant is not None:
        fee = amount - int(merchant)

    print(f"GET {url}")
    print(f"  HTTP {status} {reason} — the merchant asks to be paid before it answers\n")
    print(f"  scheme            {t.get('scheme', '')}   network {t.get('network', '')}")
    print(f"  tab               {t.get('tab', '')}")
    print(f"  payee             {t.get('payTo', '')}   (the merchant's own key)")
    print(f"  resource          {path}")
    print(f"  amount            {amount / 1e6:.6f} {t.get('assetSymbol', 'tUSD8')}"
          f"   ({amount} base units, 6 decimals)")
    print(f"  asset             {t.get('asset', '')}")
    price_note = "enforced on chain" if t.get("priceEnforcedOnChain") else "the merchant's word only"
    print(f"  price             {price_note} · source {t.get('priceSource', 'challenge')}")
    print(f"  memo              {memo}")
    if same is True:
        print(f'                    = keccak256("{path}") — the bytes the charge signature covers')
    elif same is False:
        print(f'                    !! does not equal keccak256("{path}") — do not sign this')
    if fee is not None:
        print(f"  split             {int(merchant) / 1e6:.6f} merchant · {fee / 1e6:.6f} facilitator"
              f" ({fee_bps} bps), one transfer")
    print(f"  settlement        {t.get('settlement', 'the merchant relays the signed charge')}")
    if t.get("expiresIn"):
        print(f"  deadline          {int(t['expiresIn'])} s from this challenge ({t.get('deadline')})")
    print("\n  nothing signed, nothing spent. Paying it is the buyer SDK: python3 sdk/tab402_client.py <url>")
    return 0 if same is not False else 1


if __name__ == "__main__":
    raise SystemExit(main())
