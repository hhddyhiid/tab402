#!/usr/bin/env python3
"""Deploy Tab402 v3 — the on-chain price list — to QDay Aevum and prove it with real tUSD8.

v3 adds one thing to `SpendTab` that the earlier deployment could only *describe*: the merchant
publishes a menu on chain (`setPrice(payee, resource, amount)`), the owner turns enforcement on
(`setPriceListEnforced(true)`), and from then on `charge` settles only if the signature's `memo` is a
resource on that payee's menu and the amount is **exactly** the published price. A merchant can no
longer quote one price and settle another, and a payment cannot be moved to a different resource at
the same price. `quote(session, payee, amount, resource)` returns the refusal code, the split and the
published price, so a buyer can check chain state before signing.

    python3 ops/deploy_v3.py            # deploy, publish the menu, prove it
    python3 ops/deploy_v3.py --run-only # reuse secrets/testnet-state.json (v3)

Writes `secrets/testnet-state.json` (the deployment the site reads) and
`evidence/v3-run.json` + `evidence/V3_RUN.md`.
"""

from __future__ import annotations

import argparse
import json
import re
import secrets as pysecrets
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eth_account import Account  # noqa: E402
from lib import tab402  # noqa: E402
from lib.tab402 import Web3  # noqa: E402

SECRETS = ROOT / "secrets"
STATE_FILE = SECRETS / "testnet-state.json"
KEYS_FILE = SECRETS / "testnet-keys.json"
EVIDENCE = ROOT / "evidence"

RPC = tab402.AEVUM_RPC
FEE_BPS = 300
DEPOSIT = int(__import__("os").environ.get("TAB402_DEPOSIT", "2600000"))
KEEP_ON_MERCHANT = 80_000

ROOT_POLICY = dict(perChargeCap=500_000, windowCap=1_500_000, totalCap=5_000_000, epochLength=3600, expiryDays=30)
CHILD_POLICY = dict(perChargeCap=200_000, windowCap=600_000, totalCap=1_200_000, epochLength=3600, expiryDays=28)

# The merchant's catalogue: the same numbers server/app.py serves and the prices it publishes.
MENU = {
    "/api/v1/market-signal": 250_000,
    "/api/v1/sentiment": 200_000,
    "/api/v1/forecast": 350_000,
    "/shop/quote": 1_000,
    "/shop/signal": 1_000,
}

TOKEN_ABI = [
    {"name": "approve", "type": "function", "stateMutability": "nonpayable",
     "inputs": [{"name": "spender", "type": "address"}, {"name": "amount", "type": "uint256"}],
     "outputs": [{"name": "", "type": "bool"}]},
    {"name": "transfer", "type": "function", "stateMutability": "nonpayable",
     "inputs": [{"name": "to", "type": "address"}, {"name": "amount", "type": "uint256"}],
     "outputs": [{"name": "", "type": "bool"}]},
    {"name": "balanceOf", "type": "function", "stateMutability": "view",
     "inputs": [{"name": "a", "type": "address"}], "outputs": [{"name": "", "type": "uint256"}]},
]


def _label(text: str) -> bytes:
    return text.encode("ascii", "replace")[:32].ljust(32, b"\x00")


def owner_key() -> str:
    text = (SECRETS / "deployer.txt").read_text()
    m = re.search(r"Private key:\s*(0x[0-9a-fA-F]{64})", text)
    if not m:
        raise SystemExit("no private key in secrets/deployer.txt")
    return m.group(1)


def send_allow_revert(w3, acct, fn, gas: int = 900_000) -> dict:
    """Send a call that is *expected* to revert, and return its mined receipt (status 0)."""
    tx = fn.build_transaction({
        "from": acct.address,
        "nonce": w3.eth.get_transaction_count(acct.address, "pending"),
        "gas": gas,
        "gasPrice": w3.eth.gas_price,
        "chainId": w3.eth.chain_id,
    })
    signed = acct.sign_transaction(tx)
    h = w3.eth.send_raw_transaction(signed.raw_transaction)
    return w3.eth.wait_for_transaction_receipt(h)


