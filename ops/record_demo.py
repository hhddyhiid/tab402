#!/usr/bin/env python3
"""Record the ~3 minute Tab402 demo video from the live dashboard.

Runs on the host that serves the merchant API (it drives Chromium against 127.0.0.1), and writes a
WebM through Playwright's recorder; `--ffmpeg` then turns it into the MP4 that is submitted.

    python3 ops/record_demo.py --out downloads/tab402-demo.mp4

Every interaction in the video is real: the payments settle on QDay Aevum chain 44005 and the
refusals come from the tab's own policy. Title and closing cards are plain HTML written next to the
recording, so the video needs no editor.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent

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

CARD = """<!doctype html><meta charset=utf-8>
<style>
  html,body{{margin:0;height:100%;background:radial-gradient(1200px 700px at 30% 20%,#0b2431 0%,#05080c 60%);color:#e6f6ff;
    font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif}}
  .wrap{{height:100%;display:flex;flex-direction:column;justify-content:center;padding:0 110px;gap:26px}}
  .eyebrow{{color:#22d3ee;font-size:22px;letter-spacing:.22em;text-transform:uppercase}}
  h1{{font-size:96px;line-height:1.02;margin:0;font-weight:800;letter-spacing:-.02em}}
  h1 span{{color:#22d3ee}}
  p.lead{{font-size:34px;line-height:1.4;color:#b6cdd8;margin:0;max-width:1300px}}
  .row{{display:flex;gap:44px;margin-top:14px;font-size:24px;color:#8fb0bf}}
  .row b{{color:#e6f6ff;font-weight:700}}
  pre{{font:600 25px/1.5 ui-monospace,SFMono-Regular,Menlo,monospace;background:#0a1620;border:1px solid #1d3b4c;
    border-radius:14px;padding:26px 30px;margin:0;max-width:1450px}}
  .k{{color:#7dd3fc}} .s{{color:#86efac}} .c{{color:#7c8f9b}}
</style>
<div class=wrap>
  <div class=eyebrow>{eyebrow}</div>
  <h1>{title}</h1>
  <p class=lead>{lead}</p>
  {extra}
  <div class=row>{row}</div>
</div>
"""


def env_token(path: Path) -> str:
    if not path.exists():
        return ""
    for line in path.read_text().splitlines():
        if line.startswith("DEMO_ADMIN_TOKEN="):
            return line.split("=", 1)[1].strip()
    return ""


def env_value(path: Path, key: str, default: str = "") -> str:
    if not path.exists():
        return default
    for line in path.read_text().splitlines():
        if line.startswith(f"{key}="):
            return line.split("=", 1)[1].strip()
    return default


def ffmpeg_bin() -> str:
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        raise SystemExit("ffmpeg not found")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8402")
    ap.add_argument("--token", default="")
    ap.add_argument("--chrome", default="/usr/bin/chromium")
    ap.add_argument("--out", default=str(ROOT / "downloads" / "tab402-demo.mp4"))
    ap.add_argument("--work", default="")
    ap.add_argument("--keep-webm", action="store_true")
    args = ap.parse_args()

    token = args.token or env_token(ROOT / ".env") or env_token(ROOT / ".env.testnet")
    env_file = ROOT / ".env" if (ROOT / ".env").exists() else ROOT / ".env.testnet"
    sid_a = env_value(env_file, "AGENT_A_SESSION", "7")
    sid_b = env_value(env_file, "AGENT_B_SESSION", "8")
    work = Path(args.work) if args.work else Path(tempfile.mkdtemp(prefix="tab402-video-"))
    work.mkdir(parents=True, exist_ok=True)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)

    title_card = work / "card-title.html"
    title_card.write_text(CARD.format(
        eyebrow="QDay Aevum Builder Challenge #1 · chain 44005",
        title='Give an AI agent a <span>budget</span>, not your wallet',
        lead="A stablecoin account you can hand to an agent. It signs a charge; the contract "
             "enforces the caps; the money never leaves the tab until the charge passes.",
        extra="",
        row="<div><b>1</b> spending tab&nbsp; </div><div><b>N</b> delegated sub-agents&nbsp; </div>"
            "<div>one <b>revoke</b> switch</div><div>no wallet to check it</div>",
    ))
    close_card = work / "card-close.html"
    close_card.write_text(CARD.format(
        eyebrow="Adopt it in three lines",
        title="tab402.amerb.com",
        lead="Any agent that can talk to an EVM chain can pay for an API call — no wallet, no gas, "
             "no custody.",
        extra=(
            "<pre><span class=c># pip install web3 eth-account eth-abi</span>\n"
            "<span class=k>from</span> sdk.tab402_client <span class=k>import</span> Tab402Client\n\n"
            "client = Tab402Client(private_key, tab_address)   <span class=c># finds the live session</span>\n"
            "body  = client.fetch(<span class=s>\"https://tab402.amerb.com/api/v1/market-signal\"</span>)</pre>"
        ),
        row="<div>live split: <b>97%</b> merchant · <b>3%</b> facilitator</div>"
            "<div>github.com/hhddyhiid/tab402</div><div>86 contract · 133 off-chain tests</div>",
    ))

    with sync_playwright() as p:
        browser = p.chromium.launch(
            executable_path=args.chrome if Path(args.chrome).exists() else None,
            args=["--no-sandbox", "--disable-dev-shm-usage", "--force-device-scale-factor=1"],
        )
        ctx = browser.new_context(
            viewport={"width": 1920, "height": 1080},
            record_video_dir=str(work),
            record_video_size={"width": 1920, "height": 1080},
        )
        page = ctx.new_page()
        page.set_default_timeout(120_000)

        def cap(text: str, hold: float = 0.0) -> None:
            page.evaluate("t => window.__setCap && window.__setCap(t)", text)
            if hold:
                page.wait_for_timeout(int(hold * 1000))

        def goto_dash() -> None:
            page.goto(f"{args.base}/?token={token}", wait_until="networkidle")
            page.evaluate(CAPTION_JS)
            # never record the "Connecting…" placeholder: wait for the chain snapshot to land
            for attempt in range(3):
                try:
                    page.wait_for_selector(".session-card", timeout=45000)
                    page.wait_for_function(
                        "() => { const el = document.getElementById('stat-tab-balance');"
                        " return el && el.textContent.trim() !== '—'; }",
                        timeout=45000,
                    )
                    break
                except Exception:
                    if attempt == 2:
                        raise
                    page.reload(wait_until="networkidle")
            page.wait_for_timeout(800)

        def scroll(selector: str, offset: int = -90) -> None:
            page.evaluate(
                "([sel, off]) => { const e = document.querySelector(sel); if (e) window.scrollTo({top: e.getBoundingClientRect().top + window.scrollY + off, behavior: 'instant'}); }",
                [selector, offset],
            )
            page.wait_for_timeout(700)

        # 0:00 — title
        page.goto(title_card.as_uri(), wait_until="load")
        page.wait_for_timeout(6500)

        # 0:07 — the lab: the contract answers, with no wallet
        goto_dash()
        page.evaluate("window.scrollTo({top:0})")
        cap("No wallet, no test tokens and no gas: this page asks the live contract itself.", 6.0)
        scroll("#lab-section")
        page.wait_for_selector(".lab-card", timeout=60000)
        page.wait_for_timeout(1200)
        cap("Five questions go to previewCharge() — the same checks, in the same order, as a real charge.", 8.0)
        cap("A sub-agent asks for one base unit past its cap: refused, and the contract names the session that refuses.", 7.5)
        cap("A sub-agent whose parent was revoked: refused by the ancestor — its own permit is still live.", 8.5)
        cap("Each answer carries a mined transaction in which that same refusal actually happened.", 6.0)

        # 0:44 — the delegation tree, read from chain
        scroll("#sessions-heading")
        cap("The same tree, read from chain: agent A's budget, and the narrower one agent A delegated to agent B.", 8.0)
        cap("A child can never outspend its parent: settlement walks the chain and debits every level.", 6.5)

        # 1:00 — one real payment, no wallet for the agent
        scroll("#api-heading")
        cap("Now agent B buys a 0.20 call. No wallet, no gas, no approval.", 3.0)
        page.locator(".resource-card").nth(1).locator('button[data-agent="b"]').click()
        scroll("#stepper-heading")
        cap("402 challenge → policy check → EIP-712 signature → the merchant relays settlement → receipt.", 4.0)
        page.wait_for_selector("#stepper-receipt:not([hidden])", timeout=120_000)
        page.wait_for_timeout(1200)
        cap("Settled on chain: the tx, the gross charge, the 3% fee, and what the merchant actually netted.", 8.0)

        # 1:20 — closing card
        page.goto(close_card.as_uri(), wait_until="load")
        page.wait_for_timeout(9000)

        ctx.close()
        video = page.video.path()
        browser.close()

    print(f"webm: {video}")
    subprocess.run(
        [ffmpeg_bin(), "-y", "-i", str(video), "-c:v", "libx264", "-preset", "medium", "-crf", "22",
         "-pix_fmt", "yuv420p", "-movflags", "+faststart", "-an", str(out)],
        check=True, capture_output=True,
    )
    if not args.keep_webm:
        Path(video).unlink(missing_ok=True)
    probe = subprocess.run([ffmpeg_bin(), "-i", str(out)], capture_output=True, text=True)
    match = re.search(r"Duration: (\d+):(\d+):(\d+\.\d+)", probe.stderr)
    if match:
        h, m, s = match.groups()
        print(f"mp4: {out}  ({int(h) * 3600 + int(m) * 60 + float(s):.1f}s, {out.stat().st_size / 1e6:.1f} MB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
