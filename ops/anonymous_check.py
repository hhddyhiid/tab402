#!/usr/bin/env python3
"""Prove the public demo works for a stranger: no token, one purchase, one refusal.

    python3 ops/anonymous_check.py --url https://tab402.amerb.com

Runs in a fresh browser context with no demo token and writes `evidence/anonymous-run.json`
(a purchase that settled, a purchase refused by the per-charge cap, and what the owner controls look
like to a visitor).
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="https://tab402.amerb.com")
    ap.add_argument("--chrome", default="")
    ap.add_argument("--out", default=str(ROOT / "evidence" / "anonymous-run.json"))
    args = ap.parse_args()

    result: dict = {"url": args.url, "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    with sync_playwright() as p:
        browser = p.chromium.launch(
            executable_path=args.chrome if args.chrome and Path(args.chrome).exists() else None,
            args=["--no-sandbox", "--disable-dev-shm-usage"],
        )
        ctx = browser.new_context(viewport={"width": 1440, "height": 1000})
        page = ctx.new_page()
        page.set_default_timeout(120_000)
        page.goto(args.url, wait_until="networkidle")
        page.wait_for_selector(".session-card")

        result["ownerNote"] = page.locator("#owner-note").inner_text()
        result["ownerButtonsDisabled"] = {
            "revoke": page.locator("#btn-revoke").is_disabled(),
            "withdraw": page.locator("#btn-withdraw").is_disabled(),
        }
        result["buyButtonsEnabled"] = not page.locator(".resource-card").nth(1).locator('button[data-agent="b"]').is_disabled()

        # 1) a real purchase as a stranger
        page.locator(".resource-card").nth(1).locator('button[data-agent="b"]').click()
        page.wait_for_selector("#stepper-receipt:not([hidden]), #stepper-error:not([hidden])")
        paid = page.locator("#stepper-receipt").is_visible()
        import re as _re
        receipt_text = page.locator("#stepper-receipt").inner_text() if paid else ""
        tx = _re.search(r"(0x[0-9a-fA-F]{8})…([0-9a-fA-F]{4})", receipt_text)
        result["purchase"] = {
            "ok": paid,
            "resource": "/api/v1/sentiment",
            "txShort": (tx.group(0) if tx else ""),
            "receipt": receipt_text[:400],
            "error": "" if paid else page.locator("#stepper-error").inner_text()[:400],
        }

        # 2) a stranger tries the call above the delegated cap: the tab must refuse
        page.locator(".resource-card").nth(2).locator('button[data-agent="b"]').click()
        page.wait_for_selector("#stepper-error:not([hidden]), #stepper-receipt:not([hidden])")
        page.wait_for_timeout(1500)
        refused = page.locator("#stepper-error").is_visible()
        result["overCapAttempt"] = {
            "refused": refused,
            "resource": "/api/v1/forecast",
            "reason": page.locator("#stepper-error").inner_text()[:400] if refused else "",
        }

        page.wait_for_timeout(2500)
        result["dashboard"] = {
            "tabBalance": page.locator("#stat-tab-balance").inner_text(),
            "paidByTab": page.locator("#stat-merchant-balance").inner_text(),
            "charges": page.locator("#stat-charges-count").inner_text(),
        }
        ctx.close()
        browser.close()

    out = Path(args.out)
    out.write_text(json.dumps(result, indent=2, ensure_ascii=False))
    print(json.dumps(result, indent=2, ensure_ascii=False)[:1200])
    ok = result["purchase"]["ok"] and result["overCapAttempt"]["refused"] and all(result["ownerButtonsDisabled"].values())
    print(f"\nwrote {out} · anonymous flow ok: {ok}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
