#!/usr/bin/env python3
"""Tab402 - adversarial proof run on QDay Aevum testnet (chain 44005).

The main run proves the happy path and the polite refusals (the agent checks first and does not
sign). This run proves the part a judge cannot take on trust: **the contract refuses even when
the client does not cooperate.** A "rogue" agent signs charges that break its mandate and the
merchant relays them straight to `SpendTab.charge`, so every refusal is a mined transaction with
a reverted status and a named error, not a server-side check.

Scenarios, all on the same deployed tab as the main run:

1. root session with a **payee allowlist** (the main run opened it open - this one is scoped)
2. agent A delegates a narrower child to agent B, and B pays a real invoice (both levels debit)
3. rogue B signs 0.25 against a 0.10 per-charge cap          -> reverted: PerChargeCapExceeded
4. rogue A signs a payment to an address not on the allowlist -> reverted: PayeeNotAllowed
5. owner revokes the root; rogue B tries to keep spending    -> reverted: SessionInactive(1)
6. the owner withdraws what is left

Usage:
    python3 ops/adversarial_run.py           # uses .env.testnet + secrets/
Writes evidence/adversarial-run.json and evidence/ADVERSARIAL_RUN.md.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SECRETS = ROOT / "secrets"
sys.path.insert(0, str(ROOT))

from eth_account import Account  # noqa: E402
from lib import tab402  # noqa: E402

RPC = os.environ.get("RPC_URL", tab402.AEVUM_RPC)
TAB_ADDRESS = os.environ.get("TAB_ADDRESS", "")
ATTACKER = "0x000000000000000000000000000000000000dEaD"  # no registry entry: refused by the identity gate
# a registered agent that this session's allowlist does not list (checksummed, as web3 requires)
NOT_ALLOWLISTED = "0x000000000000000000000000000000000000bEEF"

DEPOSIT = 500_000  # 0.50 tUSD8
ROOT_POLICY = {"perChargeCap": 250_000, "windowCap": 400_000, "totalCap": 500_000, "expiryDays": 30}
CHILD_POLICY = {"perChargeCap": 100_000, "windowCap": 200_000, "totalCap": 200_000, "expiryDays": 7}


_ERRORS: dict | None = None
_ERR_TYPES: dict = {}


def _errors() -> dict:
    """selector -> (name, input types) for the contract's custom errors."""
    global _ERRORS
    if _ERRORS is None:
        _ERRORS = {}
        for item in tab402.artifact("SpendTab").abi:
            if item.get("type") == "error":
                types = [i["type"] for i in item["inputs"]]
                sig = item["name"] + "(" + ",".join(types) + ")"
                selector = "0x" + tab402.Web3.keccak(text=sig)[:4].hex()
                _ERRORS[selector] = (item["name"], types)
    return _ERRORS


def decode_revert(text: str) -> str:
    """Turn the raw revert data web3 returns for a custom error into `Name(args)`."""
    import re as _re
    from eth_abi import decode as abi_decode
    if _re.match(r"^[A-Za-z_]\w*\(", text or ""):
        return text  # already decoded
    m = _re.search(r"0x[0-9a-fA-F]{8}", text or "")
    if not m:
        return " ".join((text or "").split())[:200]
    selector = m.group(0).lower()
    found = _errors().get(selector)
    if not found:
        return f"custom error {selector}"
    name, types = found
    raw = text[m.start():]
    hexdigits = _re.match(r"0x[0-9a-fA-F]*", raw).group(0)[2:]
    try:
        values = abi_decode(types, bytes.fromhex(hexdigits[8:]))
        shown = []
        for v in values:
            if isinstance(v, bytes):
                shown.append("0x" + v.hex())
            elif isinstance(v, int) and v > 10**12:
                shown.append(str(v))
            else:
                shown.append(str(v))
        return f"{name}({', '.join(shown)})"
    except Exception:
        return f"{name}(...)"


