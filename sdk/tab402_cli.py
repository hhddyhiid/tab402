#!/usr/bin/env python3
"""tab402 - one command for everything a judge or an agent wants to do with a deployment.

Read-only commands need no key and no gas; the two that spend need a session key.

    python3 sdk/tab402_cli.py lab                       # what the live contract would refuse, and why
    python3 sdk/tab402_cli.py state                      # balances, fee collected, recent receipts
    python3 sdk/tab402_cli.py tree --tab 0x…             # the delegation tree, read from chain
    python3 sdk/tab402_cli.py preview --session 11 --amount 0.3
    python3 sdk/tab402_cli.py verify --tx 0x…            # re-read one payment from its receipt
    python3 sdk/tab402_cli.py pay    --key 0x… --session 11 --resource /api/v1/sentiment
    python3 sdk/tab402_cli.py recover --key 0x… --session 11 --resource … --order 0x…

Everything is printed as text a terminal can read; `--json` gives the raw payload to a script.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from lib import tab402  # noqa: E402
from sdk import tab402_policies as policies  # noqa: E402

DEFAULT_URL = os.environ.get("TAB402_URL", "https://tab402.amerb.com")
# Cloudflare in front of the demo refuses the stock `Python-urllib/3.x` signature (error 1010), so a
# script has to say what it is: the same client name the SDK uses.
USER_AGENT = "tab402-cli/1.0 (+https://tab402.amerb.com)"


def _get(url: str, timeout: int = 30) -> dict:
    req = urllib.request.Request(url, headers={"accept": "application/json", "user-agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as exc:
        body = exc.read().decode(errors="replace")
        try:
            detail = json.loads(body).get("error", body)
        except Exception:
            detail = body
        raise SystemExit(f"{url}: HTTP {exc.code} - {detail}")


def _usd(value) -> str:
    try:
        return tab402.fmt(int(value)) + " tUSD8"
    except (TypeError, ValueError):
        return str(value)


def cmd_state(args: argparse.Namespace) -> int:
    d = _get(args.url + "/api/state")
    if args.json:
        print(json.dumps(d, indent=2))
        return 0
    print(f"tab        {d['tab']}  (chain {d['chainId']})")
    print(f"merchant   {d['merchant']}")
    print(f"balance    {_usd(d['balance'])} in the tab · {_usd(d['merchantBalance'])} at the merchant")
    print(f"fee        {d['fee']['percent']}% -> {d['fee']['facilitator']} · {_usd(d['fee']['collected'])} collected on {d['fee']['charges']} charges")
    reg = d.get("registry") or {}
    print(f"registry   {reg.get('address')} (enforced={reg.get('enforced')}, merchant registered={reg.get('merchantRegistered')})")
    print(f"sessions   {len(d['sessions'])}")
    for s in d["sessions"]:
        st = s.get("status") or {}
        rem = s.get("remaining") or {}
        mark = "live" if st.get("live") else f"blocked ({st.get('reason') or st.get('code')})"
        parent = f" <- #{s['parent']}" if int(s.get("parent") or 0) else ""
        print(f"  #{s['id']:<3} depth {s.get('depth')} {mark:<28} cap {_usd(s.get('perChargeCap'))}"
              f"  left {_usd(rem.get('window'))}/{_usd(rem.get('total'))}{parent}")
    print(f"receipts   {d['receiptCount']} settled, {_usd(d['tabReceived'])} gross")
    return 0


def cmd_lab(args: argparse.Namespace) -> int:
    d = _get(args.url + "/api/lab")
    if args.json:
        print(json.dumps(d, indent=2))
        return 0
    print(f"asked the tab at block {d['asOfBlock']} (chain {d['chainId']}): {d['how']}")
    for sc in d.get("scenarios", []):
        r = sc.get("result") or {}
        if r.get("allowed"):
            verdict = f"accepted - {_usd(r['gross'])} -> {_usd(r['merchantNet'])} merchant + {_usd(r['fee'])} fee"
        elif r:
            by = r.get("failingSessionName") or sc["sessionName"]
            verdict = f"refused  code {r['code']} ({r['reason']}) by {by}"
        else:
            verdict = f"no answer: {sc.get('error')}"
        print(f"\n  {sc['title']}\n    {sc['ask']}\n    {verdict}")
        ev = sc.get("evidence")
        if ev:
            print(f"    mined: {ev['of']} - {ev['error']} - {ev['explorer']}")
    return 0


def cmd_preview(args: argparse.Namespace) -> int:
    q = urllib.parse.urlencode({"session": args.session, "amount": args.amount,
                                **({"payee": args.payee} if args.payee else {})})
    d = _get(f"{args.url}/api/preview?{q}")
    if args.json:
        print(json.dumps(d, indent=2))
        return 0
    if d["allowed"]:
        print(f"accepted: {_usd(d['gross'])} -> {_usd(d['merchantNet'])} merchant + {_usd(d['fee'])} fee")
    else:
        print(f"refused: code {d['code']} ({d['reason']}) by {d['failingSessionName']}")
    return 0


def cmd_tree(args: argparse.Namespace) -> int:
    d = _get(f"{args.url}/api/tab?address={urllib.parse.quote(args.tab)}")
    if args.json:
        print(json.dumps(d, indent=2))
        return 0
    print(f"{d['address']} owner {d['owner']} · {_usd(d['balance'])} · fee {d['feeBps'] / 100}%")
    by_parent: dict[int, list[dict]] = {}
    for s in d["sessions"]:
        by_parent.setdefault(int(s.get("parent") or 0), []).append(s)

    def walk(parent: int, depth: int) -> None:
        for s in sorted(by_parent.get(parent, []), key=lambda r: int(r["id"])):
            st = s.get("status") or {}
            rem = s.get("remaining") or {}
            mark = "live" if st.get("live") else f"blocked: {st.get('reason') or st.get('code')}"
            label = f" {s['labelText']}" if s.get("labelText") else ""
            print("  " * depth + f"#{s['id']}{label}  per-charge {_usd(s.get('perChargeCap'))}"
                  f"  window {_usd(rem.get('window'))}  lifetime {_usd(rem.get('total'))}  {mark}")
            walk(int(s["id"]), depth + 1)

    walk(0, 0)
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    d = _get(f"{args.url}/api/verify?tx={urllib.parse.quote(args.tx)}")
    if args.json:
        print(json.dumps(d, indent=2))
        return 0
    print(f"{d['txHash']} block {d['blockNumber']} status {d['status']} gas {d['gasUsed']}")
    for c in d.get("charges", []):
        print(f"  session {c['sessionId']} paid {_usd(c['amount'])} to {c['payee']} (order {c['orderId']})")
        print(f"  fee {_usd(c.get('fee', 0))} · merchant net {_usd(int(c['amount']) - int(c.get('fee', 0)))}")
    if not d.get("charges"):
        print("  no Charged event: a create, deposit, session or revoke transaction")
    return 0


def _client(args: argparse.Namespace):
    from sdk.tab402_client import Tab402Client  # imported late: read-only commands need no SDK
    if not args.key:
        raise SystemExit("this command signs a charge: pass --key (the session key) and --tab")
    return Tab402Client(
        args.key, args.tab, session_id=int(args.session) if args.session else None,
        network=args.url, rpc_url=args.rpc,
    )


def cmd_pay(args: argparse.Namespace) -> int:
    client = _client(args)
    payment = client.pay(args.resource)
    print(f"paid {_usd(payment.amount)} · tx {payment.receipt.tx_hash}")
    print(json.dumps(payment.body.get("data", payment.body), indent=2)[:2000])
    return 0


def cmd_recover(args: argparse.Namespace) -> int:
    client = _client(args)
    payment = client.recover(args.resource, args.order)
    print(f"recovered order {args.order} without a second charge (tx {payment.receipt.tx_hash})")
    print(json.dumps(payment.body.get("data", payment.body), indent=2)[:2000])
    return 0


def cmd_policy_list(args: argparse.Namespace) -> int:
    """Every shipped template, one line each, read straight from policies/*.json."""
    for name in policies.names():
        print(f"{name:18s} {policies.describe(policies.load(name))}")
    print("\nA child template must fit under its parent: per-charge <= window <= lifetime, and no expiry beyond it.")
    return 0


def cmd_policy_show(args: argparse.Namespace) -> int:
    """One template as the numbers `openSession` will actually receive."""
    doc = policies.load(args.name)
    key, parent, policy, allow = policies.open_session_args(
        doc, args.key or "0x" + "00" * 20, parent=int(args.parent), now=args.now
    )
    if args.json:
        print(json.dumps({"name": args.name, "document": doc, "policy": list(policy),
                          "key": key, "parent": parent, "allowPayees": allow}, indent=2))
        return 0
    print(policies.describe(doc))
    print(f"  key            {key}")
    print(f"  parent         #{parent}" + (" (root: the owner signs it)" if parent == 0 else ""))
    print(f"  per-charge     {_usd(policy[0])}")
    print(f"  window         {_usd(policy[1])} every {policy[3]} s")
    print(f"  lifetime       {_usd(policy[2])}")
    print(f"  expiresAt      {policy[4]}" + (f"  ({args.now} + {doc['expiresInHours']} h)" if args.now else ""))
    print(f"  may delegate   {policy[5]}")
    print(f"  label          {doc.get('label', '')}")
    print(f"  allowlist      {allow or 'any registered payee'}")
    if args.parent and args.parent_doc:
        parent_doc = policies.load(args.parent_doc)
        reasons = policies.why_not_under(dict(doc, parent=args.parent), parent_doc, now=args.now)
        print("  under parent   " + ("fits" if not reasons else "; ".join(reasons)))
    print("\nNothing was signed: this is the plan an owner (or a parent key) would submit to openSession().")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="tab402", description="Talk to a Tab402 deployment.")
    ap.add_argument("--url", default=DEFAULT_URL, help=f"merchant base URL (default {DEFAULT_URL})")
    ap.add_argument("--json", action="store_true", help="print the raw payload")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("state", help="balances, fee, sessions and receipts").set_defaults(fn=cmd_state)
    sub.add_parser("lab", help="ask the contract what it would refuse").set_defaults(fn=cmd_lab)

    p = sub.add_parser("preview", help="one free preview of one charge")
    p.add_argument("--session", required=True, type=int)
    p.add_argument("--amount", required=True, help="tUSD8 amount, e.g. 0.25")
    p.add_argument("--payee", default="")
    p.set_defaults(fn=cmd_preview)

    p = sub.add_parser("tree", help="the delegation tree of any SpendTab")
    p.add_argument("--tab", required=True)
    p.set_defaults(fn=cmd_tree)

    p = sub.add_parser("verify", help="re-read one payment from its receipt")
    p.add_argument("--tx", required=True)
    p.set_defaults(fn=cmd_verify)

    for name, fn, text in (("pay", cmd_pay, "pay one resource and print the data"),
                           ("recover", cmd_recover, "finish a purchase whose response was lost")):
        p = sub.add_parser(name, help=text)
        p.add_argument("--key", required=True, help="the session key (never leaves this process)")
        p.add_argument("--tab", required=True)
        p.add_argument("--session", default="")
        p.add_argument("--resource", required=True)
        p.add_argument("--rpc", default="", help="RPC URL (default: Aevum testnet)")
        if name == "recover":
            p.add_argument("--order", required=True, help="the order id the lost response named")
        p.set_defaults(fn=fn)

    sub.add_parser("policy", help="list the shipped session-policy templates").set_defaults(fn=cmd_policy_list)

    p = sub.add_parser("policy-show", help="turn one template into the numbers openSession takes")
    p.add_argument("name", help="template name, e.g. research-agent")
    p.add_argument("--key", default="", help="the session key the policy is for (default: 0x00…00)")
    p.add_argument("--parent", type=int, default=0, help="parent session id (0 = a root session)")
    p.add_argument("--parent-doc", default="", help="check this template against another one as its parent")
    p.add_argument("--now", type=int, default=None, help="resolve expiresInHours against this unix time")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_policy_show)

    args = ap.parse_args(argv)
    return int(args.fn(args))


if __name__ == "__main__":
    raise SystemExit(main())
