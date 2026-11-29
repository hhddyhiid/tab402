#!/usr/bin/env python3
"""Capture the dashboard evidence images from the live deployment.

    python3 ops/capture_ui.py                       # devices the token from secrets/public-demo.json
    python3 ops/capture_ui.py --url https://tab402.amerb.com --token '…'

Writes `evidence/ui-dashboard.png` (the whole page) and `evidence/ui-payment-flow.png` (a real
agent-B purchase through the stepper). The purchase is a real on-chain settlement, so the second
image shows a live receipt rather than a mock.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
EVIDENCE = ROOT / "evidence"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="")
    ap.add_argument("--token", default="")
    ap.add_argument("--chrome", default="")
    ap.add_argument("--out-dir", default=str(EVIDENCE))
    args = ap.parse_args()

    local = json.loads((ROOT / "secrets" / "public-demo.json").read_text())
    url = args.url or local["url"]
    token = args.token or local["token"]
    target = f"{url}/?token={token}" if token else url
    out = Path(args.out_dir)
    out.mkdir(exist_ok=True)

    with sync_playwright() as p:
        browser = p.chromium.launch(
            executable_path=args.chrome if args.chrome and Path(args.chrome).exists() else None,
            args=["--no-sandbox", "--disable-dev-shm-usage"],
        )
        page = browser.new_page(viewport={"width": 1440, "height": 1000}, device_scale_factor=2)
        page.goto(target, wait_until="networkidle", timeout=60_000)
        page.wait_for_selector(".session-card", timeout=30_000)
        page.wait_for_timeout(2500)  # let the budget bars animate to their real values

        dash = out / "ui-dashboard.png"
        page.screenshot(path=str(dash), full_page=True)
        print(f"dashboard → {dash}")

        # a real purchase as agent B: the stepper fills and the receipt lands on chain.
        # The sentiment call is 0.20, inside agent B's 0.20 per-charge cap (the 0.25 one is not).
        card = page.locator(".resource-card").nth(1)
        card.locator('button[data-agent="b"]').click()
        page.wait_for_selector("#stepper-receipt:not([hidden]), #stepper-error:not([hidden])", timeout=90_000)
        # wait for the dashboard to *show* the settlement: the header counters and the budget bars
        # must agree with the receipt, or the screenshot would contradict itself
        before = page.locator("#stat-charges-count").inner_text()
        for _ in range(40):
            page.wait_for_timeout(500)
            if page.locator("#stat-charges-count").inner_text() != before:
                break
        page.wait_for_timeout(1200)
        page.locator("#stepper-heading").scroll_into_view_if_needed()
        page.wait_for_timeout(400)
        flow = out / "ui-payment-flow.png"
        page.screenshot(path=str(flow), full_page=True)
        print(f"payment flow → {flow}")
        if page.locator("#stepper-receipt").is_visible():
            print("receipt:", page.locator("#stepper-receipt").inner_text()[:240])
        else:
            print("error:", page.locator("#stepper-error").inner_text()[:240])
        browser.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