def _label(text: str) -> bytes:
    raw = text.encode("ascii", "replace")[:32]
    return raw.ljust(32, b"\x00")


def owner_key() -> str:
    text = (SECRETS / "deployer.txt").read_text()
    for line in text.splitlines():
        if "Private key" in line:
            return line.split(":", 1)[1].strip()
    raise RuntimeError("no private key in secrets/deployer.txt")


def parse_env() -> dict:
    path = ROOT / ".env.testnet"
    env = {}
    if path.exists():
        for line in path.read_text().splitlines():
            if "=" in line and not line.strip().startswith("#"):
                k, v = line.strip().split("=", 1)
                env[k] = v
    return env


def render_markdown(e: dict) -> str:
    lines = [
        "# Tab402 - adversarial run on QDay Aevum testnet (chain 44005)",
        "",
        "The polite refusals in the main run never reach the chain: the agent checks first and does not",
        "sign. This run is the other half - a rogue key signs charges that break its mandate and the",
        "merchant relays them into `SpendTab.charge`, so **every refusal below is a mined transaction",
        "with status 0 and a named contract error**, not a server-side check the judge has to trust.",
        "",
        f"- explorer: {tab402.AEVUM_EXPLORER}",
        f"- tab: [`{e['tab']}`]({tab402.explorer_address(e['tab'])}) (the same deployment as the main run)",
        f"- owner: `{e['owner']}`",
        f"- agent A (root session {e['rootSession']}): `{e['agentA']}`",
        f"- agent B (child session {e['childSession']}, delegated by A): `{e['agentB']}`",
        f"- merchant / relayer: `{e['merchant']}`",
        f"- deposit: {tab402.fmt(e['deposit'])} tUSD8",
        "",
        "## Steps",
        "",
        "| step | result |",
        "|---|---|",
    ]
    for st in e["steps"]:
        lines.append(f"| {st['label']} | {str(st['detail']).replace('|', '/')} |")
    lines += ["", "## Refusals proven on chain", "",
              "| attempt | contract error | gas | transaction |", "|---|---|---|---|"]
    for a in e["rogueAttempts"]:
        err = str(a.get("dryRunRevert") or a["expectedError"]).replace("|", "/")
        lines.append(f"| {a['label']} | `{err}` | {a['gasUsed']} | [`{a['txHash'][:18]}…`]({a['explorer']}) |")
    lines += ["", "## All transactions", ""]
    for t in e["transactions"]:
        lines.append(f"- {t['label']}: [`{t['txHash']}`]({t['explorer']}) (status {t['status']}, gas {t['gasUsed']})")
    return "\n".join(lines) + "\n"


