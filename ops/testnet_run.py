#!/usr/bin/env python3
"""Deploy Tab402 to QDay Aevum testnet (chain 44005) and run the full flow with real tUSD8.

This is the on-chain counterpart of ops/demo.py: same contracts, same server, same agent, but
everything settles on the live testnet. Keys live in `secrets/` (never committed):
  secrets/deployer.txt        the owner/deployer key (a test wallet funded from the QDay faucet)
  secrets/testnet-keys.json   agent A, agent B and merchant keys, generated on first run
  secrets/testnet-state.json  addresses and session ids of the deployment in use

Usage:
    python3 ops/testnet_run.py            # deploy (once) and run the demo
    python3 ops/testnet_run.py --run-only # reuse the existing deployment, only run the flow
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import secrets
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eth_account import Account  # noqa: E402
from lib import tab402  # noqa: E402


def _label(text: str) -> bytes:
    """A human-readable bytes32 tag: ASCII, zero-padded, so the dashboard shows the purpose."""
    raw = text.encode("ascii", "replace")[:32]
    return raw.ljust(32, b"\x00")

SECRETS = ROOT / "secrets"
STATE_FILE = SECRETS / "testnet-state.json"
KEYS_FILE = SECRETS / "testnet-keys.json"
PORT = int(os.environ.get("PORT", "8403"))
RPC = os.environ.get("RPC_URL", tab402.AEVUM_RPC)

ROOT_POLICY = dict(perChargeCap=500_000, windowCap=1_500_000, totalCap=2_000_000, epochLength=3600, expiryDays=7)
CHILD_POLICY = dict(perChargeCap=200_000, windowCap=400_000, totalCap=400_000, epochLength=3600, expiryDays=1)
DEPOSIT = int(os.environ.get("TAB402_DEPOSIT", "3000000"))
WITHDRAW = int(os.environ.get("TAB402_WITHDRAW", "1000000"))

TOKEN_ABI = [
    {
        "name": "approve",
        "type": "function",
        "stateMutability": "nonpayable",
        "inputs": [{"name": "s", "type": "address"}, {"name": "a", "type": "uint256"}],
        "outputs": [{"name": "", "type": "bool"}],
    },
    {
        "name": "balanceOf",
        "type": "function",
        "stateMutability": "view",
        "inputs": [{"name": "a", "type": "address"}],
        "outputs": [{"name": "", "type": "uint256"}],
    },
    {
        "name": "transfer",
        "type": "function",
        "stateMutability": "nonpayable",
        "inputs": [{"name": "to", "type": "address"}, {"name": "a", "type": "uint256"}],
        "outputs": [{"name": "", "type": "bool"}],
    },
]


def owner_key() -> str:
    text = (SECRETS / "deployer.txt").read_text()
    for line in text.splitlines():
        if "Private key" in line:
            return line.split(":", 1)[1].strip()
    raise RuntimeError("no private key in secrets/deployer.txt")


class Runner:
    def __init__(self, run_only: bool, fresh: bool) -> None:
        SECRETS.mkdir(exist_ok=True)
        self.w3 = tab402.connect(RPC)
        self.owner = Account.from_key(owner_key())
        self.keys = self._keys()
        self.agent_a = Account.from_key(self.keys["agentA"])
        self.agent_b = Account.from_key(self.keys["agentB"])
        self.merchant = Account.from_key(self.keys["merchant"])
        self.token = self.w3.eth.contract(address=tab402.Web3.to_checksum_address(tab402.TUSD8), abi=TOKEN_ABI)
        self.state = json.loads(STATE_FILE.read_text()) if STATE_FILE.exists() else {}
        self.run_only = run_only or bool(self.state.get("tab")) and not fresh
        self.txs: list[dict] = []
        self.steps: list[dict] = []
        self.server: subprocess.Popen | None = None

    def _keys(self) -> dict:
        if KEYS_FILE.exists():
            return json.loads(KEYS_FILE.read_text())
        keys = {name: Account.create().key.to_0x_hex() for name in ("agentA", "agentB", "merchant")}
        KEYS_FILE.write_text(json.dumps(keys, indent=2))
        KEYS_FILE.chmod(0o600)
        return keys

    # -- reporting ------------------------------------------------------
    def step(self, title: str, detail: str = "", ok: bool = True) -> None:
        print(f"[{'OK  ' if ok else 'FAIL'}] {title}" + (f" - {detail}" if detail else ""))
        self.steps.append({"title": title, "detail": detail, "ok": ok})

    def tx(self, label: str, rc: dict, **extra) -> dict:
        h = rc["transactionHash"].to_0x_hex()
        entry = {
            "label": label,
            "txHash": h,
            "explorer": tab402.explorer_tx(h),
            "block": int(rc["blockNumber"]),
            "gasUsed": int(rc["gasUsed"]),
            "status": int(rc["status"]),
        }
        entry.update(extra)
        self.txs.append(entry)
        self.step(label, f"{h} (gas {entry['gasUsed']})")
        return entry

    # -- deployment -----------------------------------------------------
    def deploy(self) -> None:
        assert tab402.TUSD8
        print(f"owner {self.owner.address}  tQDAY {self.w3.eth.get_balance(self.owner.address) / 1e18:.4f}"
              f"  tUSD8 {tab402.fmt(self.token.functions.balanceOf(self.owner.address).call())}")
        factory = tab402.deploy(self.w3, self.owner, tab402.artifact("SpendTabFactory"), tab402.TUSD8)
        self.step("deploy SpendTabFactory", factory.address)
        rc = tab402.send(self.w3, self.owner, factory.functions.createTab(), gas=3_500_000)
        self.tx("create the owner's Tab (CREATE2)", rc, factory=factory.address)
        tab_addr = factory.functions.tabOf(self.owner.address).call()
        if int(tab_addr, 16) == 0:
            raise RuntimeError("factory did not register the tab")
        tab = self.w3.eth.contract(address=tab_addr, abi=tab402.artifact("SpendTab").abi)
        self.step("tab", tab_addr)

        # Delegating is an administration step the agent signs itself, so agent A needs a
        # little native gas. Purchases never do: the merchant relays those.
        rc = tab402.send_native(self.w3, self.owner, self.agent_a.address, 50_000_000_000_000_000)
        self.tx("fund agent A with 0.05 tQDAY for session administration", rc, to=self.agent_a.address)
        # The merchant relays settlements, so it needs a small gas float of its own.
        rc = tab402.send_native(self.w3, self.owner, self.merchant.address, 50_000_000_000_000_000)
        self.tx("fund the merchant relayer with 0.05 tQDAY gas float", rc, to=self.merchant.address)

        rc = tab402.send(self.w3, self.owner, self.token.functions.approve(tab_addr, DEPOSIT), gas=120_000)
        self.tx("approve tUSD8 to the tab", rc)
        rc = tab402.send(self.w3, self.owner, tab.functions.deposit(DEPOSIT), gas=200_000)
        self.tx(f"deposit {tab402.fmt(DEPOSIT)} tUSD8", rc, amount=DEPOSIT)

        expiry = int(time.time()) + ROOT_POLICY["expiryDays"] * 86400
        policy = (
            ROOT_POLICY["perChargeCap"],
            ROOT_POLICY["windowCap"],
            ROOT_POLICY["totalCap"],
            ROOT_POLICY["epochLength"],
            expiry,
            True,
            _label("research-agent"),
        )
        rc = tab402.send(self.w3, self.owner, tab.functions.openSession(self.agent_a.address, 0, policy, [self.merchant.address]), gas=600_000)
        self.tx("open root session for agent A", rc, sessionId=1, policy=ROOT_POLICY)

        child_policy = (
            CHILD_POLICY["perChargeCap"],
            CHILD_POLICY["windowCap"],
            CHILD_POLICY["totalCap"],
            CHILD_POLICY["epochLength"],
            int(time.time()) + CHILD_POLICY["expiryDays"] * 86400,
            False,
            _label("subcontractor-agent"),
        )
        rc = tab402.send(self.w3, self.agent_a, tab.functions.openSession(self.agent_b.address, 1, child_policy, [self.merchant.address]), gas=600_000)
        self.tx("agent A delegates a sub-session to agent B", rc, sessionId=2, parent=1, policy=CHILD_POLICY)

        env_path = ROOT / ".env.testnet"
        env_path.write_text(
            "\n".join(
                f"{k}={v}"
                for k, v in {
                    "RPC_URL": RPC,
                    "CHAIN_ID": "44005",
                    "TAB_ADDRESS": tab_addr,
                    "MERCHANT_KEY": self.keys["merchant"],
                    "AGENT_A_KEY": self.keys["agentA"],
                    "AGENT_A_SESSION": "1",
                    "AGENT_B_KEY": self.keys["agentB"],
                    "AGENT_B_SESSION": "2",
                    "DEMO_MODE": "1",
                    "PORT": "8402",
                    "DEPLOY_BLOCK": str(max(0, int(rc["blockNumber"]) - 1)),
                    "NETWORK_NAME": "qday-aevum-44005",
                }.items()
            )
            + "\n"
        )
        env_path.chmod(0o600)

        self.state = {
            "chainId": self.w3.eth.chain_id,
            "rpc": RPC,
            "factory": factory.address,
            "tab": tab_addr,
            "owner": self.owner.address,
            "merchant": self.merchant.address,
            "agentA": {"address": self.agent_a.address, "sessionId": 1},
            "agentB": {"address": self.agent_b.address, "sessionId": 2, "parent": 1},
            "deposit": DEPOSIT,
            "deployBlock": int(rc["blockNumber"]),
            "deployedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        STATE_FILE.write_text(json.dumps(self.state, indent=2))
        self.step("state saved", str(STATE_FILE.relative_to(ROOT)))

    # -- the flow -------------------------------------------------------
    def server_env(self) -> dict:
        env = os.environ.copy()
        env.update(
            {
                "RPC_URL": RPC,
                "CHAIN_ID": str(self.state["chainId"]),
                "TAB_ADDRESS": self.state["tab"],
                "MERCHANT_KEY": self.keys["merchant"],
                "AGENT_A_KEY": self.keys["agentA"],
                "AGENT_A_SESSION": "1",
                "AGENT_B_KEY": self.keys["agentB"],
                "AGENT_B_SESSION": "2",
                "DEMO_MODE": "1",
                "PORT": str(PORT),
                "DEPLOY_BLOCK": str(max(0, int(self.state["deployBlock"]) - 1)),
                "NETWORK_NAME": f"qday-aevum-{self.state['chainId']}",
                # OWNER_KEY is deliberately absent: the merchant server never needs it.
            }
        )
        return env

    def start_server(self) -> None:
        self.server = subprocess.Popen(
            [sys.executable, str(ROOT / "server" / "app.py")],
            env=self.server_env(),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        for _ in range(80):
            time.sleep(0.5)
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/healthz", timeout=2) as r:
                    if r.status == 200:
                        self.step("merchant server", f"http://127.0.0.1:{PORT} on chain {self.state['chainId']}")
                        return
            except Exception:
                continue
        raise RuntimeError("merchant server did not start")

    def stop_server(self) -> None:
        if self.server:
            self.server.terminate()
            self.server.wait(timeout=10)
            self.server = None

    def run_flow(self) -> dict:
        tab = self.w3.eth.contract(address=self.state["tab"], abi=tab402.artifact("SpendTab").abi)
        base = f"http://127.0.0.1:{PORT}"
        purchases: list[dict] = []

        status, _h, body = self._http(f"{base}/api/v1/market-signal")
        terms = body.get("accepts", [{}])[0]
        self.step(
            "unpaid request",
            f"HTTP {status}, price {tab402.fmt(int(terms.get('maxAmountRequired', 0)))} tUSD8 to {terms.get('payTo')}",
            status == 402,
        )
        challenge = {"status": status, "terms": terms}

        from agent.agent import Agent

        agent_a = Agent("a", self.keys["agentA"], 1, RPC, self.state["tab"])
        agent_b = Agent("b", self.keys["agentB"], 2, RPC, self.state["tab"])
        script = [
            ("A", agent_a, "/api/v1/market-signal", True),
            ("A", agent_a, "/api/v1/sentiment", True),
            ("A", agent_a, "/api/v1/forecast", True),
            ("B", agent_b, "/api/v1/sentiment", True),
            ("B", agent_b, "/api/v1/market-signal", False),  # above the child's per-charge cap
        ]
        for who, agent, resource, expect_ok in script:
            res = agent.buy(base, resource)
            purchases.append({"agent": who, "resource": resource, "expectedOk": expect_ok, **res.as_dict()})
            self.step(
                f"agent {who} buys {resource}",
                ("settled " + (res.payment or {}).get("txHash", "")) if res.ok else f"refused: {res.reason}",
                res.ok == expect_ok,
            )
            if res.payment and res.payment.get("txHash"):
                self.txs.append(
                    {
                        "label": f"charge: agent {who} -> {resource}",
                        "txHash": res.payment["txHash"],
                        "explorer": res.payment.get("explorer") or tab402.explorer_tx(res.payment["txHash"]),
                        "block": res.payment["blockNumber"],
                        "amount": int(res.payment["amount"]),
                        "sessionId": res.payment["sessionId"],
                    }
                )

        # replay: the same signed payment is answered from the receipt store, never charged twice
        replay = self._manual_purchase(base, "/api/v1/market-signal", self.keys["agentA"], 1)
        second, _h2, body2 = self._http(f"{base}/api/v1/market-signal", payment=replay["header"]) if replay else (None, None, {})
        same_tx = bool(
            replay
            and replay.get("payment")
            and (body2 or {}).get("receipt")
            and (body2 or {})["receipt"].get("txHash") == replay["payment"].get("txHash")
        )
        self.step(
            "replay of a settled payment",
            f"first HTTP {replay['status']}, replay HTTP {second}"
            + (" — same receipt, no second charge" if same_tx else " — NO RECEIPT MATCH"),
            bool(replay) and replay["status"] == 200 and second == 200 and same_tx,
        )
        purchases.append(
            {
                "agent": "A",
                "resource": "/api/v1/market-signal",
                "replay": True,
                "ok": bool(same_tx),
                "expectedOk": True,
                "payment": replay.get("payment") if replay else None,
                "first": replay and replay["status"],
                "second": second,
            }
        )
        if replay and replay.get("payment"):
            self.txs.append(
                {
                    "label": "charge: replay test (first settlement)",
                    "txHash": replay["payment"]["txHash"],
                    "explorer": replay["payment"].get("explorer") or tab402.explorer_tx(replay["payment"]["txHash"]),
                    "block": replay["payment"]["blockNumber"],
                    "amount": int(replay["payment"]["amount"]),
                    "sessionId": replay["payment"]["sessionId"],
                }
            )

        # window budget
        res = agent_a.buy(base, "/api/v1/forecast")
        self.step("agent A buys forecast again (window budget)", f"refused: {res.reason}" if not res.ok else "SETTLED", not res.ok)
        purchases.append({"agent": "A", "resource": "/api/v1/forecast", "expectedOk": False, **res.as_dict()})

        # owner revokes instantly, from the owner key, not from the server
        rc = tab402.send(self.w3, self.owner, tab.functions.revokeSession(1), gas=300_000)
        self.tx("owner revokes the root session", rc, sessionId=1)
        res = agent_a.buy(base, "/api/v1/sentiment")
        self.step("agent A after revocation", f"refused: {res.reason}" if not res.ok else "SETTLED", not res.ok)
        purchases.append({"agent": "A", "resource": "/api/v1/sentiment", "expectedOk": False, **res.as_dict()})

        # unspent budget comes back
        balance_before = int(tab.functions.balance().call())
        owner_before = int(self.token.functions.balanceOf(self.owner.address).call())
        withdraw = min(WITHDRAW, balance_before)
        rc = tab402.send(self.w3, self.owner, tab.functions.withdraw(withdraw), gas=200_000)
        self.tx(f"owner withdraws {tab402.fmt(withdraw)} tUSD8 of unspent budget", rc, amount=withdraw)
        self.step(
            "balance after withdrawal",
            f"tab {tab402.fmt(balance_before)} -> {tab402.fmt(int(tab.functions.balance().call()))} tUSD8,"
            f" owner {tab402.fmt(owner_before)} -> {tab402.fmt(int(self.token.functions.balanceOf(self.owner.address).call()))} tUSD8",
        )

        receipts = tab402.charged_events(tab, from_block=max(0, int(self.state["deployBlock"]) - 1))
        return {
            "challenge": challenge,
            "purchases": purchases,
            "receipts": receipts,
            "sessions": [tab402.session(tab, i) for i in (1, 2)],
            "tabBalance": int(tab.functions.balance().call()),
            "merchantBalance": int(self.token.functions.balanceOf(self.merchant.address).call()),
            "ownerBalance": int(self.token.functions.balanceOf(self.owner.address).call()),
        }

    # -- helpers --------------------------------------------------------
    def _http(self, url: str, payment: str | None = None) -> tuple[int, dict, dict]:
        req = urllib.request.Request(url)
        if payment:
            req.add_header("X-PAYMENT", payment)
        try:
            with urllib.request.urlopen(req, timeout=90) as resp:
                return resp.status, dict(resp.headers), json.loads(resp.read().decode() or "{}")
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode()
            try:
                return exc.code, dict(exc.headers), json.loads(raw or "{}")
            except json.JSONDecodeError:
                return exc.code, dict(exc.headers), {"raw": raw}

    def _manual_purchase(self, base: str, resource: str, key: str, session_id: int):
        status, _h, body = self._http(base + resource)
        if status != 402:
            return None
        terms = body["accepts"][0]
        price = int(terms["maxAmountRequired"])
        order_id = bytes.fromhex(str(terms["orderId"]).removeprefix("0x"))
        deadline = int(time.time()) + 240
        memo = tab402.resource_memo(resource)
        sig = tab402.sign_charge(key, self.state["tab"], self.w3.eth.chain_id, session_id, terms["payTo"], price, order_id, deadline, memo)
        payload = {
            "x402Version": 1,
            "scheme": "tab402-exact",
            "sessionId": session_id,
            "payer": Account.from_key(key).address,
            "payTo": terms["payTo"],
            "amount": str(price),
            "orderId": "0x" + order_id.hex(),
            "deadline": deadline,
            "memo": "0x" + memo.hex(),
            "signature": sig,
        }
        header = base64.b64encode(json.dumps(payload).encode()).decode()
        status, headers, _body = self._http(base + resource, payment=header)
        raw = headers.get("X-PAYMENT-RESPONSE") or headers.get("x-payment-response")
        receipt = json.loads(base64.b64decode(raw)) if raw else None
        return {"status": status, "header": header, "payment": receipt, "body": _body}

    # -- main -----------------------------------------------------------
    def run(self) -> dict:
        if not self.state or self.run_only is False:
            self.deploy()
        else:
            self.step("reusing deployment", self.state["tab"])
        self.start_server()
        try:
            result = self.run_flow()
        finally:
            self.stop_server()
        evidence = {
            "network": f"qday-aevum-{self.state['chainId']}",
            "rpc": RPC,
            "explorer": tab402.AEVUM_EXPLORER,
            "setup": self.state,
            "flows": result,
            "txs": self.txs,
            "steps": self.steps,
            "finishedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        (ROOT / "evidence" / "testnet-run.json").write_text(json.dumps(evidence, indent=2, ensure_ascii=False))
        self.write_markdown(evidence)
        return evidence

    def write_markdown(self, e: dict) -> None:
        s = e["setup"]
        lines = [
            "# Tab402 - live run on QDay Aevum testnet (chain 44005)",
            "",
            f"- explorer: {e['explorer']}",
            f"- tab: [`{s['tab']}`]({tab402.explorer_address(s['tab'])})",
            f"- factory: `{s['factory']}`",
            f"- tUSD8: `{tab402.TUSD8}`",
            f"- owner: `{s['owner']}`  agent A: `{s['agentA']['address']}` (session 1)  agent B: `{s['agentB']['address']}` (session 2, delegated)",
            f"- merchant: `{s['merchant']}`",
            f"- deposit: {tab402.fmt(s['deposit'])} tUSD8; tab balance at the end: {tab402.fmt(e['flows']['tabBalance'])} tUSD8",
            f"- token balance at the end: merchant {tab402.fmt(e['flows']['merchantBalance'])} tUSD8, owner {tab402.fmt(e['flows']['ownerBalance'])} tUSD8",
            "",
            "## Agent purchases",
            "",
            "| agent | resource | result | amount | tx / reason |",
            "|---|---|---|---|---|",
        ]
        for p in e["flows"]["purchases"]:
            pay = p.get("payment") or {}
            amount = pay.get("amount")
            outcome = "settled" if p.get("ok") else "refused"
            detail = pay.get("txHash") or p.get("reason") or (f"settled, replay HTTP {p.get('second')}" if p.get("replay") else "")
            if pay.get("txHash"):
                detail = f"[{pay['txHash'][:18]}…]({pay.get('explorer') or tab402.explorer_tx(pay['txHash'])})"
            lines.append(f"| {p['agent']} | `{p['resource']}` | {outcome} | {tab402.fmt(int(amount)) if amount else '-'} | {detail} |")

        lines += ["", "## Sessions", ""]
        for sess in e["flows"]["sessions"]:
            lines.append(
                f"- session {sess['id']} (`{sess['key']}`): per-charge {tab402.fmt(sess['perChargeCap'])}, "
                f"window {tab402.fmt(sess['windowSpent'])}/{tab402.fmt(sess['windowCap'])}, "
                f"lifetime {tab402.fmt(sess['totalSpent'])}/{tab402.fmt(sess['totalCap'])}, active={sess['active']}"
            )

        lines += ["", "## On-chain receipts (Charged events)", ""]
        for r in e["flows"]["receipts"]:
            lines.append(
                f"- session {r['sessionId']}: {tab402.fmt(r['amount'])} tUSD8 -> `{r['payee']}` "
                f"order `{r['orderId']}` [{r['txHash'][:18]}…]({tab402.explorer_tx(r['txHash'])})"
            )

        lines += ["", "## All transactions", ""]
        for t in e["txs"]:
            lines.append(f"- {t['label']}: [{t['txHash']}]({t['explorer']})")
        (ROOT / "evidence" / "ONCHAIN_RUN.md").write_text("\n".join(lines) + "\n")
        print("evidence written to evidence/testnet-run.json and evidence/ONCHAIN_RUN.md")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run-only", action="store_true")
    ap.add_argument("--fresh", action="store_true", help="deploy a new factory even if a state file exists")
    args = ap.parse_args()
    runner = Runner(args.run_only, args.fresh)
    evidence = runner.run()
    failed = [s for s in evidence["steps"] if not s["ok"]]
    print(f"\n{len(evidence['steps'])} steps, {len(failed)} unexpected")
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
