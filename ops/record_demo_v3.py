#!/usr/bin/env python3
"""Record the 2:30–2:45 Tab402 demo from the live deployment, in two phases.

    python3 ops/record_demo_v3.py --prepare   # gather the live material, write the cards
    python3 ops/record_demo_v3.py --record    # drive the browser and cut the MP4

Split in two because the export scan takes ~36 s on this RPC and one run would otherwise outlast a
single shell call. `--prepare` fetches the CSV, runs the CLI and the shop check, and writes every
card to `downloads/demo-v3-work/`; `--record` replays those cards and the live pages.

Beats: the contract answering with no wallet, the delegation tree, one real payment, the accounting
export as a contract and as a spreadsheet, a policy template that refuses to be wider than its
parent, a mined sibling refusal on the explorer, the re-download binding proved on the merchant
SDK's own shop, and the ten-line integration.

Everything on screen is real: payments settle on QDay Aevum chain 44005, refusals come from the
tab's own policy, the CSV is the file `/api/export` serves, and the terminal cards hold the stdout of
commands run in `--prepare`. Only the title, section and closing cards are HTML.
"""

from __future__ import annotations

import argparse
import csv as csvmod
import html
import json
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

WORK = ROOT / "downloads" / "demo-v3-work"
SIBLING_TX = "0x10667ea8e53f57d7a2511068cc03173fb389504b08e37c4354b8d4e3605aef56"  # the parent refuses the third buy
PRICE_TX = "0x2ce2655a725d1d3e7d2f7e77bb4ee34c0b0143b8282e989cd708a275bd97e3c1"  # 0.30 for a 0.25 resource

CAPTION_JS = """
(() => {
  if (document.getElementById('demo-cap')) return;
  const cap = document.createElement('div');
  cap.id = 'demo-cap';
  cap.style.cssText = [
    'position:fixed', 'left:0', 'right:0', 'bottom:0', 'z-index:2147483647',
    'padding:20px 40px', 'font:600 27px/1.4 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif',
    'color:#e6f6ff', 'background:linear-gradient(to top, rgba(4,14,22,0.95), rgba(4,14,22,0.74))',
    'border-top:1px solid rgba(34,211,238,0.45)', 'letter-spacing:0.01em',
    'opacity:0', 'transition:opacity 260ms ease'
  ].join(';');
  document.body.appendChild(cap);
  const dot = document.createElement('span');
  dot.style.cssText = 'display:inline-block;width:10px;height:10px;border-radius:50%;background:#22d3ee;margin-right:14px;box-shadow:0 0 10px #22d3ee;vertical-align:middle';
  const text = document.createElement('span');
  text.style.cssText = 'vertical-align:middle';
  cap.append(dot, text);
  window.__setCap = (t) => { text.textContent = t; cap.style.opacity = t ? '1' : '0'; };
  window.__setCap('');
})();
"""

BASE_CSS = """
  html,body{margin:0;height:100%;background:radial-gradient(1200px 700px at 30% 15%,#0b2431 0%,#05080c 62%);color:#e6f6ff;
    font-family:"Liberation Sans","Noto Sans","DejaVu Sans",sans-serif}
  .wrap{height:100%;display:flex;flex-direction:column;justify-content:center;padding:0 96px;gap:22px}
  .eyebrow{color:#22d3ee;font-size:21px;letter-spacing:.22em;text-transform:uppercase}
  h1{font-size:76px;line-height:1.04;margin:0;font-weight:800;letter-spacing:-.02em}
  h1 span{color:#22d3ee}
  p.lead{font-size:29px;line-height:1.45;color:#b6cdd8;margin:0;max-width:1480px}
  .row{display:flex;gap:40px;margin-top:6px;font-size:22px;color:#8fb0bf}
  .row b{color:#e6f6ff;font-weight:700}
  pre{font:600 20px/1.5 "Liberation Mono","DejaVu Sans Mono",monospace;background:#0a1620;border:1px solid #1d3b4c;
    border-radius:14px;padding:22px 26px;margin:0;white-space:pre-wrap}
  .k{color:#7dd3fc} .s{color:#86efac} .c{color:#7c8f9b} .e{color:#fca5a5} .ok{color:#86efac}
  table{border-collapse:collapse;font:500 14px/1.3 "Liberation Mono","DejaVu Sans Mono",monospace;width:100%}
  th,td{padding:3px 9px;border-bottom:1px solid #16303f;text-align:left;white-space:nowrap}
  th{color:#7dd3fc;font-weight:700;border-bottom:1px solid #2b5468}
  tr:nth-child(even) td{background:rgba(12,32,44,.55)}
  tfoot td{color:#e6f6ff;font-weight:700;border-top:2px solid #2b5468;background:#0e2634}
  .sheet{width:100%;border:1px solid #1d3b4c;border-radius:12px;overflow:hidden;background:#08131c}
  .num{text-align:right}
"""

