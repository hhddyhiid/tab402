#!/usr/bin/env python3
"""Read-only smoke test of the public deployment — no keys, no env file, no chain key needed.

    python3 ops/smoke_public.py                     # checks https://tab402.amerb.com
    python3 ops/smoke_public.py --base http://…     # or any other deployment

It asks the live site the questions a judge asks first: is the page up, does the API see the chain,
is the on-chain menu enforced and in sync, does an unpaid call come back as a 402 whose terms name
the contract's price, does the lab show the price refusal and an accepted charge, and does the tab
inspector read the deployed contract. Exit code 0 means every check passed.

Paying a resource for real needs a funded session key, so that half lives in `ops/smoke.py --buy`
(this half deliberately cannot move money).
"""
from __future__ import annotations

import argparse
import base64
import json
import sys
import urllib.error
import urllib.request

DEFAULT = 'https://tab402.amerb.com'


def get(base: str, path: str, timeout: int = 60) -> tuple[int, str, dict]:
    req = urllib.request.Request(base + path, headers={'User-Agent': 'tab402-smoke/1.0'})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read().decode(errors='replace'), dict(resp.headers)
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode(errors='replace'), dict(exc.headers)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('--base', default=DEFAULT)
    args = ap.parse_args()
    base = args.base.rstrip('/')
    fails: list[str] = []

    def check(name: str, ok: bool, detail: str = '') -> None:
        print(('  ok   ' if ok else '  FAIL ') + name + (f'  {detail}' if detail else ''))
        if not ok:
            fails.append(name)

    print(f'smoke (read-only) against {base}')
    code, body, _ = get(base, '/healthz')
    check('healthz', code == 200, str(code))

    code, body, _ = get(base, '/')
    check('dashboard', code == 200 and 'Tab402' in body, f'{code}, {len(body)} bytes')

    code, body, _ = get(base, '/api/state')
    state = json.loads(body) if code == 200 else {}
    tab = (state.get('tab') or '').lower()
    check('state reads the chain', code == 200 and tab.startswith('0x') and len(tab) == 42,
          f"tab {state.get('tab')} balance {state.get('balance')} block {state.get('block')}")

    code, body, _ = get(base, '/api/menu')
    menu = json.loads(body) if code == 200 else {}
    check('on-chain menu', code == 200 and menu.get('enforced') is True and menu.get('inSync') is True,
          f"enforced={menu.get('enforced')} inSync={menu.get('inSync')} entries={len(menu.get('entries') or [])}")

    code, body, headers = get(base, '/api/v1/market-signal')
    terms = {}
    if code == 402:
        try:
            terms = json.loads(base64.b64decode(headers.get('X-PAYMENT-REQUIRED', '')))
        except Exception:
            terms = {}
    accept = (terms.get('accepts') or [{}])[0]
    check('402 challenge carries the chain price', code == 402 and accept.get('priceEnforcedOnChain') is True,
          f"{code}, price={accept.get('maxAmountRequired')} source={accept.get('priceSource')}")

    code, body, _ = get(base, '/api/lab?force=1')
    lab = json.loads(body) if code == 200 else {}
    scen = lab.get('scenarios') or []
    codes = {s.get('key'): (s.get('result') or {}).get('code') for s in scen}
    check('lab asks the contract', code == 200 and len(scen) >= 4, f'{len(scen)} scenarios {codes}')
    if 'price' in codes:
        check('lab shows the price refusal (14)', codes['price'] == 14, f"code {codes['price']}")
    if 'allowed' in codes:
        check('lab shows an accepted charge (0)', codes['allowed'] == 0, f"code {codes['allowed']}")

    code, body, _ = get(base, '/api/export/contract')
    check('ledger export contract', code == 200, str(code))

    if tab:
        code, body, _ = get(base, '/api/tab?address=' + tab)
        snap = json.loads(body) if code == 200 else {}
        check('tab inspector', code == 200 and snap.get('deployed') is not False,
              f"{len(snap.get('sessions') or [])} sessions")

    code, body, _ = get(base, '/shop/quote')
    check('a second merchant answers 402', code == 402, str(code))

    print(f"\n{len(fails)} failed" + (': ' + ', '.join(fails) if fails else ''))
    return 0 if not fails else 1


if __name__ == '__main__':
    sys.exit(main())
