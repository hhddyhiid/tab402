#!/usr/bin/env python3
"""One payment buys one resource — proven on the deployed merchant, with its cache wiped.

This is the outside view of the third review round's finding. Agent A pays for one resource, then
the script asks the merchant for a *different* one with the same order id:

    python3 ops/live_binding_check.py              # order record still in memory → 403
    python3 ops/live_binding_check.py --cold        # delete the merchant's state, restart it, retry

With `--cold` the merchant is restarted with an empty quote store, so nothing local remembers what
the order bought. The re-download must still work for the resource that was paid for (the answer is
rebuilt from `receiptOf`, and the `Charged` memo proves the path) and must still be refused for any
other resource. Evidence: `evidence/live-binding-run.json`.

The tab is the live one (chain 44005); the only money spent is one catalogue charge, which the demo
budget covers and which is visible on the explorer like any other.
"""

from __future__ import annotations

import argparse
import base64
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from lib import tab402  # noqa: E402
from sdk.tab402_client import Tab402Client  # noqa: E402

BASE = "https://tab402.amerb.com"
PAID = "/api/v1/market-signal"      # 0.25
OTHER = "/api/v1/sentiment"         # 0.20 — a different resource, a different price
THIRD = "/api/v1/forecast"          # 0.35
HOST = "206.187.213.242"
KEY = "/workspace/.ssh/vps_206_ed25519"
REMOTE = "/opt/tab402"


def refetch(base: str, resource: str, key: str, tab: str, chain_id: int, session_id: int,
            order_id: str) -> tuple[int, dict]:
    """GET a resource with nothing but the order id and a fresh session-key proof."""
    proof = tab402.sign_refetch(key, tab, chain_id, session_id,
                                bytes.fromhex(order_id.removeprefix("0x")))
    req = urllib.request.Request(base + resource, headers={
        "X-PAYMENT-REFETCH": base64.b64encode(json.dumps(proof).encode()).decode(),
        "user-agent": "tab402-live-binding-check/1.0",
    })
    try:
        with urllib.request.urlopen(req, timeout=180) as resp:
            return resp.status, json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read() or b"{}")