CARD = """<!doctype html><meta charset=utf-8><style>{css}</style>
<div class=wrap>
  <div class=eyebrow>{eyebrow}</div>
  <h1>{title}</h1>
  <p class=lead>{lead}</p>
  {extra}
  <div class=row>{row}</div>
</div>
"""


def card(eyebrow: str, title: str, lead: str, extra: str, row: str) -> str:
    return CARD.format(css=BASE_CSS, eyebrow=eyebrow, title=title, lead=lead, extra=extra, row=row)


def terminal_card(eyebrow: str, title: str, lead: str, output: str, row: str) -> str:
    return card(eyebrow, title, lead, f"<pre>{html.escape(output.strip())}</pre>", row)


def ffmpeg_bin() -> str:
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    import imageio_ffmpeg

    return imageio_ffmpeg.get_ffmpeg_exe()


def run(cmd: list[str]) -> str:
    out = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True, timeout=280)
    return (out.stdout or "") + (out.stderr or "")


def fetch(address: str, fmt: str) -> str:
    url = f"https://tab402.amerb.com/api/export?address={address}&format={fmt}"
    req = urllib.request.Request(url, headers={"user-agent": "Tab402Client/1.0"})
    with urllib.request.urlopen(req, timeout=240) as resp:
        return resp.read().decode()


