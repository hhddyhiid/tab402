#!/usr/bin/env python3
"""Top up the live SpendTab and open fresh, active sessions — without redeploying.

The deployed contracts never change: this script only moves test tUSD8 into the existing tab and
opens a new root session (agent A) plus a delegated child (agent B), then points `.env.testnet`
at the new session ids so the merchant server and the dashboard use them.

    python3 ops/top_up.py                    # 1.5 tUSD8 deposit, root caps 0.50/1.50/2.00
    python3 ops/top_up.py --deposit 2.0      # more budget for a demo
    python3 ops/top_up.py --dry-run          # print the plan and the balances, send nothing

Keys stay in `secrets/` (git-ignored): `deployer.txt` is the owner, `testnet-keys.json` holds the
merchant and the two agent keys.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eth_account import Account  # noqa: E402

from lib import tab402  # noqa: E402

SECRETS = ROOT / "secrets"
STATE_FILE = SECRETS / "testnet-state.json"
KEYS_FILE = SECRETS / "testnet-keys.json"
EVIDENCE = ROOT / "evidence" / "topup-run.json"


def _label(text: str) -> bytes:
    return text.encode("ascii", "replace")[:32].ljust(32, b"\x00")


def owner_key() -> str:
    for line in (SECRETS / "deployer.txt").read_text().splitlines():
        if "Private key" in line:
            return line.split(":", 1)[1].strip()
    raise RuntimeError("no 'Private key:' line in secrets/deployer.txt")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--deposit", type=float, default=1.5, help="tUSD8 to move into the tab")
    ap.add_argument("--per-charge", type=float, default=0.50)
    ap.add_argument("--window", type=float, default=1.50)
    ap.add_argument("--total", type=float, default=2.00)
    ap.add_argument("--child-per-charge", type=float, default=0.20)
    ap.add_argument("--child-total", type=float, default=0.40)
    ap.add_argument("--days", type=int, default=30, help="root session lifetime (judging runs into December)")
    ap.add_argument("--child-days", type=int, default=30)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    state = json.loads(STATE_FILE.read_text())
    keys = json.loads(KEYS_FILE.read_text())
    w3 = tab402.connect(state["rpc"])
    owner = w3.eth.account.from_key(owner_key())
    merchant = w3.eth.account.from_key(keys["merchant"])
    agent_a = w3.eth.account.from_key(keys["agentA"])
    agent_b = w3.eth.account.from_key(keys["agentB"])

    token = w3.eth.contract(
        address=tab402.Web3.to_checksum_address(tab402.TUSD8),
        abi=[
            {"name": "balanceOf", "type": "function", "stateMutability": "view",
             "inputs": [{"name": "a", "type": "address"}], "outputs": [{"name": "", "type": "uint256"}]},
            {"name": "transfer", "type": "function", "stateMutability": "nonpayable",
             "inputs": [{"name": "to", "type": "address"}, {"name": "a", "type": "uint256"}],
             "outputs": [{"name": "", "type": "bool"}]},
            {"name": "approve", "type": "function", "stateMutability": "nonpayable",
             "inputs": [{"name": "s", "type": "address"}, {"name": "a", "type": "uint256"}],
             "outputs": [{"name": "", "type": "bool"}]},
        ],
    )
    tab = w3.eth.contract(
        address=tab402.Web3.to_checksum_address(state["tab"]), abi=tab402.artifact("SpendTab").abi
    )

    deposit = int(round(args.deposit * 1e6))
    owner_bal = token.functions.balanceOf(owner.address).call()
    merchant_bal = token.functions.balanceOf(merchant.address).call()
    need = deposit - owner_bal
    print(f"owner tUSD8 {tab402.fmt(owner_bal)}  merchant tUSD8 {tab402.fmt(merchant_bal)}  "
          f"tab tUSD8 {tab402.fmt(tab.functions.balance().call())}")
    print(f"plan: deposit {args.deposit} tUSD8, root session {args.per_charge}/{args.window}/{args.total}")

    if need > 0:
        from_merchant = min(int(need), int(merchant_bal))
        if from_merchant > 0:
            print(f"transfer {tab402.fmt(from_merchant)} tUSD8 merchant → owner")
            if not args.dry_run:
                rc = tab402.send(
                    w3, merchant, token.functions.transfer(owner.address, from_merchant), gas=120_000
                )
                print(f"  tx {rc['transactionHash'].to_0x_hex()}  status {rc['status']}")
        short = int(need) - from_merchant
        if short > 0:
            # the unspent tab balance is the owner's money: pull it back before redepositing
            available = int(tab.functions.balance().call())
            pull = min(short, available)
            if pull <= 0:
                raise SystemExit(f"not enough tUSD8: need {tab402.fmt(short)} more and the tab is empty")
            print(f"withdraw {tab402.fmt(pull)} tUSD8 from the tab back to the owner")
            if not args.dry_run:
                rc = tab402.send(w3, owner, tab.functions.withdraw(pull), gas=200_000)
                print(f"  tx {rc['transactionHash'].to_0x_hex()}  status {rc['status']}")
        elif short > 0:
            raise SystemExit(f"not enough tUSD8: need {tab402.fmt(short)} more")
    if args.dry_run:
        counts = tab.functions.sessionCount().call()
        print(f"sessions now: {counts}; would add root #{counts + 1} and child #{counts + 2}")
        return 0

    if owner_bal + max(need, 0) < deposit:
        raise SystemExit("owner still short after the transfer")

    rc = tab402.send(w3, owner, token.functions.approve(tab.address, deposit), gas=120_000)
    print(f"approve   tx {rc['transactionHash'].to_0x_hex()}  status {rc['status']}")
    rc = tab402.send(w3, owner, tab.functions.deposit(deposit), gas=200_000)
    print(f"deposit   tx {rc['transactionHash'].to_0x_hex()}  status {rc['status']}  "
          f"tab now {tab402.fmt(tab.functions.balance().call())} tUSD8")

    now = int(time.time())
    policy = (
        int(round(args.per_charge * 1e6)),
        int(round(args.window * 1e6)),
        int(round(args.total * 1e6)),
        3600,
        now + args.days * 86400,
        True,
        _label("research-agent"),
    )
    rc = tab402.send(
        w3, owner, tab.functions.openSession(agent_a.address, 0, policy, [merchant.address]), gas=600_000
    )
    root_id = tab.functions.sessionCount().call()
    print(f"root      tx {rc['transactionHash'].to_0x_hex()}  status {rc['status']}  session {root_id}")

    child = (
        int(round(args.child_per_charge * 1e6)),
        int(round(args.child_total * 1e6)),
        int(round(args.child_total * 1e6)),
        3600,
        now + args.child_days * 86400,
        False,
        _label("subcontractor-agent"),
    )
    rc = tab402.send(
        w3, agent_a, tab.functions.openSession(agent_b.address, root_id, child, [merchant.address]),
        gas=600_000,
    )
    child_id = tab.functions.sessionCount().call()
    print(f"child     tx {rc['transactionHash'].to_0x_hex()}  status {rc['status']}  session {child_id}")
    if rc["status"] != 1:
        raise SystemExit("the child session did not open; the root policy may forbid delegation")

    # point the server at the fresh sessions (the old ids stay on chain, revoked or exhausted)
    state.update(
        {
            "agentA": {"address": agent_a.address, "sessionId": int(root_id)},
            "agentB": {"address": agent_b.address, "sessionId": int(child_id), "parent": int(root_id)},
            "deposit": deposit,
            "toppedUpAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
    )
    STATE_FILE.write_text(json.dumps(state, indent=2))

    env = {
        "RPC_URL": state["rpc"],
        "CHAIN_ID": str(state["chainId"]),
        "TAB_ADDRESS": state["tab"],
        "MERCHANT_KEY": keys["merchant"],
        "AGENT_A_KEY": keys["agentA"],
        "AGENT_A_SESSION": str(root_id),
        "AGENT_B_KEY": keys["agentB"],
        "AGENT_B_SESSION": str(child_id),
        "DEMO_MODE": "1",
        "PORT": "8402",
        "DEPLOY_BLOCK": str(max(0, int(state.get("deployBlock", 0)) - 1)),
        "NETWORK_NAME": f"qday-aevum-{state['chainId']}",
    }
    (ROOT / ".env.testnet").write_text("\n".join(f"{k}={v}" for k, v in env.items()) + "\n")
    (ROOT / ".env.testnet").chmod(0o600)

    EVIDENCE.parent.mkdir(exist_ok=True)
    EVIDENCE.write_text(json.dumps({
        "at": state["toppedUpAt"],
        "tab": state["tab"],
        "deposit": deposit,
        "tabBalance": tab.functions.balance().call(),
        "rootSession": int(root_id),
        "childSession": int(child_id),
        "policy": policy[:6],
        "childPolicy": child[:6],
    }, indent=2))
    print(f"\nfresh sessions: root {root_id} (agent A), child {child_id} (agent B)")
    print(f"tab balance: {tab402.fmt(tab.functions.balance().call())} tUSD8")
    print(".env.testnet updated")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