class Runner:
    def __init__(self) -> None:
        env = parse_env()
        self.w3 = tab402.connect(env.get("RPC_URL", RPC))
        tab_addr = env.get("TAB_ADDRESS") or TAB_ADDRESS
        if not tab_addr:
            raise RuntimeError("TAB_ADDRESS missing (run ops/testnet_run.py first)")
        self.tab = self.w3.eth.contract(
            address=tab402.Web3.to_checksum_address(tab_addr), abi=tab402.artifact("SpendTab").abi
        )
        self.token = self.w3.eth.contract(
            address=tab402.Web3.to_checksum_address(tab402.TUSD8),
            abi=[
                {
                    "name": "balanceOf",
                    "type": "function",
                    "stateMutability": "view",
                    "inputs": [{"name": "a", "type": "address"}],
                    "outputs": [{"name": "", "type": "uint256"}],
                },
                {
                    "name": "approve",
                    "type": "function",
                    "stateMutability": "nonpayable",
                    "inputs": [{"name": "s", "type": "address"}, {"name": "v", "type": "uint256"}],
                    "outputs": [{"name": "", "type": "bool"}],
                },
            ],
        )
        self.owner = Account.from_key(owner_key())
        self.keys = json.loads((SECRETS / "testnet-keys.json").read_text())
        self.merchant = Account.from_key(self.keys["merchant"])
        self.agent_a = Account.from_key(self.keys["agentA"])
        self.agent_b = Account.from_key(self.keys["agentB"])
        self.txs: list[dict] = []
        self.attempts: list[dict] = []
        self.steps: list[dict] = []

    # ------------------------------------------------------------------ helpers
    def step(self, label: str, detail: str, ok: bool = True) -> None:
        self.steps.append({"label": label, "detail": detail, "ok": bool(ok)})
        print(f"[{'OK  ' if ok else 'FAIL'}] {label} - {detail}", flush=True)

    def tx(self, label: str, rc: dict, **extra) -> dict:
        entry = {
            "label": label,
            "txHash": rc["transactionHash"].to_0x_hex(),
            "explorer": tab402.explorer_tx(rc["transactionHash"].to_0x_hex()),
            "block": int(rc["blockNumber"]),
            "gasUsed": int(rc["gasUsed"]),
            "status": int(rc["status"]),
            **extra,
        }
        self.txs.append(entry)
        return entry

    def send(self, label: str, acct, fn, gas: int = 600_000, **extra) -> dict:
        rc = tab402.send(self.w3, acct, fn, gas=gas)
        entry = self.tx(label, rc, **extra)
        self.step(label, f"{entry['txHash']} (gas {entry['gasUsed']})")
        return entry

    def _sign_and_attempt(self, label: str, key: str, session_id: int, payee: str, amount: int,
                          expect_error: str) -> dict:
        """Sign a charge that should be refused and relay it, producing a reverted transaction."""
        order_id = os.urandom(32)
        deadline = int(time.time()) + 600
        memo = tab402.resource_memo("/api/v1/market-signal")
        signature = tab402.sign_charge(
            key, self.tab.address, self.w3.eth.chain_id, session_id, payee, amount, order_id, deadline, memo
        )
        # 1. dry run: the named error the contract would raise
        revert = ""
        try:
            self.tab.functions.charge(
                session_id, tab402.Web3.to_checksum_address(payee), amount, order_id, deadline, memo, signature
            ).call({"from": self.merchant.address})
            revert = "no revert (unexpected)"
        except Exception as exc:  # web3 raises ContractLogicError with the raw revert data
            revert = decode_revert(str(exc))
        # 2. the real, mined transaction: status 0 and a hash a judge can open
        fn = self.tab.functions.charge(
            session_id, tab402.Web3.to_checksum_address(payee), amount, order_id, deadline, memo, signature
        )
        tx = fn.build_transaction(
            {
                "from": self.merchant.address,
                "nonce": self.w3.eth.get_transaction_count(self.merchant.address, "pending"),
                "gas": 400_000,
                "gasPrice": self.w3.eth.gas_price,
                "chainId": self.w3.eth.chain_id,
            }
        )
        signed = self.merchant.sign_transaction(tx)
        h = self.w3.eth.send_raw_transaction(signed.raw_transaction)
        rc = self.w3.eth.wait_for_transaction_receipt(h, timeout=180)
        entry = {
            "label": label,
            "sessionId": session_id,
            "payee": payee,
            "amount": amount,
            "expectedError": expect_error,
            "dryRunRevert": revert,
            "txHash": rc["transactionHash"].to_0x_hex(),
            "explorer": tab402.explorer_tx(rc["transactionHash"].to_0x_hex()),
            "block": int(rc["blockNumber"]),
            "gasUsed": int(rc["gasUsed"]),
            "status": int(rc["status"]),
        }
        self.attempts.append(entry)
        ok = int(rc["status"]) == 0 and expect_error.split("(")[0] in revert
        self.step(
            f"rogue attempt: {label}",
            f"status {entry['status']}, {revert or expect_error} — tx {entry['txHash']}",
            ok,
        )
        return entry

    # ------------------------------------------------------------------ flow
    def run(self) -> None:
        available = self.token.functions.balanceOf(self.owner.address).call()
        deposit = min(DEPOSIT, int(available))
        if deposit <= 0:
            raise RuntimeError("the owner wallet holds no tUSD8; claim from the QDay faucet first")
        self.step("owner tUSD8", f"{tab402.fmt(deposit)} available for the adversarial run")

        # v2: the tab only pays registered agents. Register a second *legitimate* payee so the
        # allowlist refusal can still be proven separately from the identity refusal.
        registry_address = self.tab.functions.payeeRegistry().call()
        if int(registry_address, 16) != 0:
            self.registry = self.w3.eth.contract(
                address=tab402.Web3.to_checksum_address(registry_address), abi=tab402.artifact("PayeeRegistry").abi
            )
            self.send(
                "register a second legitimate payee in the registry",
                self.owner,
                self.registry.functions.setPayee(NOT_ALLOWLISTED, True, bytes(32)),
                120_000,
            )
        else:
            self.registry = None

        self.send("approve tUSD8 to the tab", self.owner, self.token.functions.approve(self.tab.address, deposit), 120_000)
        self.send("deposit tUSD8 into the tab", self.owner, self.tab.functions.deposit(deposit), 200_000, amount=deposit)

        expiry = int(time.time()) + ROOT_POLICY["expiryDays"] * 86400
        root_policy = (
            ROOT_POLICY["perChargeCap"], ROOT_POLICY["windowCap"], ROOT_POLICY["totalCap"],
            ROOT_POLICY["epochLength"] if "epochLength" in ROOT_POLICY else 3600,
            expiry, True, _label("adv-root"),
        )
        self.send(
            "open a root session WITH a payee allowlist",
            self.owner,
            self.tab.functions.openSession(self.agent_a.address, 0, root_policy, [self.merchant.address]),
            600_000,
        )
        root_id = int(self.tab.functions.sessionCount().call())

        child_policy = (
            CHILD_POLICY["perChargeCap"], CHILD_POLICY["windowCap"], CHILD_POLICY["totalCap"], 3600,
            int(time.time()) + CHILD_POLICY["expiryDays"] * 86400, False, _label("adv-child"),
        )
        self.send(
            "agent A delegates a narrower session to agent B",
            self.agent_a,
            self.tab.functions.openSession(self.agent_b.address, root_id, child_policy, [self.merchant.address]),
            600_000,
        )
        child_id = int(self.tab.functions.sessionCount().call())

        # 1. a legitimate child payment: both levels are debited on chain
        order_id = os.urandom(32)
        deadline = int(time.time()) + 600
        memo = tab402.resource_memo("/api/v1/market-signal")
        sig = tab402.sign_charge(
            self.keys["agentB"], self.tab.address, self.w3.eth.chain_id, child_id,
            self.merchant.address, 100_000, order_id, deadline, memo,
        )
        rc = tab402.charge(
            self.w3, self.merchant, self.tab, child_id, self.merchant.address, 100_000, order_id, deadline, memo, sig
        )
        entry = self.tx("charge: agent B pays 0.10 through the child session", rc, sessionId=child_id, amount=100_000)
        self.step("charge: agent B pays 0.10", f"{entry['txHash']} (gas {entry['gasUsed']})")
        root_after = tab402.session(self.tab, root_id)
        child_after = tab402.session(self.tab, child_id)
        self.step(
            "the child charge debited the parent too",
            f"root window {tab402.fmt(root_after['windowSpent'])}/{tab402.fmt(root_after['windowCap'])}, "
            f"child {tab402.fmt(child_after['windowSpent'])}/{tab402.fmt(child_after['windowCap'])}",
            root_after["windowSpent"] == 100_000 and child_after["windowSpent"] == 100_000,
        )

        # 2. rogue attempts, relayed straight to the contract
        self._sign_and_attempt(
            "agent B signs 0.25 against a 0.10 per-charge cap",
            self.keys["agentB"], child_id, self.merchant.address, 250_000, "PerChargeCapExceeded",
        )
        self._sign_and_attempt(
            "agent A signs a payment to a registered agent that is not on the allowlist",
            self.keys["agentA"], root_id, NOT_ALLOWLISTED, 100_000, "PayeeNotAllowed",
        )
        self._sign_and_attempt(
            "agent A signs a payment to an address the payee registry does not know",
            self.keys["agentA"], root_id, ATTACKER, 100_000, "PayeeNotRegistered",
        )

        # 3. the owner revokes the root; the child is dead with it
        self.send("owner revokes the root session", self.owner, self.tab.functions.revokeSession(root_id), 300_000)
        self._sign_and_attempt(
            "agent B keeps spending after the parent was revoked",
            self.keys["agentB"], child_id, self.merchant.address, 50_000, "SessionInactive",
        )
        status = tab402.status(self.tab, child_id)
        self.step(
            "status() names the ancestor that refused",
            f"live={status['live']} failing={status['failing']} reason={status['reason']}",
            (not status["live"]) and status["failing"] == root_id,
        )

        # 4. the owner takes back what is left
        left = int(self.tab.functions.balance().call())
        take = min(deposit, left)  # only this run's own deposit: the tab keeps its demo balance
        if take > 0:
            self.send("owner withdraws the unspent balance of this run", self.owner, self.tab.functions.withdraw(take), 200_000, amount=take)
        self.write_evidence(root_id, child_id, deposit)

    # ------------------------------------------------------------------ report
    def write_evidence(self, root_id: int, child_id: int, deposit: int) -> None:
        e = {
            "network": "qday-aevum-44005",
            "explorer": tab402.AEVUM_EXPLORER,
            "tab": self.tab.address,
            "owner": self.owner.address,
            "agentA": self.agent_a.address,
            "agentB": self.agent_b.address,
            "merchant": self.merchant.address,
            "deposit": deposit,
            "rootSession": root_id,
            "childSession": child_id,
            "steps": self.steps,
            "transactions": self.txs,
            "rogueAttempts": self.attempts,
            "generatedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        (ROOT / "evidence" / "adversarial-run.json").write_text(json.dumps(e, indent=1))
        (ROOT / "evidence" / "ADVERSARIAL_RUN.md").write_text(render_markdown(e))
        bad = [s for s in self.steps if not s["ok"]]
        print(f"\nevidence written to evidence/adversarial-run.json and evidence/ADVERSARIAL_RUN.md")
        print(f"{len(self.steps)} steps, {len(bad)} unexpected")


def rebuild_report() -> None:
    """Re-render evidence/ADVERSARIAL_RUN.md from the saved run (no new transactions)."""
    e = json.loads((ROOT / "evidence" / "adversarial-run.json").read_text())
    by_label = {}
    for a in e["rogueAttempts"]:
        a["dryRunRevert"] = decode_revert(a.get("dryRunRevert", ""))
        a["ok"] = a.get("status") == 0 and a["expectedError"].split("(")[0] in a["dryRunRevert"]
        by_label[a["label"]] = a
    for st in e["steps"]:
        a = by_label.get(st["label"].removeprefix("rogue attempt: "))
        if a:
            st["detail"] = f"status {a['status']}, {a['dryRunRevert']} - tx {a['txHash']}"
            st["ok"] = a["ok"]
    (ROOT / "evidence" / "adversarial-run.json").write_text(json.dumps(e, indent=1))
    (ROOT / "evidence" / "ADVERSARIAL_RUN.md").write_text(render_markdown(e))
    print("decoded", len(e["rogueAttempts"]), "refusals; report rebuilt")


if __name__ == "__main__":
    if "--report-only" in sys.argv:
        rebuild_report()
    else:
        Runner().run()