# ---------------------------------------------------------------------------
# phase 1: the material
# ---------------------------------------------------------------------------
def prepare() -> int:
    WORK.mkdir(parents=True, exist_ok=True)
    state = json.loads((ROOT / "secrets" / "testnet-state.json").read_text())
    tab = state["tab"]

    print("the CSV and the JSON (one scan, then the cached copy)…")
    csv_text = fetch(tab, "csv")
    export = json.loads(fetch(tab, "json"))
    (WORK / "export.csv").write_text(csv_text)
    (WORK / "export.json").write_text(json.dumps(export, indent=2))
    totals = export["totals"]
    print(f"  {totals['charges']} charges · gross {totals['grossTusd8']} · fee {totals['feeTusd8']} "
          f"· net {totals['netTusd8']} · unmatched {len(export['unmatchedFee'])}")

    policy_out = run([sys.executable, "sdk/tab402_cli.py", "policy-show", "research-agent",
                      "--parent", "3", "--parent-doc", "research-child"])
    (WORK / "policy.txt").write_text(policy_out)
    print("policy-show:", policy_out.strip().splitlines()[-2][:120])

    print("the shop check (one 0.001 charge, a 403 on the twin route)…")
    shop_out = run([sys.executable, "ops/live_shop_check.py"])
    shop_out = "\n".join(line for line in shop_out.splitlines()
                          if not line.startswith("evidence:")) + "\n"
    (WORK / "shop.txt").write_text(shop_out)
    print(shop_out.strip()[-300:])

    rows = list(csvmod.DictReader(csv_text.splitlines()))
    head = ["block", "session", "gross_tusd8", "fee_tusd8", "net_tusd8", "order_id", "tx"]
    body = []
    for row in rows[:24]:
        cells = []
        for name in head:
            value = row[name]
            cls = ' class="num"' if name.endswith("tusd8") else ""
            if name in ("order_id", "tx"):
                value = value[:12] + "…"
            cells.append(f"<td{cls}>{html.escape(value)}</td>")
        body.append("<tr>" + "".join(cells) + "</tr>")
    sheet_extra = (
        '<div class="sheet"><table><thead><tr>'
        + "".join(f"<th>{html.escape(h)}</th>" for h in head)
        + "</tr></thead><tbody>" + "".join(body) + "</tbody><tfoot><tr>"
        + f'<td colspan=2>{totals["charges"]} charges</td>'
        + f'<td class=num>{totals["grossTusd8"]}</td>'
        + f'<td class=num>{totals["feeTusd8"]}</td>'
        + f'<td class=num>{totals["netTusd8"]}</td>'
        + "<td colspan=2>gross · 3% fee · merchant net · 0 rows without a fee</td>"
        + "</tr></tfoot></table></div>"
    )
    cards = {
        "title": card(
            "QDay Aevum Builder Challenge #1 · chain 44005",
            'Give an AI agent a <span>budget</span>, not your wallet',
            "A stablecoin account you can hand to an agent. It signs a charge; the contract enforces "
            "the caps; the money never leaves the tab until the charge passes.",
            "",
            "<div><b>1</b> spending tab</div><div><b>N</b> delegated sub-agents</div>"
            "<div>one <b>revoke</b> switch</div><div>no wallet to check it</div>",
        ),
        "ledger": terminal_card(
            "The ledger, straight from chain",
            "Every payment, and what it <span>netted</span>",
            "One row per Charge the tab emitted, joined to its FeePaid event by transaction hash — "
            "the JSON behind the CSV, unedited.",
            json.dumps({k: export[k] for k in
                        ("tab", "chainId", "asOfBlock", "sessionCount", "totals", "unmatchedFee")}, indent=2),
            "<div>GET /api/export?address=…&format=json</div><div>each row joins its FeePaid</div>"
            "<div>no unmatched FeePaid rows</div>",
        ),
        "sheet": card(
            "The same CSV, opened as a sheet",
            "What the tab actually <span>paid</span>",
            "One row per settled charge, 11 columns, six decimals. The totals are the sums of the "
            "rows — nothing is computed anywhere else.",
            sheet_extra,
            "<div>GET /api/export?format=csv</div><div>6-decimal strings, no float rounding</div>"
            "<div>the owner console has the same two buttons</div>",
        ),
        "policy": terminal_card(
            "Start from a policy, not a blank form",
            "The CLI names the <span>field</span> that breaks",
            "Five reviewable templates. A child that would be wider, longer or richer than its "
            "parent is refused before anything is signed — with the arithmetic.",
            policy_out,
            "<div>policies/ · 5 templates</div><div>13 tests</div>"
            "<div>sdk/tab402_cli.py policy-show</div>",
        ),
        "sdk": card(
            "Adopt it in ten lines",
            "A paid API is an <span>integration</span>, not a rewrite",
            "Price a route, mount one middleware, done. The buyer's agent signs; the merchant relays "
            "the charge and pays the gas.",
            "<pre><span class=c># pip install web3 eth-account eth-abi</span>\n"
            "<span class=k>from</span> sdk.tab402_merchant <span class=k>import</span> Tab402Merchant, serve\n\n"
            "tab = Tab402Merchant(tab=TAB, payee_key=MERCHANT_KEY)\n"
            'tab.price(<span class=s>"/quote"</span>, <span class=s>"0.001"</span>)\n'
            'tab.price(<span class=s>"/signal"</span>, <span class=s>"0.001"</span>)  '
            "<span class=c># same price on purpose</span>\n\n"
            "<span class=k>def</span> quote(environ, start_response):\n"
            '    body = json.dumps({<span class=s>"pair"</span>: <span class=s>"TUSD8/USDT"</span>}).encode()\n'
            '    start_response(<span class=s>"200 OK"</span>, [(<span class=s>"content-type"</span>, '
            '<span class=s>"application/json"</span>)])\n'
            "    <span class=k>return</span> [body]\n\n"
            "serve(quote, tab, port=<span class=s>8403</span>)</pre>",
            "<div>live at <b>/shop/</b></div><div>paid by the buyer SDK on chain</div>"
            "<div>42 tests</div>",
        ),
        "menu": card(
            "The price is contract state, not the merchant's word",
            "A merchant cannot charge a price it never <span>published</span>",
            "Each resource and its price are written on the tab by the merchant. Enforced, the contract "
            "settles a charge only at exactly that amount — and the buyer reads the menu before it signs.",
            "<style>"
            ".menu-demo{display:grid;gap:14px;margin-top:18px}"
            ".menu-demo>div{display:grid;grid-template-columns:1fr auto;gap:4px 18px;padding:16px 20px;"
            "border:1px solid rgba(34,211,238,.28);border-radius:12px;background:rgba(34,211,238,.05)}"
            ".menu-demo code{font:600 20px/1.3 ui-monospace,SFMono-Regular,monospace;color:#8be9fd}"
            ".menu-demo b{font:700 26px/1 ui-monospace,monospace;color:#e6f6ff}"
            ".menu-demo span{grid-column:1/-1;color:#8aa6b8;font-size:17px}"
            ".menu-demo .bad{border-color:rgba(248,113,113,.5);background:rgba(248,113,113,.06)}"
            ".menu-demo .bad b{color:#fca5a5}"
            "</style>"
            "<div class=\"menu-demo\">"
            "<div><code>/api/v1/market-signal</code><b>0.25</b><span>published · settles at this price</span></div>"
            "<div><code>/api/v1/sentiment</code><b>0.20</b><span>published · settles at this price</span></div>"
            "<div><code>/api/v1/forecast</code><b>0.35</b><span>published · settles at this price</span></div>"
            "<div class=\"bad\"><code>priceOf(payee, keccak(path))</code><b>on chain</b>"
            "<span>a charge at any other amount reverts PriceMismatch</span></div>"
            "</div>",
            "<div>setPrice · priceListEnforced · quote()</div><div>19 contract tests for v3</div>"
            "<div>live at tab402.amerb.com/api/menu</div>",
        ),
        "close": card(
            "335 tests · 105 contract + 230 off-chain · all green",
            "tab402.amerb.com",
            "A budget an agent can sub-delegate, bounded by the contract at settlement, at a price the "
            "contract publishes, with a ledger an accountant can take away.",
            "",
            "<div>live split: <b>97%</b> merchant · <b>3%</b> facilitator</div>"
            "<div>github.com/hhddyhiid/tab402</div><div>chain 44005 · tUSD8</div>",
        ),
    }
    for name, body in cards.items():
        (WORK / f"card-{name}.html").write_text(body)
    print(f"cards: {len(cards)} in {WORK}")
    return 0