class V3:
    def __init__(self, run_only: bool) -> None:
        self.w3 = tab402.connect(RPC)
        self.owner = Account.from_key(owner_key())
        self.keys = json.loads(KEYS_FILE.read_text())
        self.merchant = Account.from_key(self.keys["merchant"])
        self.fee_collector = Account.from_key(self.keys["feeCollector"])
        self.agent_a = Account.from_key(self.keys["agentA"])
        self.agent_b = Account.from_key(self.keys["agentB"])
        self.token = self.w3.eth.contract(address=Web3.to_checksum_address(tab402.TUSD8), abi=TOKEN_ABI)
        self.txs: list[dict] = []
        self.run_only = run_only
        self.state: dict = {}

    # -- bookkeeping ----------------------------------------------------

    def tx(self, label: str, rc: dict, **extra) -> dict:
        h = rc["transactionHash"].to_0x_hex() if hasattr(rc["transactionHash"], "to_0x_hex") else rc["transactionHash"]
        row = {
            "label": label,
            "tx": h,
            "block": int(rc["blockNumber"]),
            "status": int(rc["status"]),
            "gasUsed": int(rc["gasUsed"]),
            "explorer": tab402.explorer_tx(h),
            **extra,
        }
        self.txs.append(row)
        mark = "ok " if row["status"] == 1 else "REFUSED"
        print(f"  {mark:8} {label:70} {h}")
        return row

    def balance(self) -> dict:
        return {
            "tab": int(self.token.functions.balanceOf(self.state["tab"]).call()),
            "merchant": int(self.token.functions.balanceOf(self.merchant.address).call()),
            "feeCollector": int(self.token.functions.balanceOf(self.fee_collector.address).call()),
        }

    # -- steps ----------------------------------------------------------

    def recycle(self) -> None:
        """Move the test funds already on the chain onto the owner, so a clean v3 needs no faucet."""
        if not STATE_FILE.exists():
            return
        try:
            previous = json.loads(STATE_FILE.read_text())
        except json.JSONDecodeError:
            return
        if not previous.get("tab") or previous.get("version") == 3:
            return
        old = self.w3.eth.contract(address=Web3.to_checksum_address(previous["tab"]), abi=tab402.artifact("SpendTab").abi)
        held = int(old.functions.balance().call())
        # Leave the v2 tab enough to stay a working deployment; take the rest as the v3 float.
        take = min(held, 1_000_000)
        if take:
            rc = tab402.send(self.w3, self.owner, old.functions.withdraw(take), gas=200_000)
            self.tx(f"withdraw {tab402.fmt(take)} tUSD8 from the v2 tab", rc, amount=take)
        spare = int(self.token.functions.balanceOf(self.merchant.address).call())
        if spare > KEEP_ON_MERCHANT:
            rc = tab402.send(self.w3, self.merchant, self.token.functions.transfer(self.owner.address, spare - KEEP_ON_MERCHANT), gas=120_000)
            self.tx(f"pull {tab402.fmt(spare - KEEP_ON_MERCHANT)} tUSD8 of v2 merchant earnings back", rc)

    def deploy(self) -> None:
        print(f"owner {self.owner.address}  tQDAY {self.w3.eth.get_balance(self.owner.address) / 1e18:.4f}"
              f"  tUSD8 {tab402.fmt(self.token.functions.balanceOf(self.owner.address).call())}")
        if not self.run_only:
            self.recycle()

        registry = tab402.deploy(self.w3, self.owner, tab402.artifact("PayeeRegistry"), self.owner.address)
        self.tx("deploy PayeeRegistry", registry.deployment, address=registry.address)
        rc = tab402.send(
            self.w3, self.owner,
            registry.functions.setPayee(self.merchant.address, True, Web3.keccak(text="merchant:tab402.market-data")),
            gas=120_000,
        )
        self.tx("register the merchant as a payee", rc, registry=registry.address, payee=self.merchant.address)

        factory = tab402.deploy(self.w3, self.owner, tab402.artifact("SpendTabFactory"), tab402.TUSD8)
        self.tx("deploy SpendTabFactory (CREATE2 wrapper around the v3 SpendTab)", factory.deployment, address=factory.address)
        rc = tab402.send(self.w3, self.owner, factory.functions.createTab(), gas=3_500_000)
        self.tx("create the owner's tab (CREATE2)", rc, factory=factory.address)
        tab_addr = factory.functions.tabOf(self.owner.address).call()
        tab = self.w3.eth.contract(address=tab_addr, abi=tab402.artifact("SpendTab").abi)

        rc = tab402.send(self.w3, self.owner, tab.functions.setFacilitator(FEE_BPS, self.fee_collector.address), gas=120_000)
        self.tx(f"set a {FEE_BPS / 100:.0f}% facilitator fee", rc, feeBps=FEE_BPS, facilitator=self.fee_collector.address)
        rc = tab402.send(self.w3, self.owner, tab.functions.setPayeeRegistry(registry.address), gas=120_000)
        self.tx("point the tab at the payee registry", rc, registry=registry.address)

        # The menu. The merchant publishes each price itself; the owner only turns enforcement on.
        for path, price in MENU.items():
            rc = tab402.send(
                self.w3, self.merchant,
                tab.functions.setPrice(self.merchant.address, tab402.resource_memo(path), price, True),
                gas=150_000,
            )
            self.tx(f"merchant publishes {path} at {tab402.fmt(price)} tUSD8", rc, resource=path, price=price)
        rc = tab402.send(self.w3, self.owner, tab.functions.setPriceListEnforced(True), gas=90_000)
        self.tx("owner enforces the on-chain menu", rc, enforced=True)

        # Funds: the owner deposits what the recycle put back plus what the merchant earned.
        held = int(self.token.functions.balanceOf(self.owner.address).call())
        amount = min(held, DEPOSIT)
        if amount < 300_000:
            raise SystemExit(f"owner holds only {tab402.fmt(held)} tUSD8 — top up before deploying")
        rc = tab402.send(self.w3, self.owner, self.token.functions.approve(tab_addr, amount), gas=120_000)
        self.tx(f"approve {tab402.fmt(amount)} tUSD8", rc)
        rc = tab402.send(self.w3, self.owner, tab.functions.deposit(amount), gas=200_000)
        self.tx(f"deposit {tab402.fmt(amount)} tUSD8 into the v3 tab", rc, amount=amount)

        if self.w3.eth.get_balance(self.agent_a.address) < 20_000_000_000_000_000:
            rc = tab402.send_native(self.w3, self.owner, self.agent_a.address, 30_000_000_000_000_000)
            self.tx("fund agent A with gas for session administration", rc)

        root_policy = (
            ROOT_POLICY["perChargeCap"], ROOT_POLICY["windowCap"], ROOT_POLICY["totalCap"],
            ROOT_POLICY["epochLength"],
            int(time.time()) + ROOT_POLICY["expiryDays"] * 86400,
            True, _label("research-agent"),
        )
        rc = tab402.send(
            self.w3, self.owner,
            tab.functions.openSession(self.agent_a.address, 0, root_policy, [self.merchant.address]),
            gas=600_000,
        )
        root_id = int(tab.functions.lastSessionId().call())
        self.tx("open root session for agent A (30 days, merchant allowlisted)", rc, sessionId=root_id, policy=ROOT_POLICY)

        child_policy = (
            CHILD_POLICY["perChargeCap"], CHILD_POLICY["windowCap"], CHILD_POLICY["totalCap"],
            CHILD_POLICY["epochLength"],
            int(time.time()) + CHILD_POLICY["expiryDays"] * 86400,
            False, _label("subcontractor-agent"),
        )
        rc = tab402.send(
            self.w3, self.agent_a,
            tab.functions.openSession(self.agent_b.address, root_id, child_policy, [self.merchant.address]),
            gas=600_000,
        )
        child_id = int(tab.functions.lastSessionId().call())
        self.tx("agent A delegates a sub-session to agent B (28 days)", rc, sessionId=child_id, parent=root_id)

        self.state = {
            "version": 3,
            "chainId": self.w3.eth.chain_id,
            "rpc": RPC,
            "factory": factory.address,
            "tab": tab_addr,
            "registry": registry.address,
            "token": tab402.TUSD8,
            "owner": self.owner.address,
            "merchant": self.merchant.address,
            "feeCollector": self.fee_collector.address,
            "feeBps": FEE_BPS,
            "agentA": {"address": self.agent_a.address, "sessionId": root_id},
            "agentB": {"address": self.agent_b.address, "sessionId": child_id, "parent": root_id},
            "deposit": amount,
            "deployBlock": int(rc["blockNumber"]),
            "deployedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "menu": MENU,
            "priceListEnforced": True,
        }
        STATE_FILE.write_text(json.dumps(self.state, indent=2))
        (SECRETS / "testnet-state-v3.json").write_text(json.dumps(self.state, indent=2))
        (ROOT / ".env.testnet").write_text("\n".join(
            f"{k}={v}" for k, v in {
                "RPC_URL": RPC,
                "CHAIN_ID": str(self.state["chainId"]),
                "TAB_ADDRESS": tab_addr,
                "FACTORY_ADDRESS": factory.address,
                "MERCHANT_KEY": self.keys["merchant"],
                "AGENT_A_KEY": self.keys["agentA"],
                "AGENT_A_SESSION": str(root_id),
                "AGENT_B_KEY": self.keys["agentB"],
                "AGENT_B_SESSION": str(child_id),
                "DEMO_MODE": "1",
                "PORT": "8402",
                "DEPLOY_BLOCK": str(max(0, int(self.state["deployBlock"]) - 1)),
                "NETWORK_NAME": f"qday-aevum-{self.state['chainId']}",
            }.items()
        ) + "\n")
        (ROOT / ".env.testnet").chmod(0o600)

    # -- the proof ------------------------------------------------------

    def load_existing(self) -> None:
        state = json.loads(STATE_FILE.read_text())
        if state.get("version") != 3:
            raise SystemExit("secrets/testnet-state.json is not a v3 deployment; run without --run-only")
        self.state = state
        self.tab = self.w3.eth.contract(address=Web3.to_checksum_address(state["tab"]), abi=tab402.artifact("SpendTab").abi)

    def buy(self, key, session_id: int, path: str, amount: int, tag: str, refuse: bool = False) -> dict:
        order = Web3.keccak(text=f"{tag}:{pysecrets.token_hex(8)}")
        deadline = int(time.time()) + 600
        memo = tab402.resource_memo(path)
        sig = tab402.sign_charge(key.key.to_0x_hex(), self.state["tab"], self.state["chainId"], session_id,
                                 self.merchant.address, amount, order, deadline, memo)
        fn = self.tab.functions.charge(session_id, self.merchant.address, amount, order, deadline, memo, sig)
        if refuse:
            rc = send_allow_revert(self.w3, self.merchant, fn)
        else:
            rc = tab402.send(self.w3, self.merchant, fn, gas=500_000)
        return self.tx(
            f"session #{session_id} {'tries' if refuse else 'buys'} {path} at {tab402.fmt(amount)}",
            rc, resource=path, amount=amount, sessionId=session_id, orderId="0x" + order.hex(),
            tag=tag, refused=bool(refuse) or int(rc["status"]) == 0,
        )

    def open_judging_pair(self) -> dict:
        """Open the root/child pair the judging window will use, after the proof has revoked its own.

        The proof revokes the root on purpose (one switch cuts the tree), which also kills the child
        underneath it, so the deployment ends every run with a fresh, live pair and the state file
        names those ids.
        """
        tab = self.tab
        root_policy = (
            ROOT_POLICY["perChargeCap"], ROOT_POLICY["windowCap"], ROOT_POLICY["totalCap"],
            ROOT_POLICY["epochLength"], int(time.time()) + ROOT_POLICY["expiryDays"] * 86400,
            True, _label("research-agent"),
        )
        rc = tab402.send(
            self.w3, self.owner,
            tab.functions.openSession(self.agent_a.address, 0, root_policy, [self.merchant.address]),
            gas=600_000,
        )
        root_id = int(tab.functions.lastSessionId().call())
        self.tx("open the judging root session for agent A (30 days)", rc, sessionId=root_id)
        child_policy = (
            CHILD_POLICY["perChargeCap"], CHILD_POLICY["windowCap"], CHILD_POLICY["totalCap"],
            CHILD_POLICY["epochLength"], int(time.time()) + CHILD_POLICY["expiryDays"] * 86400,
            False, _label("subcontractor-agent"),
        )
        rc = tab402.send(
            self.w3, self.agent_a,
            tab.functions.openSession(self.agent_b.address, root_id, child_policy, [self.merchant.address]),
            gas=600_000,
        )
        child_id = int(tab.functions.lastSessionId().call())
        self.tx("agent A delegates the judging sub-session to agent B (28 days)", rc,
                sessionId=child_id, parent=root_id)
        self.state["agentA"]["sessionId"] = root_id
        self.state["agentB"].update({"sessionId": child_id, "parent": root_id})
        self.state["judgingSessions"] = {"root": root_id, "child": child_id,
                                         "openedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
        for path in ("testnet-state.json", "testnet-state-v3.json"):
            (SECRETS / path).write_text(json.dumps(self.state, indent=2))
        env = ROOT / ".env.testnet"
        lines = []
        for line in env.read_text().splitlines():
            if line.startswith("AGENT_A_SESSION="):
                lines.append(f"AGENT_A_SESSION={root_id}")
            elif line.startswith("AGENT_B_SESSION="):
                lines.append(f"AGENT_B_SESSION={child_id}")
            else:
                lines.append(line)
        env.write_text("\n".join(lines) + "\n")
        return {"root": root_id, "child": child_id}

    def open_sibling_demo(self) -> dict:
        """A parent with two sub-agents that share its budget: the tree claim, spent for real.

        Both children settle at published prices until only 0.05 of the parent's 0.50 is left, then a
        third 0.20 charge — inside the paying child's own caps — is refused by the *parent*. That
        refusal is a status-0 transaction, and the lab asks the same question live.
        """
        tab = self.tab
        parent_policy = (500_000, 500_000, 500_000, ROOT_POLICY["epochLength"],
                         int(time.time()) + 25 * 86400, True, _label("team-lead"))
        rc = tab402.send(self.w3, self.owner,
                         tab.functions.openSession(self.agent_a.address, 0, parent_policy, [self.merchant.address]),
                         gas=600_000)
        parent = int(tab.functions.lastSessionId().call())
        self.tx("open a 0.50 team-lead session (for the tree proof)", rc, sessionId=parent)
        kids = {}
        for name, key, label in (("a", self.agent_a, "worker-a"), ("b", self.agent_b, "worker-b")):
            child_policy = (500_000, 500_000, 500_000, ROOT_POLICY["epochLength"],
                            int(time.time()) + 24 * 86400, False, _label(label))
            rc = tab402.send(self.w3, self.agent_a,
                             tab.functions.openSession(key.address, parent, child_policy, [self.merchant.address]),
                             gas=600_000)
            kids[name] = int(tab.functions.lastSessionId().call())
            self.tx(f"the team lead hires {label}", rc, sessionId=kids[name], parent=parent)
        self.buy(self.agent_a, kids["a"], "/api/v1/sentiment", MENU["/api/v1/sentiment"], "kid-a-buys")
        self.buy(self.agent_b, kids["b"], "/api/v1/market-signal", MENU["/api/v1/market-signal"], "kid-b-buys")
        blocked = self.buy(self.agent_b, kids["b"], "/api/v1/sentiment", MENU["/api/v1/sentiment"],
                           "kid-b-overdraws", refuse=True)
        self.state["siblingDemo"] = {"parent": parent, "kids": kids,
                                     "refusalTx": blocked["tx"], "refusalSession": kids["b"],
                                     "refusalAmount": MENU["/api/v1/sentiment"]}
        for path in ("testnet-state.json", "testnet-state-v3.json"):
            (SECRETS / path).write_text(json.dumps(self.state, indent=2))
        return self.state["siblingDemo"]

    def open_refusal_demo(self) -> dict:
        """Two more mined refusals the lab cites: an unregistered payee and an unissued session."""
        tab = self.tab
        root = int(self.state["agentA"]["sessionId"])
        out = {}
        order = Web3.keccak(text="demo:unregistered:" + pysecrets.token_hex(4))
        deadline = int(time.time()) + 600
        memo = tab402.resource_memo("/api/v1/sentiment")
        sig = tab402.sign_charge(self.agent_a.key.to_0x_hex(), self.state["tab"], self.state["chainId"], root,
                                 "0x000000000000000000000000000000000000dEaD", MENU["/api/v1/sentiment"],
                                 order, deadline, memo)
        rc = send_allow_revert(self.w3, self.merchant, tab.functions.charge(
            root, "0x000000000000000000000000000000000000dEaD", MENU["/api/v1/sentiment"], order, deadline, memo, sig))
        out["unregisteredPayee"] = self.tx("a charge to an address the registry does not know", rc)["tx"]

        order = Web3.keccak(text="demo:unknown-session:" + pysecrets.token_hex(4))
        sig = tab402.sign_charge(self.agent_a.key.to_0x_hex(), self.state["tab"], self.state["chainId"], 65535,
                                 self.merchant.address, MENU["/api/v1/sentiment"], order, deadline, memo)
        rc = send_allow_revert(self.w3, self.merchant, tab.functions.charge(
            65535, self.merchant.address, MENU["/api/v1/sentiment"], order, deadline, memo, sig))
        out["unknownSession"] = self.tx("a charge for a session id this tab never issued", rc)["tx"]
        self.state["refusalDemo"] = out
        for path in ("testnet-state.json", "testnet-state-v3.json"):
            (SECRETS / path).write_text(json.dumps(self.state, indent=2))
        return out

    def open_revoked_demo(self) -> dict:
        """One short chain to *revoke*: a sub-session with a full budget whose parent is cut off.

        The lab can then ask "a sub-agent whose ancestor was revoked spends its own budget" and get
        the ancestor's refusal (code 1) instead of one of the child's own caps. Nothing on this pair
        ever settles, so it costs only the three transactions.
        """
        tab = self.tab
        policy = (200_000, 200_000, 200_000, ROOT_POLICY["epochLength"],
                  int(time.time()) + 20 * 86400, True, _label("revoked-demo"))
        rc = tab402.send(self.w3, self.owner,
                         tab.functions.openSession(self.agent_a.address, 0, policy, [self.merchant.address]),
                         gas=600_000)
        root_id = int(tab.functions.lastSessionId().call())
        self.tx("open a short-lived demo root (for the revocation proof)", rc, sessionId=root_id)
        child = (200_000, 200_000, 200_000, ROOT_POLICY["epochLength"],
                 int(time.time()) + 19 * 86400, False, _label("revoked-demo-child"))
        rc = tab402.send(self.w3, self.agent_a,
                         tab.functions.openSession(self.agent_b.address, root_id, child, [self.merchant.address]),
                         gas=600_000)
        child_id = int(tab.functions.lastSessionId().call())
        self.tx("its sub-session, opened with its full budget untouched", rc, sessionId=child_id, parent=root_id)
        rc = tab402.send(self.w3, self.owner, tab.functions.revokeSession(root_id), gas=90_000)
        self.tx("revoke only the parent", rc, sessionId=root_id)
        self.state["revokedDemo"] = {"root": root_id, "child": child_id}
        for path in ("testnet-state.json", "testnet-state-v3.json"):
            (SECRETS / path).write_text(json.dumps(self.state, indent=2))
        return {"root": root_id, "child": child_id}

    def prove(self) -> dict:
        self.load_existing()
        tab = self.tab
        root = int(self.state["agentA"]["sessionId"])
        child = int(self.state["agentB"]["sessionId"])
        before = self.balance()
        purchases: list[dict] = []
        refusals: list[dict] = []

        # 1. The menu, read back from chain.
        menu = {path: tab402.price_of(tab, self.merchant.address, path) for path in MENU}
        quote = tab402.quote(tab, root, self.merchant.address, MENU["/api/v1/market-signal"], "/api/v1/market-signal")
        wrong = tab402.quote(tab, root, self.merchant.address, MENU["/api/v1/market-signal"] + 1, "/api/v1/market-signal")
        unpriced = tab402.quote(tab, root, self.merchant.address, 100_000, "/api/v1/not-on-the-menu")

        # 2. Three real purchases at the published price, one of them from the delegated agent.
        purchases.append(self.buy(self.agent_a, root, "/api/v1/market-signal", MENU["/api/v1/market-signal"], "a-signal"))
        purchases.append(self.buy(self.agent_a, root, "/api/v1/sentiment", MENU["/api/v1/sentiment"], "a-sentiment"))
        purchases.append(self.buy(self.agent_a, root, "/api/v1/forecast", MENU["/api/v1/forecast"], "a-forecast"))
        purchases.append(self.buy(self.agent_b, child, "/api/v1/sentiment", MENU["/api/v1/sentiment"], "b-sentiment"))
        purchases.append(self.buy(self.agent_a, root, "/shop/quote", MENU["/shop/quote"], "a-shop"))

        # 3. Refusals mined as status-0 transactions, each a different guard.
        refusals.append(self.buy(self.agent_a, root, "/api/v1/market-signal",
                                 MENU["/api/v1/market-signal"] + 50_000, "a-overpay", refuse=True))
        refusals.append(self.buy(self.agent_a, root, "/api/v1/not-on-the-menu", 100_000, "a-unpriced", refuse=True))
        refusals.append(self.buy(self.agent_b, child, "/api/v1/market-signal",
                                 MENU["/api/v1/market-signal"] + 100_000, "b-overpay", refuse=True))

        # 4. The owner's brake: narrow the child's per-charge cap, then the same amount is refused.
        rc = tab402.send(self.w3, self.owner,
                         tab.functions.tightenSession(child, 50_000, 200_000, 400_000,
                                                      int(time.time()) + 20 * 86400), gas=120_000)
        self.tx("owner tightens the child session to a 0.05 per-charge cap", rc, sessionId=child)
        refusals.append(self.buy(self.agent_b, child, "/api/v1/sentiment",
                                 MENU["/api/v1/sentiment"], "b-after-tighten", refuse=True))

        # 5. One switch cuts the tree: revoke the root, the child cannot spend either.
        rc = tab402.send(self.w3, self.owner, tab.functions.revokeSession(root), gas=90_000)
        self.tx("owner revokes the root session", rc, sessionId=root)
        refusals.append(self.buy(self.agent_b, child, "/api/v1/sentiment", MENU["/api/v1/sentiment"], "b-after-revoke", refuse=True))

        after = self.balance()
        receipts = [tab402.receipt(tab, int(p["sessionId"]), bytes.fromhex(p["orderId"][2:])) for p in purchases]
        fees = sum(r["fee"] for r in receipts)
        gross = sum(r["amount"] for r in receipts)

        evidence = {
            "generatedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "deployment": self.state,
            "menuOnChain": menu,
            "quoteForThePublishedPrice": quote,
            "quoteForOneWeiMore": wrong,
            "quoteForAnUnlistedResource": unpriced,
            "purchases": purchases,
            "refusals": refusals,
            "receipts": receipts,
            "flows": {
                "gross": gross,
                "fee": fees,
                "merchantNet": gross - fees,
                "featuredSession": {"root": root, "child": child},
            },
            "balances": {"before": before, "after": after},
            "allTransactions": self.txs,
        }
        evidence["judgingSessions"] = self.open_judging_pair()
        evidence["revokedDemo"] = self.open_revoked_demo()
        evidence["siblingDemo"] = self.open_sibling_demo()
        evidence["refusalDemo"] = self.open_refusal_demo()
        EVIDENCE.mkdir(exist_ok=True)
        (EVIDENCE / "v3-run.json").write_text(json.dumps(evidence, indent=2))
        (EVIDENCE / "V3_RUN.md").write_text(self.markdown(evidence))
        return evidence

    def markdown(self, e: dict) -> str:
        d = e["deployment"]
        lines = [
            "# Tab402 v3 — the on-chain menu, proved on chain 44005",
            "",
            f"Generated {e['generatedAt']} by `ops/deploy_v3.py`. Every hash below is a mined QDay Aevum",
            "transaction; every figure is read back from chain 44005.",
            "",
            "| item | address |",
            "|---|---|",
            f"| `SpendTabFactory` | `{d['factory']}` |",
            f"| `SpendTab` (v3) | `{d['tab']}` |",
            f"| `PayeeRegistry` | `{d['registry']}` |",
            f"| merchant (publisher of the menu) | `{d['merchant']}` |",
            f"| facilitator (3%) | `{d['feeCollector']}` |",
            f"| agent A (root session #{d['agentA']['sessionId']}) | `{d['agentA']['address']}` |",
            f"| agent B (child session #{d['agentB']['sessionId']}) | `{d['agentB']['address']}` |",
            "",
            "## The menu, as the contract holds it",
            "",
            "| resource | price (tUSD8) | active | set at |",
            "|---|---:|---|---|",
        ]
        for path, row in e["menuOnChain"].items():
            lines.append(f"| `{path}` | {tab402.fmt(row['amount'])} | {row['active']} | {row['updatedAt']} |")
        lines += [
            "",
            f"Enforcement on the tab: **{d['priceListEnforced']}**. A charge settles only when its `memo`",
            "is one of these keys and its amount equals that price.",
            "",
            "## Quotes (free `eth_call`, nothing signed)",
            "",
            "| asked | code | published |",
            "|---|---:|---:|",
            f"| market-signal at its published price | {e['quoteForThePublishedPrice']['code']} | {tab402.fmt(e['quoteForThePublishedPrice']['published'])} |",
            f"| market-signal at published + 0.000001 | {e['quoteForOneWeiMore']['code']} | {tab402.fmt(e['quoteForOneWeiMore']['published'])} |",
            f"| an unlisted resource at 0.100000 | {e['quoteForAnUnlistedResource']['code']} | – |",
            "",
            "## Settled purchases",
            "",
            "| session | resource | gross | tx |",
            "|---|---|---:|---|",
        ]
        for p in e["purchases"]:
            lines.append(f"| #{p['sessionId']} | `{p['resource']}` | {tab402.fmt(p['amount'])} | [{p['tx'][:12]}…]({p['explorer']}) |")
        lines += [
            "",
            f"Four settlements moved **{tab402.fmt(e['flows']['gross'])} tUSD8** gross — "
            f"{tab402.fmt(e['flows']['merchantNet'])} to the merchant and {tab402.fmt(e['flows']['fee'])} to the facilitator.",
            "",
            "## Refusals, mined (status 0)",
            "",
            "| what was attempted | contract says | tx |",
            "|---|---|---|",
        ]
        labels = {
            "a-overpay": "pay 0.30 for a resource published at 0.25",
            "a-unpriced": "pay for a resource with no menu entry",
            "b-overpay": "the sub-agent offers 0.35 for a 0.25 resource",
            "b-after-tighten": "the sub-agent pays 0.20 after its cap was cut to 0.05",
            "b-after-revoke": "the sub-agent pays after the root was revoked",
        }
        for r in e["refusals"]:
            lines.append(f"| {labels.get(r.get('tag'), r['label'])} | status {r['status']} | [{r['tx'][:12]}…]({r['explorer']}) |")
        lines += [
            "",
            "The transaction calldata carries the signature, so the refusal is the contract's own",
            "`PriceMismatch` / `ResourceNotPriced` / `PerChargeCapExceeded` / `SessionInactive`, not a",
            "merchant telling you no. `GET /api/verify?tx=…` decodes any of them.",
            "",
            "## Balances",
            "",
            "| | before | after |",
            "|---|---:|---:|",
            f"| tab | {tab402.fmt(e['balances']['before']['tab'])} | {tab402.fmt(e['balances']['after']['tab'])} |",
            f"| merchant | {tab402.fmt(e['balances']['before']['merchant'])} | {tab402.fmt(e['balances']['after']['merchant'])} |",
            f"| fee collector | {tab402.fmt(e['balances']['before']['feeCollector'])} | {tab402.fmt(e['balances']['after']['feeCollector'])} |",
            "",
        ]
        return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run-only", action="store_true", help="reuse the v3 deployment in secrets/testnet-state.json")
    args = ap.parse_args()
    v = V3(args.run_only)
    if not args.run_only:
        v.deploy()
    e = v.prove()
    print("\n" + tab402.__name__)
    print(json.dumps({k: e[k] for k in ("balances", "flows")}, indent=2))
    print(f"evidence: {(EVIDENCE / 'V3_RUN.md').relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
