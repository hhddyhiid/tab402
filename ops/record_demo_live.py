#!/usr/bin/env python3
"""Record the one-take live segment: a buyer pays a separate merchant 0.001 tUSD8, and the chain agrees.

    LD_LIBRARY_PATH=/workspace/.chromelibs/root/usr/lib/x86_64-linux-gnu \
        python3 ops/record_demo_live.py --out downloads/segments/tab402-live.mp4

Three commands run for real while the camera records, and the page prints their actual stdout — no
cut, no compositing, no pre-recorded text:

  1. `ops/shop_probe.py`          the unpaid request: a real 402 whose price is read from the tab
  2. `sdk/tab402_client.py`       session #3 signs an EIP-712 charge, the merchant relays it,
                                  the paid body comes back with its on-chain receipt
  3. `ops/verify_chain.py --text` the same hash re-read from the node, with the Charged memo compared
                                  to the memo the challenge named

The page is a styled terminal window driven by a local bridge (`127.0.0.1`), which is how a browser
can show a process running: the text is that process's stdout, in the order it wrote it.

It spends 0.001 tUSD8 of the demo tab's testnet balance, which is the point of the recording.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SHOP = "https://tab402.amerb.com/shop/quote"
SESSION = 3
PORT = 8771


def env_from_state() -> dict:
    """The operator env a deployed agent would already have: tab, session key, RPC."""
    env = dict(os.environ)
    state = json.loads((ROOT / "secrets" / "testnet-state.json").read_text())
    keys = json.loads((ROOT / "secrets" / "testnet-keys.json").read_text())
    env.update({
        "TAB402_SESSION_KEY": keys["agentA"],
        "TAB_ADDRESS": state["tab"],
        "RPC_URL": state.get("rpc", ""),
        "PYTHONUNBUFFERED": "1",
    })
    return env


class Bridge:
    """Runs one fixed command per step and hands its real output to the page."""

    def __init__(self) -> None:
        self.env = env_from_state()
        self.steps: dict[int, list[str]] = {}
        self.outputs: dict[int, str] = {}
        self.tx = ""
        self.memo = ""
        self.ok = True
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ commands
    def command(self, n: int) -> list[str]:
        py = sys.executable
        if n == 1:
            return [py, "ops/shop_probe.py", SHOP]
        if n == 2:
            return [py, "sdk/tab402_client.py", SHOP, "--session", str(SESSION), "--max-price", "0.01"]
        if n == 3:
            return [py, "ops/verify_chain.py", "--tx", self.tx, "--memo", self.memo, "--text"]
        raise KeyError(n)

    def run(self, n: int) -> dict:
        with self._lock:
            cmd = self.command(n)
            started = time.time()
            proc = subprocess.run(cmd, cwd=str(ROOT), env=self.env, capture_output=True, text=True,
                                  timeout=300)
            text = (proc.stdout or "") + (proc.stderr or "")
            secs = time.time() - started
            self.steps[n] = cmd
            self.outputs[n] = text
            if n == 2:
                self._read_receipt(text)
            return {"lines": text.splitlines(), "secs": round(secs, 1),
                    "exit": proc.returncode, "ok": proc.returncode == 0}

    def _read_receipt(self, text: str) -> None:
        """Take the hash and the memo out of what the command actually printed."""
        try:
            payload = json.loads(text)
            self.tx = (payload.get("receipt") or {}).get("tx_hash") or ""
        except json.JSONDecodeError:
            self.ok = False
        if not self.tx:
            self.ok = False
        memo = re.search(r"memo\s+(0x[0-9a-fA-F]{64})", self.outputs.get(1, ""))
        self.memo = memo.group(1) if memo else ""


def page(bridge: Bridge) -> str:
    steps = [
        {
            "cmd": "python3 ops/shop_probe.py " + SHOP,
            "url": "/exec/1",
            "c0": "One take, uncut. A buyer SDK, a separate merchant process, and chain 44005 as the referee.",
            "c1": "Unpaid first: a real 402. The price, the payee and the memo come back as terms.",
            "c2": "The amount and the memo are contract state — the merchant's word is not what the tab settles.",
            "hold": 6.5,
            "pauses": [],
        },
        {
            "cmd": "python3 sdk/tab402_client.py " + SHOP + f" --session {SESSION} --max-price 0.01",
            "url": "/exec/2",
            "c0": "",
            "c1": "The session key signs an EIP-712 charge inside session #3's caps; the merchant relays it.",
            "c2": "402 → 200: 0.001 tUSD8 settled, 3% to the tab, and the paid body arrives with its receipt.",
            "hold": 9.0,
            "pauses": [{"match": '"tx_hash"', "ms": 2300}, {"match": '"steps"', "ms": 1800}],
        },
        {
            "cmd": None,  # typed when the hash is known: verify_chain --tx 0x… --memo 0x…
            "url": "/exec/3",
            "c0": "Now the same hash, read from the chain instead of from the merchant.",
            "c1": "Charged: session 3, 0.001000 tUSD8, and the memo the challenge named.",
            "c2": "Status 1, memo matches, fee split on chain. The merchant could not have invented this.",
            "hold": 9.0,
            "pauses": [],
        },
    ]
    return PAGE_HTML.replace("__STEPS__", json.dumps(steps))


PAGE_HTML = r"""<!doctype html><meta charset=utf-8><title>tab402 live</title>
<style>
  html,body{margin:0;height:100%;background:radial-gradient(1200px 700px at 30% 15%,#0b2431 0%,#05080c 62%);
    color:#e6f6ff;font-family:"Liberation Sans","DejaVu Sans",sans-serif;overflow:hidden}
  .win{position:absolute;left:72px;right:72px;top:44px;bottom:118px;display:flex;flex-direction:column;
    background:#071019;border:1px solid #1d3b4c;border-radius:16px;overflow:hidden;
    box-shadow:0 30px 90px rgba(0,0,0,.55)}
  .bar{height:52px;flex:0 0 52px;display:flex;align-items:center;gap:14px;padding:0 22px;
    background:#0c212e;border-bottom:1px solid #1d3b4c}
  .dot{width:12px;height:12px;border-radius:50%}
  .bar .t{margin-left:8px;font:600 19px/1 "Liberation Mono","DejaVu Sans Mono",monospace;color:#8fb0bf;letter-spacing:.02em}
  .bar .r{margin-left:auto;display:flex;align-items:center;gap:10px;
    font:600 18px/1 "Liberation Mono","DejaVu Sans Mono",monospace;color:#86efac}
  .bar .r .live{width:10px;height:10px;border-radius:50%;background:#34d399;box-shadow:0 0 10px #34d399}
  .bar .r.work{color:#7dd3fc}
  .bar .r.work .live{background:#7dd3fc;box-shadow:0 0 10px #7dd3fc;animation:pulse 900ms infinite}
  @keyframes pulse{50%{opacity:.25}}
  #term{flex:1;overflow:hidden;padding:26px 34px 40px;font:400 19px/1.5 "Liberation Mono","DejaVu Sans Mono",monospace;
    color:#d7e7f0;white-space:pre-wrap;word-break:break-all}
  .line{min-height:1.5em}
  .ps{color:#7dd3fc;font-weight:600}.pd{color:#38bdf8;opacity:.8}.pp{color:#86efac}
  .cmd{color:#f1f9ff}
  .out{color:#b6cdd8}
  .key{color:#7dd3fc}
  .cap{position:absolute;left:0;right:0;bottom:0;height:100px;display:flex;align-items:center;gap:18px;
    padding:0 76px;background:linear-gradient(to top,rgba(4,14,22,.97),rgba(4,14,22,.82));
    border-top:1px solid rgba(34,211,238,.45);opacity:0;transition:opacity 240ms ease}
  .cap.on{opacity:1}
  .cap .pin{width:10px;height:10px;border-radius:50%;background:#22d3ee;box-shadow:0 0 10px #22d3ee;flex:0 0 10px}
  .cap .txt{font:600 26px/1.35 "Liberation Sans","DejaVu Sans",sans-serif;color:#e6f6ff}
</style>
<div class="win">
  <div class="bar">
    <div class="dot" style="background:#f87171"></div>
    <div class="dot" style="background:#fbbf24"></div>
    <div class="dot" style="background:#34d399"></div>
    <div class="t">tab402 — buyer → merchant → chain 44005 — one take</div>
    <div class="r" id="status"><span class="live"></span><span id="statustext">live · tUSD8 · session 3</span></div>
  </div>
  <div id="term"></div>
</div>
<div class="cap" id="cap"><div class="pin"></div><div class="txt" id="captext"></div></div>
<script>
const STEPS = __STEPS__;
const term = document.getElementById('term');
const cap = document.getElementById('cap');
const capText = document.getElementById('captext');
const status = document.getElementById('status');
const statustext = document.getElementById('statustext');
const sleep = ms => new Promise(r => setTimeout(r, ms));

function caption(t) { capText.textContent = t; cap.classList.toggle('on', !!t); }
function working(on, t) {
  status.classList.toggle('work', !!on);
  statustext.textContent = on ? t : 'live · tUSD8 · session 3';
}
function addLine(text) {
  const d = document.createElement('div');
  d.className = 'line out';
  d.textContent = text;
  term.appendChild(d);
  term.scrollTop = term.scrollHeight;
  return d;
}
async function typeCmd(cmd) {
  const line = document.createElement('div');
  line.className = 'line';
  line.innerHTML = '<span class="ps">tab402@buyer</span><span class="pd">:~/tab402</span><span class="pp">$ </span>';
  const span = document.createElement('span');
  span.className = 'cmd';
  line.appendChild(span);
  term.appendChild(line);
  term.scrollTop = term.scrollHeight;
  for (const ch of cmd) {
    span.textContent += ch;
    term.scrollTop = term.scrollHeight;
    await sleep(14 + Math.random() * 20);
  }
  await sleep(260);
}async function exec(url) {
  working(true, 'working…');
  const t0 = Date.now();
  const timer = setInterval(() => {
    const s = ((Date.now() - t0) / 1000).toFixed(1);
    working(true, 'working · ' + s + 's');
  }, 200);
  const r = await fetch(url, {method: 'POST'});
  const data = await r.json();
  clearInterval(timer);
  working(false);
  return data;
}
async function printLines(lines, pauses) {
  for (const l of lines) {
    addLine(l);
    for (const p of pauses || []) {
      if (p.match && l.includes(p.match)) await sleep(p.ms);
    }
    await sleep(22);
  }
}
(async () => {
  try {
    caption(STEPS[0].c0);   // the beat is named before anything moves
    await sleep(1200);
    let nextCmd = '';
    for (let i = 0; i < STEPS.length; i++) {
      const s = STEPS[i];
      console.log('step start', i);
      await typeCmd(s.cmd || nextCmd);
      console.log('typed', i);
      const started = Date.now();
      const res = await exec(s.url);
      console.log('exec done', i, res.lines.length);
      if (res.cmd) nextCmd = res.cmd;   // step 2 hands step 3 the hash it just settled
      caption(s.c1);
      await printLines(res.lines, s.pauses);
      console.log('printed', i);
      caption(s.c2 || s.c1);
      const left = s.hold - (Date.now() - started) / 1000;
      console.log('hold left', i, left);
      if (left > 0) await sleep(left * 1000);
    }
    await sleep(2000);
    window.__done = true;
  } catch (e) {
    window.__err = String(e && e.stack || e);
    console.error('sequence failed', window.__err);
  }
})();
</script>
"""


def serve(bridge: Bridge) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):  # keep the console for the recording's own output
            pass

        def _send(self, code: int, body: bytes, ctype: str) -> None:
            self.send_response(code)
            self.send_header("content-type", ctype)
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path in ("/", "/index.html"):
                self._send(200, page(bridge).encode(), "text/html; charset=utf-8")
            else:
                self._send(404, b"{}", "application/json")

        def do_POST(self):
            m = re.fullmatch(r"/exec/([123])", self.path)
            if not m:
                self._send(404, b"{}", "application/json")
                return
            n = int(m.group(1))
            if n == 3 and not bridge.tx:
                self._send(500, json.dumps({"lines": ["no hash: step 2 did not settle"], "exit": 1}).encode(),
                           "application/json")
                return
            try:
                out = bridge.run(n)
            except subprocess.TimeoutExpired:
                out = {"lines": ["the command timed out"], "exit": 1, "ok": False, "secs": 300}
            if n == 3:
                # the command line for step 3 only exists once the hash does
                out["cmd"] = "python3 ops/verify_chain.py --tx " + bridge.tx + " --memo " + bridge.memo + " --text"
            if n == 2:
                # hand the page the next command, with the hash this payment just settled
                out["cmd"] = ("python3 ops/verify_chain.py --tx " + bridge.tx + " --memo " + bridge.memo
                              + " --text") if bridge.tx else ""
            self._send(200, json.dumps(out).encode(), "application/json")

    httpd = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd


def ffmpeg_bin() -> str:
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    import imageio_ffmpeg

    return imageio_ffmpeg.get_ffmpeg_exe()


def warm_up() -> None:
    """Open the TLS connections the take will use, so the first command is not the first handshake."""
    import urllib.request
    for url in ("https://tab402.amerb.com/healthz", SHOP, "https://rpc-test.qday.info"):
        try:
            urllib.request.urlopen(urllib.request.Request(url, headers={"user-agent": "Tab402Client/1.0"}),
                                   timeout=20).read(256)
        except Exception:
            pass


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT / "downloads" / "segments" / "tab402-live.mp4"))
    args = ap.parse_args()
    out = Path(args.out).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)

    warm_up()
    bridge = Bridge()
    httpd = serve(bridge)
    print(f"bridge on http://127.0.0.1:{PORT}")

    from playwright.sync_api import sync_playwright

    video_dir = Path(tempfile.mkdtemp(prefix="live-"))
    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--no-sandbox", "--disable-dev-shm-usage"])
        ctx = browser.new_context(viewport={"width": 1920, "height": 1080},
                                  record_video_dir=str(video_dir),
                                  record_video_size={"width": 1920, "height": 1080})
        page_ = ctx.new_page()
        page_.set_default_timeout(300_000)
        page_.goto(f"http://127.0.0.1:{PORT}/", wait_until="load")
        page_.wait_for_function("window.__done === true", timeout=300_000)
        page_.wait_for_timeout(1500)
        video = page_.video.path()
        ctx.close()
        browser.close()

    httpd.shutdown()
    if not bridge.ok or not bridge.tx:
        print("the take did not settle — not producing a video from it")
        return 1
    for n, cmd in bridge.steps.items():
        (out.parent / f"step{n}.log").write_text("$ " + " ".join(cmd) + "\n" + bridge.outputs[n])

    subprocess.run([ffmpeg_bin(), "-y", "-i", str(video), "-c:v", "libx264", "-preset", "medium",
                    "-crf", "20", "-pix_fmt", "yuv420p", "-movflags", "+faststart", "-an", str(out)],
                   check=True, capture_output=True)
    Path(video).unlink(missing_ok=True)
    probe = subprocess.run([ffmpeg_bin(), "-i", str(out)], capture_output=True, text=True)
    m = re.search(r"Duration: (\d+):(\d+):(\d+\.\d+)", probe.stderr)
    secs = (int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))) if m else 0.0
    evidence = {
        "recordedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "video": str(out.relative_to(ROOT)),
        "seconds": round(secs, 1),
        "tc": bridge.tx,
        "memo": bridge.memo,
        "commands": {f"step{n}": " ".join(c) for n, c in bridge.steps.items()},
        "outputs": bridge.outputs,
    }
    (ROOT / "evidence" / "demo-live-run.json").write_text(json.dumps(evidence, indent=2) + "\n")
    print(f"mp4: {out}  ({secs:.1f}s, {out.stat().st_size / 1e6:.1f} MB)  tx {bridge.tx}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