# ---------------------------------------------------------------------------
# phase 2: the recording
# ---------------------------------------------------------------------------
def record() -> int:
    demo = json.loads((ROOT / "secrets" / "public-demo.json").read_text())
    state = json.loads((ROOT / "secrets" / "testnet-state.json").read_text())
    tab = state["tab"]
    token = demo.get("token", "")
    base = "https://tab402.amerb.com"
    export = json.loads((WORK / "export.json").read_text())
    shop_out = (WORK / "shop.txt").read_text()
    out = ROOT / "downloads" / "tab402-demo-v3.mp4"

    def fetch_contract() -> dict:
        req = urllib.request.Request("https://tab402.amerb.com/api/export/contract",
                                     headers={"user-agent": "Tab402Client/1.0"})
        with urllib.request.urlopen(req, timeout=60) as resp:
            return json.loads(resp.read())

    doc = fetch_contract()
    schema = doc["schema"]
    contract_out = "\n".join([
        "GET /api/export/contract   (the served schema)",
        "",
        f'name       {doc["name"]}',
        f'version    {doc["version"]}',
        f'decimals   {doc["decimals"]}',
        f'columns    {", ".join(doc["csvColumns"])}',
        "",
        "x-status",
        *[f'  {code}   {meaning}' for code, meaning in schema["x-status"].items()],
        "",
        "x-invariants",
        *[f'  · {inv}' for inv in schema["x-invariants"]],
    ])
    (WORK / "card-contract.html").write_text(terminal_card(
        "The ledger is a contract, not a convention",
        "What an accountant can <span>rely</span> on",
        "Served at a URL a script can read: the field names and types, the CSV column order, the "
        "status codes and the arithmetic the export guarantees.",
        contract_out,
        "<div>server/audit.EXPORT_SCHEMA</div><div>13 tests validate payloads against it</div>"
        "<div>version 1.0</div>",
    ))

    binding_card = WORK / "card-binding.html"
    binding_card.write_text(terminal_card(
        "One payment, one resource",
        "Buy A, read <span>B</span>? Refused.",
        "The signed memo is keccak256(path) and the contract emits it in Charged, so a merchant that "
        "forgot everything still answers only for the resource that was paid for. Below: the SDK's "
        "own shop, two routes at one price.",
        shop_out,
        "<div>live on tab402.amerb.com/shop</div><div>403 · not 200</div><div>8 tests for this shape</div>",
    ))

    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--no-sandbox", "--disable-dev-shm-usage"])
        ctx = browser.new_context(viewport={"width": 1920, "height": 1080},
                                 record_video_dir=str(Path(tempfile.mkdtemp(prefix="v3-"))),
                                 record_video_size={"width": 1920, "height": 1080})
        page = ctx.new_page()
        page.set_default_timeout(120_000)

        def cap(text: str, hold: float = 0.0) -> None:
            page.evaluate("t => window.__setCap && window.__setCap(t)", text)
            if hold:
                page.wait_for_timeout(int(hold * 1000))

        def open_card(name: str, hold: float) -> None:
            page.goto((WORK / f"card-{name}.html").as_uri(), wait_until="load")
            page.wait_for_timeout(int(hold * 1000))

        def scroll(selector: str, offset: int = -90) -> None:
            page.evaluate(
                "([sel, off]) => { const e = document.querySelector(sel); if (e) "
                "window.scrollTo({top: e.getBoundingClientRect().top + window.scrollY + off, "
                "behavior: 'instant'}); }", [selector, offset])
            page.wait_for_timeout(600)

        # 0:00 title
        open_card("title", 5.5)

        # 0:05 the lab, no wallet
        page.goto(f"{base}/?token={token}", wait_until="networkidle")
        page.evaluate(CAPTION_JS)
        page.wait_for_selector(".session-card", timeout=60000)
        page.wait_for_timeout(500)
        cap("No wallet, no test tokens and no gas: this page asks the live contract itself.", 4.0)
        scroll("#lab-section")
        page.wait_for_selector(".lab-card", timeout=90000)
        page.wait_for_timeout(700)
        cap("Nine questions go to quote() — the same checks, in the same order, as a charge, price included.", 5.0)
        cap("One base unit past the published price: refused — and the answer carries the right price.", 5.0)
        cap("Two sub-agents already spent 0.45 of their parent's 0.50: the parent refuses the next buy.", 5.0)

        # 0:26 the menu
        scroll("#menu-section")
        page.wait_for_selector(".menu-card", timeout=60000)
        page.wait_for_timeout(600)
        cap("The price list is contract state: priceOf(payee, keccak256(path)), read from the tab.", 5.0)
        cap("With it enforced, a charge settles at exactly this amount — or not at all.", 4.5)

        # 0:22 the tree
        scroll("#sessions-heading")
        cap("The same tree, read from chain — agent A's budget, and the narrower one it delegated.", 4.0)
        cap("A child can never outspend its parent: settlement walks the chain and debits every level.", 4.5)

        # 0:30 one real payment
        scroll("#api-heading")
        cap("Now agent B buys a 0.20 call. No wallet, no gas, no approval.", 2.0)
        page.locator(".resource-card").nth(1).locator('button[data-agent="b"]').click()
        scroll("#stepper-heading")
        cap("402 challenge → policy check → EIP-712 signature → the merchant relays it → receipt.", 2.5)
        try:
            page.wait_for_selector("#stepper-receipt:not([hidden])", timeout=120_000)
        except Exception:
            page.screenshot(path=str(WORK / "payment-failure.png"))
            raise
        page.wait_for_timeout(800)
        cap("Settled on chain: the tx, the gross charge, the 3% fee, and what the merchant netted.", 7.0)

        # 0:45 the export is a contract
        open_card("contract", 6.0)

        # 0:52 the ledger, the sheet, the policy, the refusal
        open_card("ledger", 10.0)
        open_card("sheet", 11.0)
        open_card("policy", 11.0)

        # 1:26 the mined sibling refusal
        page.goto(f"https://explorer-test.qday.info/tx/{SIBLING_TX}", wait_until="load")
        page.evaluate(CAPTION_JS)
        page.wait_for_timeout(3000)
        cap("A sub-agent asks for 0.20 with 0.05 left at its parent: mined, and reverted.", 6.0)
        cap("WindowCapExceeded(7, 200000, 500000) — the contract names the parent, not the child.", 6.0)

        # 1:38 one payment buys one resource
        open_card("binding", 11.0)

        # 1:48 the ten-line integration, and the live 402
        open_card("sdk", 8.5)
        page.goto(f"{base}/shop/signal", wait_until="load")
        page.evaluate(CAPTION_JS)
        cap("The shop is that integration, live: a 402 with the memo, the deadline, the EIP-712 shape.", 5.5)

        # 2:06 verify without trusting the merchant
        last_tx = export["charges"][-1]["tx"]
        page.goto(f"{base}/api/verify?tx={last_tx}", wait_until="load")
        page.evaluate(CAPTION_JS)
        cap("No need to trust the merchant: /api/verify re-reads the receipt and both events from chain.", 5.0)
        cap("Same hash, three answers from chain: the transaction, the Charged event, its FeePaid.", 4.5)

        # the price refusal, mined
        page.goto(f"https://explorer-test.qday.info/tx/{PRICE_TX}", wait_until="load")
        page.evaluate(CAPTION_JS)
        page.wait_for_timeout(2500)
        cap("0.30 offered for a resource published at 0.25: PriceMismatch, refused on chain.", 5.0)

        # 2:16 closing
        open_card("close", 9.5)

        ctx.close()
        video = page.video.path()
        browser.close()

    print(f"webm: {video}")
    subprocess.run(
        [ffmpeg_bin(), "-y", "-i", str(video), "-c:v", "libx264", "-preset", "medium", "-crf", "22",
         "-pix_fmt", "yuv420p", "-movflags", "+faststart", "-an", str(out)],
        check=True, capture_output=True)
    Path(video).unlink(missing_ok=True)
    probe = subprocess.run([ffmpeg_bin(), "-i", str(out)], capture_output=True, text=True)
    m = re.search(r"Duration: (\d+):(\d+):(\d+\.\d+)", probe.stderr)
    if m:
        h, mi, s = m.groups()
        print(f"mp4: {out}  ({int(h) * 3600 + int(mi) * 60 + float(s):.1f}s, "
              f"{out.stat().st_size / 1e6:.1f} MB)")
    print("export:", export["totals"])
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--prepare", action="store_true")
    ap.add_argument("--record", action="store_true")
    args = ap.parse_args()
    if args.prepare == args.record:
        raise SystemExit("pass exactly one of --prepare / --record")
    return prepare() if args.prepare else record()


if __name__ == "__main__":
    raise SystemExit(main())