def wipe_the_store() -> str:
    """Delete the merchant's quote store and restart it: a merchant that remembers nothing."""
    import paramiko

    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(HOST, port=22, username="root",
                   pkey=paramiko.Ed25519Key.from_private_key_file(KEY),
                   timeout=25, banner_timeout=30, auth_timeout=30,
                   allow_agent=False, look_for_keys=False)
    try:
        def run(cmd: str) -> str:
            _in, out, err = client.exec_command(cmd, timeout=120)
            text = out.read().decode(errors="replace")
            if out.channel.recv_exit_status() != 0:
                raise RuntimeError(f"{cmd}: {text[-400:]}{err.read().decode(errors='replace')[-400:]}")
            return text

        before = run("ls -la /opt/tab402/.tab402-state 2>/dev/null || echo '(no state dir)'")
        run("rm -rf /opt/tab402/.tab402-state")
        run("systemctl restart tab402.service")
        for _ in range(90):
            try:
                req = urllib.request.Request(BASE + "/healthz", headers={
                    "user-agent": "Tab402Client/1.0 (+https://tab402.amerb.com)"})
                with urllib.request.urlopen(req, timeout=10) as resp:
                    health = json.loads(resp.read())
                if health.get("ok"):
                    break
            except Exception:
                pass
            time.sleep(1)
        else:
            raise RuntimeError("the merchant did not come back after the restart")
        return before + "\n" + run("ls -la /opt/tab402/.tab402-state 2>/dev/null || echo '(empty)'")
    finally:
        client.close()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cold", action="store_true",
                    help="delete the merchant's state and restart it before the second attempt")
    ap.add_argument("--resource", default=PAID)
    ap.add_argument("--reuse-order", default="",
                    help="an order id already paid on this merchant: prove the cold path without "
                         "spending another charge")
    args = ap.parse_args()

    state = json.loads((ROOT / "secrets/testnet-state.json").read_text())
    keys = json.loads((ROOT / "secrets/testnet-keys.json").read_text())
    tab, chain_id = state["tab"], int(state["chainId"])
    session_id = int(state["agentA"]["sessionId"])
    key = keys["agentA"]

    if args.reuse_order:
        return _cold_only(args, key, tab, chain_id, session_id)

    client = Tab402Client(key, tab, session_id=session_id, network=BASE,
                          max_price=250_000, chain_id=chain_id)
    before = client.remaining()
    print(f"session {session_id} · window {tab402.fmt(before[0])} · lifetime {tab402.fmt(before[1])}")

    paid = client.pay(args.resource)
    order = client.last_order_id
    mid = client.remaining()          # the budget right after the one payment
    print(f"1) paid {args.resource}  tx={paid.receipt.tx_hash}  amount={paid.receipt.amount}  "
          f"order={order}")

    out = {"resource": args.resource, "orderId": order, "tx": paid.receipt.tx_hash,
           "amount": paid.receipt.amount, "sessionId": session_id}

    code, body = refetch(BASE, args.resource, key, tab, chain_id, session_id, order)
    out["sameResource"] = {"status": code, "dataMatches": body.get("data") == paid.body["data"]}
    print(f"2) re-download the paid resource: {code}  same data={out['sameResource']['dataMatches']}")

    for other in (OTHER, THIRD):
        code, body = refetch(BASE, other, key, tab, chain_id, session_id, order)
        out.setdefault("otherResources", []).append(
            {"resource": other, "status": code, "error": body.get("error", ""),
             "detail": body.get("detail", "")})
        print(f"3) re-download {other} with the same order: {code}  {body.get('error', '')}")

    if args.cold:
        out["coldStart"] = {}
        print("4) wiping the merchant's state and restarting it…")
        out["coldStart"]["server"] = wipe_the_store()
        # negatives first, while the store is empty: the refusal must come from the chain's memo
        for other in (OTHER, THIRD):
            t0 = time.time()
            code, body = refetch(BASE, other, key, tab, chain_id, session_id, order)
            out["coldStart"].setdefault("otherResources", []).append(
                {"resource": other, "status": code, "error": body.get("error", ""),
                 "detail": body.get("detail", ""), "seconds": round(time.time() - t0, 2)})
            print(f"5) cold merchant, {other}: {code}  {body.get('error', '')}")
        t0 = time.time()
        code, body = refetch(BASE, args.resource, key, tab, chain_id, session_id, order)
        out["coldStart"]["sameResource"] = {
            "status": code, "dataMatches": body.get("data") == paid.body["data"],
            "resourceBinding": (body.get("receipt") or {}).get("resourceBinding"),
            "recovered": (body.get("receipt") or {}).get("recovered"),
            "seconds": round(time.time() - t0, 2),
        }
        print(f"6) cold merchant, the paid resource: {code}  "
              f"binding={(body.get('receipt') or {}).get('resourceBinding')}  "
              f"{out['coldStart']['sameResource']['seconds']}s")

    after = client.remaining()
    out["chargedOnce"] = after == mid
    out["window"] = [tab402.fmt(before[0]), tab402.fmt(mid[0]), tab402.fmt(after[0])]
    out["lifetime"] = [tab402.fmt(before[1]), tab402.fmt(mid[1]), tab402.fmt(after[1])]
    print(f"lifetime {out['lifetime'][0]} → {out['lifetime'][1]} → {out['lifetime'][2]}"
          f"  charged once={out['chargedOnce']}")

    path = ROOT / "evidence" / "live-binding-run.json"
    path.write_text(json.dumps(out, indent=2) + "\n")
    print(f"evidence: {path}")
    return 0


def _cold_only(args, key: str, tab: str, chain_id: int, session_id: int) -> int:
    """Prove the cold path with an order that was already paid: no new charge."""
    order = args.reuse_order
    out = {"resource": args.resource, "orderId": order, "reusedOrder": True}
    out["coldStart"] = {}
    print("1) wiping the merchant's state and restarting it…")
    out["coldStart"]["server"] = wipe_the_store()
    for other in (OTHER, THIRD):
        t0 = time.time()
        code, body = refetch(BASE, other, key, tab, chain_id, session_id, order)
        out["coldStart"].setdefault("otherResources", []).append(
            {"resource": other, "status": code, "error": body.get("error", ""),
             "detail": body.get("detail", ""), "seconds": round(time.time() - t0, 2)})
        print(f"2) cold merchant, {other}: {code}  {body.get('error', '')}")
    t0 = time.time()
    code, body = refetch(BASE, args.resource, key, tab, chain_id, session_id, order)
    out["coldStart"]["sameResource"] = {
        "status": code, "resource": body.get("resource"),
        "resourceBinding": (body.get("receipt") or {}).get("resourceBinding"),
        "recovered": (body.get("receipt") or {}).get("recovered"),
        "seconds": round(time.time() - t0, 2),
    }
    print(f"3) cold merchant, the paid resource: {code}  "
          f"binding={(body.get('receipt') or {}).get('resourceBinding')}  "
          f"{out['coldStart']['sameResource']['seconds']}s")
    path = ROOT / "evidence" / "live-binding-cold-run.json"
    path.write_text(json.dumps(out, indent=2) + "\n")
    print(f"evidence: {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
