#!/usr/bin/env python3
"""Tab402 end-to-end demo on a local fork of the live QDay Aevum testnet.

What it proves, in one run:

  1. the contracts deploy on Aevum's own state (chain 44005 forked as 440050, real tUSD8)
  2. an owner funds a tab, opens a capped session for agent A, and agent A delegates a
     narrower sub-session to agent B
  3. an unpaid API call returns a 402 challenge; paid calls settle real tUSD8 on chain and
     return a receipt with the transaction hash
  4. the per-charge cap, the window budget, replay protection and instant revocation each
     refuse a payment with a plain-language reason
  5. the owner can withdraw the unspent budget at any time

The fork number 440050 is the starter kit's convention: signatures and contract addresses
made here can never be replayed on the real testnet.

Usage:  python3 ops/demo.py [--port 8402] [--keep]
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

FORK_PORT = 8555
FORK_CHAIN_ID = 440050

# Public anvil development keys. They are printed in every anvil start-up, hold nothing on any
# real network, and are used here only so the demo is reproducible end to end.
KEYS = {
    "owner": "0xac0974bec39a17e36ba4a6b4d238ff944bacb478cbed5efcae784d7bf4f2ff80",
    "agentA": "0x59c6995e998f97a5a0044966f0945389dc9e86dae88c7a8412f4603b6b78690d",
    "agentB": "0x5de4111afa1a4b94908f83103eb1f1706367c2e68ca870fc3fb9a804cdab365a",
    "merchant": "0x7c852118294e51e653712a81e05800f419141751be58f605c371e15141b007a6",
}

# A real tUSD8 holder on Aevum, used only as the funding source inside the fork.
FUNDER = "0x94ef5dB164e7BBf4149e298c5588C035Ea8E9C05"

ROOT_POLICY = {
    "perChargeCap": 500_000,
    "windowCap": 1_500_000,
    "totalCap": 2_000_000,
    "epochLength": 3600,
    "expiryDays": 7,
    "allowDelegate": True,
}
CHILD_POLICY = {
    "perChargeCap": 200_000,
    "windowCap": 400_000,
    "totalCap": 400_000,
    "epochLength": 3600,
    "expiryDays": 1,
    "allowDelegate": False,
}
DEPOSIT = 3_000_000


class Demo:
    def __init__(self, port: int, keep: bool) -> None:
        self.port = port
        self.keep = keep
        # the local merchant server requires this token for the owner routes, and the demo's own
        # POSTs have to send the same value it starts the server with
        self.admin_token = "local-demo"
        self.anvil: subprocess.Popen | None = None
        self.server: subprocess.Popen | None = None
        self.steps: list[dict] = []
        self.txs: list[dict] = []
        self.evidence: dict = {}

    # -- logging --------------------------------------------------------
    def step(self, title: str, detail: str = "", ok: bool = True) -> None:
        mark = "OK  " if ok else "FAIL"
        print(f"[{mark}] {title}" + (f" - {detail}" if detail else ""))
        self.steps.append({"title": title, "detail": detail, "ok": ok})

    def tx(self, label: str, receipt: dict, **extra) -> dict:
        entry = {
            "label": label,
            "txHash": receipt["transactionHash"].to_0x_hex(),
            "block": int(receipt["blockNumber"]),
            "gasUsed": int(receipt["gasUsed"]),
            "status": int(receipt["status"]),
        }
        entry.update(extra)
        self.txs.append(entry)
        self.step(label, f"tx {entry['txHash']} (gas {entry['gasUsed']})")
        return entry

    # -- infrastructure -------------------------------------------------
    def start_anvil(self) -> None:
        if self._rpc_alive():
            self.step("anvil", f"reusing fork on 127.0.0.1:{FORK_PORT}")
            return
        cmd = [
            str(ROOT / ".." / ".." / "bin" / "anvil"),
            "--fork-url",
            tab402.AEVUM_RPC,
            "--chain-id",
            str(FORK_CHAIN_ID),
            "--port",
            str(FORK_PORT),
            "--silent",
        ]
        if not Path(cmd[0]).exists():
            cmd[0] = "anvil"
        self.anvil = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(60):
            time.sleep(0.5)
            if self._rpc_alive():
                break
        else:
            raise RuntimeError("anvil fork did not start")
        self.step("anvil", f"Aevum forked as chain {FORK_CHAIN_ID} on 127.0.0.1:{FORK_PORT}")

    @staticmethod
    def _rpc_alive() -> bool:
        try:
            w3 = tab402.connect(f"http://127.0.0.1:{FORK_PORT}")
            return w3.eth.chain_id == FORK_CHAIN_ID
        except Exception:
            return False

    def start_server(self, env: dict) -> None:
        self.server = subprocess.Popen(
            [sys.executable, str(ROOT / "server" / "app.py")],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        for _ in range(60):
            time.sleep(0.5)
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/healthz", timeout=2) as r:
                    if r.status == 200:
                        self.step("merchant server", f"listening on http://127.0.0.1:{self.port}")
                        return
            except Exception:
                continue
        raise RuntimeError("merchant server did not start")

    # -- deploy and set up ---------------------------------------------
    def run(self) -> dict:
        try:
            self.start_anvil()
            self._run()
        finally:
            self._cleanup()
        return self.evidence

    def _run(self) -> None:
        rpc = f"http://127.0.0.1:{FORK_PORT}"
        w3 = tab402.connect(rpc)
        owner = Account.from_key(KEYS["owner"])
        agent_a = Account.from_key(KEYS["agentA"])
        agent_b = Account.from_key(KEYS["agentB"])
        merchant = Account.from_key(KEYS["merchant"])

        # Fund the owner with real tUSD8 by acting as a real holder inside the fork only.
        w3.provider.make_request("anvil_impersonateAccount", [FUNDER])
        w3.provider.make_request("anvil_setBalance", [FUNDER, hex(10**18)])
        token = w3.eth.contract(
            address=tab402.Web3.to_checksum_address(tab402.TUSD8),
            abi=[
                {
                    "name": "transfer",
                    "type": "function",
                    "stateMutability": "nonpayable",
                    "inputs": [{"name": "to", "type": "address"}, {"name": "amount", "type": "uint256"}],
                    "outputs": [{"name": "", "type": "bool"}],
                },
                {
                    "name": "approve",
                    "type": "function",
                    "stateMutability": "nonpayable",
                    "inputs": [{"name": "spender", "type": "address"}, {"name": "amount", "type": "uint256"}],
                    "outputs": [{"name": "", "type": "bool"}],
                },
                {
                    "name": "balanceOf",
                    "type": "function",
                    "stateMutability": "view",
                    "inputs": [{"name": "a", "type": "address"}],
                    "outputs": [{"name": "", "type": "uint256"}],
                },
            ],
        )
        owner_before = int(token.functions.balanceOf(owner.address).call())
        tx = token.functions.transfer(owner.address, 10_000_000).build_transaction(
            {
                "from": FUNDER,
                "nonce": w3.eth.get_transaction_count(FUNDER),
                "gas": 200_000,
                "gasPrice": w3.eth.gas_price,
                "chainId": w3.eth.chain_id,
            }
        )
        h = w3.eth.send_transaction(tx)
        rc = w3.eth.wait_for_transaction_receipt(h)
        w3.provider.make_request("anvil_stopImpersonatingAccount", [FUNDER])
        self.tx("fund owner with real tUSD8 on the fork", rc, funder=FUNDER, to=owner.address)
        funded = int(token.functions.balanceOf(owner.address).call()) - owner_before
        assert funded == 10_000_000, f"fork funding failed ({funded})"

        # Deploy the platform.
        factory = tab402.deploy(w3, owner, tab402.artifact("SpendTabFactory"), tab402.TUSD8)
        self.step("deploy SpendTabFactory", factory.address)
        rc = tab402.send(w3, owner, factory.functions.createTab(), gas=3_500_000)
        self.tx("create Tab (CREATE2)", rc, owner=owner.address)
        tab_addr = factory.functions.tabOf(owner.address).call()
        if int(tab_addr, 16) == 0:
            raise RuntimeError("factory did not register the tab")
        tab = w3.eth.contract(address=tab_addr, abi=tab402.artifact("SpendTab").abi)
        self.step("tab address", tab_addr)

        # Deposit and open the root session.
        rc = tab402.send(w3, owner, token.functions.approve(tab_addr, DEPOSIT), gas=100_000)
        self.tx("approve tUSD8", rc)
        rc = tab402.send(w3, owner, tab.functions.deposit(DEPOSIT), gas=200_000)
        self.tx(f"deposit {tab402.fmt(DEPOSIT)} tUSD8 into the tab", rc, amount=DEPOSIT)

        expiry = int(time.time()) + ROOT_POLICY["expiryDays"] * 86400
        policy = (
            ROOT_POLICY["perChargeCap"],
            ROOT_POLICY["windowCap"],
            ROOT_POLICY["totalCap"],
            ROOT_POLICY["epochLength"],
            expiry,
            ROOT_POLICY["allowDelegate"],
            _label("research-agent"),
        )
        rc = tab402.send(w3, owner, tab.functions.openSession(agent_a.address, 0, policy, [merchant.address]), gas=500_000)
        self.tx(
            "open root session for agent A",
            rc,
            sessionId=1,
            perChargeCap=ROOT_POLICY["perChargeCap"],
            windowCap=ROOT_POLICY["windowCap"],
            totalCap=ROOT_POLICY["totalCap"],
        )

        # Agent A delegates a narrower sub-session to agent B (agent-to-agent budget hand-off).
        child_policy = (
            CHILD_POLICY["perChargeCap"],
            CHILD_POLICY["windowCap"],
            CHILD_POLICY["totalCap"],
            CHILD_POLICY["epochLength"],
            int(time.time()) + CHILD_POLICY["expiryDays"] * 86400,
            CHILD_POLICY["allowDelegate"],
            _label("subcontractor-agent"),
        )
        rc = tab402.send(w3, agent_a, tab.functions.openSession(agent_b.address, 1, child_policy, [merchant.address]), gas=500_000)
        self.tx(
            "agent A delegates a sub-session to agent B",
            rc,
            sessionId=2,
            parent=1,
            perChargeCap=CHILD_POLICY["perChargeCap"],
        )

        deploy_block = int(rc["blockNumber"]) - 8

        env = os.environ.copy()
        env.update(
            {
                "RPC_URL": rpc,
                "CHAIN_ID": str(FORK_CHAIN_ID),
                "TAB_ADDRESS": tab_addr,
                "MERCHANT_KEY": KEYS["merchant"],
                "OWNER_KEY": KEYS["owner"],
                "AGENT_A_KEY": KEYS["agentA"],
                "AGENT_A_SESSION": "1",
                "AGENT_B_KEY": KEYS["agentB"],
                "AGENT_B_SESSION": "2",
                "DEMO_MODE": "1",
                "DEMO_ADMIN_TOKEN": self.admin_token,
                "PORT": str(self.port),
                "DEPLOY_BLOCK": str(max(0, deploy_block)),
                "NETWORK_NAME": f"qday-aevum-fork-{FORK_CHAIN_ID}",
            }
        )
        (ROOT / ".env.demo").write_text(
            "\n".join(f"{k}={v}" for k, v in sorted(env.items()) if k.isupper() and k not in os.environ) + "\n"
        )
        self.start_server(env)

        # ------------------------------------------------------------------
        # The agent workflow
        # ------------------------------------------------------------------
        self.evidence["setup"] = {
            "chainId": FORK_CHAIN_ID,
            "upstream": tab402.AEVUM_RPC,
            "tab": tab_addr,
            "owner": owner.address,
            "agentA": {"address": agent_a.address, "sessionId": 1},
            "agentB": {"address": agent_b.address, "sessionId": 2, "parent": 1},
            "merchant": merchant.address,
            "token": tab402.TUSD8,
            "deposit": DEPOSIT,
        }

        base = f"http://127.0.0.1:{self.port}"
        purchases: list[dict] = []

        # 1. an unpaid request must be refused with a 402 challenge
        status, headers, body = self._http(f"{base}/api/v1/market-signal")
        challenge = body.get("accepts", [{}])[0]
        ok = status == 402 and challenge.get("maxAmountRequired") == "250000"
        self.step(
            "unpaid request",
            f"HTTP {status}, price {tab402.fmt(int(challenge.get('maxAmountRequired', 0)))} tUSD8, payee {challenge.get('payTo')}",
            ok,
        )
        self.evidence["challenge"] = {"status": status, "terms": challenge}

        # 2. agent purchases through the x402 flow
        from agent.agent import Agent

        agentA = Agent("a", KEYS["agentA"], 1, rpc, tab_addr)
        agentB = Agent("b", KEYS["agentB"], 2, rpc, tab_addr)
        script = [
            ("A", agentA, "/api/v1/market-signal", True),
            ("A", agentA, "/api/v1/sentiment", True),
            ("A", agentA, "/api/v1/forecast", True),
            ("B", agentB, "/api/v1/sentiment", True),
            ("B", agentB, "/api/v1/market-signal", False),  # above agent B's per-charge cap
        ]
        for who, agent, resource, expect_ok in script:
            res = agent.buy(base, resource)
            purchases.append(
                {"agent": who, "resource": resource, "expectedOk": expect_ok, **res.as_dict()}
            )
            self.step(
                f"agent {who} buys {resource}",
                ("settled " + (res.payment or {}).get("txHash", "")[:20] + "…") if res.ok else f"refused: {res.reason}",
                res.ok == expect_ok,
            )
            if res.payment:
                self.txs.append(
                    {
                        "label": f"charge: agent {who} -> {resource}",
                        "txHash": res.payment["txHash"],
                        "block": res.payment["blockNumber"],
                        "amount": int(res.payment["amount"]),
                        "sessionId": res.payment["sessionId"],
                    }
                )

        # 3. replay: the same order id is never charged twice. Because the charge signature is
        #    public chain data, a bare replay does NOT unlock the paid body any more; the buyer (or
        #    its agent) proves it still holds the session key with a fresh X-PAYMENT-REFETCH.
        replay = self._manual_purchase(base, "/api/v1/market-signal", KEYS["agentA"], 1, tab_addr, rpc)
        if replay:
            bare, _h1, bare_body = self._http(f"{base}/api/v1/market-signal", payment=replay["header"])
            proof = tab402.sign_refetch(
                KEYS["agentA"], tab_addr, FORK_CHAIN_ID, 1,
                bytes.fromhex(str(json.loads(base64.b64decode(replay["header"]))["orderId"]).removeprefix("0x")),
            )
            again, _h2, body2 = self._http(
                f"{base}/api/v1/market-signal",
                payment=replay["header"],
                refetch=base64.b64encode(json.dumps(proof).encode()).decode(),
            )
        else:
            bare = again = None
            body2 = {}
        same_tx = bool(
            replay
            and replay.get("payment")
            and (body2 or {}).get("receipt")
            and (body2 or {})["receipt"].get("txHash") == replay["payment"].get("txHash")
        )
        self.step(
            "replay of a settled payment",
            f"first HTTP {replay['status'] if replay else '-'}; bare replay HTTP {bare} "
            f"(body locked); with a fresh signature HTTP {again} "
            f"({'same receipt, no second charge' if same_tx else 'NO RECEIPT MATCH'})",
            bool(replay) and replay["status"] == 200 and bare == 402 and again == 200 and same_tx,
        )
        purchases.append({"agent": "A", "resource": "/api/v1/market-signal", "replay": True,
                          "first": replay["status"] if replay else None, "bare": bare, "second": again})
        # 3b. the receipt store is only for the exact signature that paid: a forged copy is refused
        forged_status = None
        if replay and replay.get("header"):
            try:
                payload = json.loads(base64.b64decode(replay["header"]))
                sig = str(payload.get("signature", ""))
                payload["signature"] = sig[:-2] + ("00" if sig[-2:] != "00" else "01")
                forged = base64.b64encode(json.dumps(payload).encode()).decode()
                forged_status, _h3, _b3 = self._http(f"{base}/api/v1/market-signal", payment=forged)
            except Exception:
                forged_status = None
        self.step(
            "forged replay of a settled payment",
            f"same order id with a mangled signature -> HTTP {forged_status} (402 expected)",
            forged_status == 402,
        )

        if replay and replay.get("payment"):
            self.txs.append(
                {
                    "label": "charge: replay test (first settlement)",
                    "txHash": replay["payment"]["txHash"],
                    "block": replay["payment"]["blockNumber"],
                    "amount": int(replay["payment"]["amount"]),
                    "sessionId": replay["payment"]["sessionId"],
                }
            )

        # 4. window budget refusal: the next charge would cross the root window cap
        res = agentA.buy(base, "/api/v1/forecast")
        self.step("agent A buys forecast again (window budget)", f"refused: {res.reason}" if not res.ok else "SETTLED", not res.ok)
        purchases.append({"agent": "A", "resource": "/api/v1/forecast", "expectedOk": False, **res.as_dict()})

        # 5. instant revocation
        status, _h, body = self._post(f"{base}/demo/revoke", {"sessionId": 1})
        self.step("owner revokes the root session", f"HTTP {status} tx {body.get('txHash', '')[:20]}…", status == 200)
        self.txs.append({"label": "revoke root session", "txHash": body.get("txHash"), "status": body.get("status")})

        res = agentA.buy(base, "/api/v1/sentiment")
        self.step("agent A after revocation", f"refused: {res.reason}" if not res.ok else "SETTLED", not res.ok)
        purchases.append({"agent": "A", "resource": "/api/v1/sentiment", "expectedOk": False, **res.as_dict()})

        # 6. the owner can always take the unspent budget back
        tab_state = tab402.session(tab, 1)
        balance_before = int(tab.functions.balance().call())
        status, _h, body = self._post(f"{base}/demo/withdraw", {"amount": 1_000_000})
        balance_after = int(tab.functions.balance().call())
        self.step(
            "owner withdraws 1.00 tUSD8 of unspent budget",
            f"{tab402.fmt(balance_before)} -> {tab402.fmt(balance_after)} tUSD8",
            status == 200 and balance_before - balance_after == 1_000_000,
        )
        self.txs.append({"label": "withdraw unspent budget", "txHash": body.get("txHash"), "status": body.get("status")})

        # Collect the final on-chain picture.
        receipts = tab402.charged_events(tab, from_block=max(0, deploy_block))
        self.evidence.update(
            {
                "purchases": purchases,
                "sessions": [tab402.session(tab, i) for i in (1, 2)],
                "rootSpent": tab_state["totalSpent"],
                "tabBalance": int(tab.functions.balance().call()),
                "merchantBalance": int(token.functions.balanceOf(merchant.address).call()),
                "receipts": receipts,
                "txs": self.txs,
                "steps": self.steps,
                "serveUrl": base,
                "finishedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            }
        )

        out = ROOT / "evidence" / "demo-run.json"
        out.write_text(json.dumps(self.evidence, indent=2, ensure_ascii=False))
        self._write_markdown()
        print(f"\nevidence written to {out.relative_to(ROOT)} and evidence/DEMO_RUN.md")

    # -- helpers --------------------------------------------------------
    def _http(self, url: str, payment: str | None = None, refetch: str | None = None) -> tuple[int, dict, dict]:
        req = urllib.request.Request(url)
        if payment:
            req.add_header("X-PAYMENT", payment)
        if refetch:
            req.add_header("X-PAYMENT-REFETCH", refetch)
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                return resp.status, dict(resp.headers), json.loads(resp.read().decode() or "{}")
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode()
            try:
                return exc.code, dict(exc.headers), json.loads(raw or "{}")
            except json.JSONDecodeError:
                return exc.code, dict(exc.headers), {"raw": raw}

    def _post(self, url: str, payload: dict) -> tuple[int, dict, dict]:
        data = json.dumps(payload).encode()
        headers = {"content-type": "application/json"}
        token = os.environ.get("DEMO_ADMIN_TOKEN") or getattr(self, "admin_token", "")
        if token:
            headers["X-Demo-Token"] = token
        req = urllib.request.Request(url, data=data, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                return resp.status, dict(resp.headers), json.loads(resp.read().decode() or "{}")
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode()
            return exc.code, dict(exc.headers), json.loads(raw or "{}")

    def _manual_purchase(self, base: str, resource: str, key: str, session_id: int, tab_addr: str, rpc: str):
        """Build one payment by hand so the same header can be sent twice."""
        status, _h, body = self._http(base + resource)
        if status != 402:
            return None
        terms = body["accepts"][0]
        price = int(terms["maxAmountRequired"])
        w3 = tab402.connect(rpc)
        # echo the order id the merchant quoted, and commit the signature to this resource
        order_id = bytes.fromhex(str(terms["orderId"]).removeprefix("0x"))
        deadline = int(time.time()) + 240
        memo = tab402.resource_memo(resource)
        sig = tab402.sign_charge(key, tab_addr, w3.eth.chain_id, session_id, terms["payTo"], price, order_id, deadline, memo)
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
        status, headers, body = self._http(base + resource, payment=header)
        receipt = None
        raw = headers.get("X-PAYMENT-RESPONSE") or headers.get("x-payment-response")
        if raw:
            receipt = json.loads(base64.b64decode(raw))
        return {"status": status, "header": header, "payment": receipt, "body": body}

    def _write_markdown(self) -> None:
        e = self.evidence
        lines = [
            "# Tab402 - demo run on a fork of QDay Aevum",
            "",
            f"- upstream chain: `{e['setup']['upstream']}` (Aevum Testnet, 44005) forked as `{e['setup']['chainId']}`",
            f"- tab contract: `{e['setup']['tab']}`",
            f"- tUSD8: `{e['setup']['token']}`",
            f"- owner: `{e['setup']['owner']}`  agent A: `{e['setup']['agentA']['address']}` (session 1)"
            f"  agent B: `{e['setup']['agentB']['address']}` (session 2, delegated)",
            f"- merchant: `{e['setup']['merchant']}`",
            f"- deposit: {tab402.fmt(e['setup']['deposit'])} tUSD8, tab balance at the end: {tab402.fmt(e['tabBalance'])} tUSD8",
            "",
            "## Agent purchases",
            "",
            "| agent | resource | result | amount | reason / tx |",
            "|---|---|---|---|---|",
        ]
        for p in e["purchases"]:
            amount = (p.get("payment") or {}).get("amount")
            if p.get("replay"):
                outcome = "settled + replayed"  # the replay row is the *passing* idempotency check
            else:
                outcome = "settled" if p.get("ok") else "refused"
            detail = (p.get("payment") or {}).get("txHash") or p.get("reason") or (
                f"first {p.get('first')} / replay {p.get('second')}" if p.get("replay") else ""
            )
            lines.append(
                f"| {p['agent']} | `{p['resource']}` | {outcome} | {tab402.fmt(int(amount)) if amount else '-'} | {detail} |"
            )
        lines += ["", "## Sessions", ""]
        for s in e["sessions"]:
            lines.append(
                f"- session {s['id']} (key `{s['key']}`): per-charge {tab402.fmt(s['perChargeCap'])}, "
                f"window {tab402.fmt(s['windowSpent'])}/{tab402.fmt(s['windowCap'])}, "
                f"lifetime {tab402.fmt(s['totalSpent'])}/{tab402.fmt(s['totalCap'])}, active={s['active']}"
            )
        lines += ["", "## Charges recorded on chain", ""]
        for r in e["receipts"]:
            lines.append(
                f"- session {r['sessionId']}: {tab402.fmt(r['amount'])} tUSD8 -> `{r['payee']}` "
                f"order `{r['orderId'][:18]}…` tx `{r['txHash']}`"
            )
        lines += ["", "## Transactions", ""]
        for t in e["txs"]:
            if t.get("txHash"):
                lines.append(f"- {t['label']}: `{t['txHash']}`")
        (ROOT / "evidence" / "DEMO_RUN.md").write_text("\n".join(lines) + "\n")

    def _cleanup(self) -> None:
        if self.server and not self.keep:
            self.server.terminate()
            self.server.wait(timeout=10)
        if self.anvil and not self.keep:
            self.anvil.terminate()
            self.anvil.wait(timeout=10)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8402)
    ap.add_argument("--keep", action="store_true", help="leave anvil and the server running")
    args = ap.parse_args()
    demo = Demo(args.port, args.keep)
    evidence = demo.run()
    failed = [s for s in evidence.get("steps", []) if not s["ok"]]
    print(f"\n{len(evidence.get('steps', []))} steps, {len(failed)} unexpected")
    if args.keep:
        print("anvil and the merchant server are still running; Ctrl-C to stop them later")
        try:
            while True:
                time.sleep(3600)
        except KeyboardInterrupt:
            demo._cleanup()
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
