#!/usr/bin/env python3
"""Tab402 — the sibling proof: two sub-sessions cannot jointly overdraw their parent.

Every other refusal on this deployment is about *one* session breaking its *own* rule. The claim
judges asked for evidence of is the tree one: **two well-behaved siblings, each inside its own
caps, cannot together spend more than the parent that hired them.**

This run proves it on QDay Aevum (chain 44005) against the live tab:

1. the owner opens a parent session with a 0.50 tUSD8 budget;
2. the parent key opens two sibling sub-sessions, each with 0.50 of its own caps;
3. sibling A settles 0.25 → a mined transaction, status 1;
4. sibling B settles 0.20 → a mined transaction, status 1 (the parent is now at 0.45 / 0.50);
5. sibling B asks for 0.10 — inside its own per-charge cap (0.50) and with 0.30 of its own budget
   left — and the **contract** refuses it, naming the *parent*. The refusal is relayed anyway, so
   it is a mined transaction with status 0, not a view call.

The shared budget that refuses first is the window (both settlements land in the same 60-second
epoch); after the epoch rolls the window empties, and the parent's *lifetime* cap still refuses the
same 0.10, so waiting does not help either. Both refusals are mined.

Costs 0.45 tUSD8 of test funds plus gas. Nothing else on the tab is touched: the demo sessions,
the merchant key and the contract are the ones the judges already click.

Usage:
    python3 ops/sibling_run.py            # live run (resumes a half-finished one), writes evidence/
    python3 ops/sibling_run.py --dry      # plan only, spends nothing
    python3 ops/sibling_run.py --fresh    # ignore the progress file and open a new tree
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SECRETS = ROOT / "secrets"
EVIDENCE = ROOT / "evidence"
PROGRESS = SECRETS / "sibling-progress.json"
sys.path.insert(0, str(ROOT))

from eth_account import Account  # noqa: E402

from lib import tab402  # noqa: E402

RPC = os.environ.get("RPC_URL", tab402.AEVUM_RPC)

WINDOW = 60                 # the shortest epoch the contract allows, so the run does not wait an hour
PARENT = {"perChargeCap": 500_000, "windowCap": 500_000, "totalCap": 500_000, "epoch": WINDOW,
          "expiryDays": 7}
CHILD = {"perChargeCap": 500_000, "windowCap": 500_000, "totalCap": 500_000, "epoch": WINDOW,
         "expiryDays": 7}
A_SPENDS = 250_000          # 0.25
B_SPENDS = 200_000          # 0.20  → 0.45 of the parent's 0.50
B_ASKS = 100_000            # one more call, still inside either sibling's own budget
EXPECT = {5: "WindowCapExceeded", 6: "TotalCapExceeded"}


def _label(text: str) -> bytes:
    return text.encode("ascii", "replace")[:32].ljust(32, b"\x00")


def owner_key() -> str:
    for line in (SECRETS / "deployer.txt").read_text().splitlines():
        if "Private key" in line:
            return line.split(":", 1)[1].strip()
    raise RuntimeError("no private key in secrets/deployer.txt")


def sibling_keys() -> dict:
    """The parent key (agent A: it pays the gas to open sessions) and two sibling keys.

    The sibling keys never need gas — the merchant relays and pays for the charge — so one of them
    is generated for this run and written to `secrets/sibling-keys.json`, which is not published.
    """
    path = SECRETS / "sibling-keys.json"
    keys = json.loads((SECRETS / "testnet-keys.json").read_text())
    if path.exists():
        data = json.loads(path.read_text())
    else:
        data = {"b": Account.create().key.to_0x_hex()}
        path.write_text(json.dumps(data))
        path.chmod(0o600)
    return {"parent": keys["agentA"], "a": keys["agentB"], "b": data["b"]}


class SiblingRun:
    def __init__(self, dry: bool = False, fresh: bool = False) -> None:
        state = json.loads((SECRETS / "testnet-state.json").read_text())
        self.state = state
        self.dry = dry
        self.fresh = fresh
        self.w3 = tab402.connect(state.get("rpc") or RPC)
        self.tab_address = state["tab"]
        self.tab = self.w3.eth.contract(
            address=tab402.Web3.to_checksum_address(self.tab_address),
            abi=tab402.artifact("SpendTab").abi,
        )
        self.token = self.w3.eth.contract(
            address=tab402.Web3.to_checksum_address(tab402.TUSD8),
            abi=[{"name": "balanceOf", "type": "function", "stateMutability": "view",
                  "inputs": [{"name": "a", "type": "address"}],
                  "outputs": [{"name": "", "type": "uint256"}]}],
        )
        self.owner = Account.from_key(owner_key())
        self.keys = json.loads((SECRETS / "testnet-keys.json").read_text())
        self.merchant = Account.from_key(self.keys["merchant"])
        sib = sibling_keys()
        self.parent_key = Account.from_key(sib["parent"])
        self.key_a = Account.from_key(sib["a"])
        self.key_b = Account.from_key(sib["b"])
        self.steps: list[dict] = []
        self.refusals: list[dict] = []

    # -- plumbing -------------------------------------------------------
    def step(self, label: str, detail: str) -> None:
        self.steps.append({"label": label, "detail": detail, "at": int(time.time())})
        print(f"[ok] {label} — {detail}", flush=True)

    def send(self, label: str, acct, fn, gas: int = 600_000) -> dict:
        rc = tab402.send(self.w3, acct, fn, gas=gas)
        entry = {
            "label": label, "txHash": rc["transactionHash"].to_0x_hex(),
            "explorer": tab402.explorer_tx(rc["transactionHash"].to_0x_hex()),
            "block": int(rc["blockNumber"]), "gasUsed": int(rc["gasUsed"]),
            "status": int(rc["status"]),
        }
        self.step(label, f"{entry['txHash']} (status {entry['status']}, gas {entry['gasUsed']})")
        return entry

    def remaining(self, sid: int) -> dict:
        window, total, per = tab402.remaining(self.tab, sid)
        return {"window": window, "total": total, "perCharge": per,
                "windowHuman": tab402.fmt(window), "totalHuman": tab402.fmt(total),
                "perChargeHuman": tab402.fmt(per)}

    def session(self, sid: int) -> dict:
        s = tab402.session(self.tab, sid)
        return {"key": s["key"], "parent": int(s["parent"]), "active": bool(s["active"]),
                "perChargeCap": int(s["perChargeCap"]), "windowCap": int(s["windowCap"]),
                "totalCap": int(s["totalCap"]), "totalSpent": int(s["totalSpent"]),
                "windowSpent": int(s["windowSpent"])}

    def own_remaining(self, sid: int) -> dict:
        """What this session's *own* caps still allow, ignoring its ancestors.

        `tab402.remaining()` answers the question an agent asks ("how much can this key sign for?"),
        which is the minimum over the whole chain. The proof needs the other number: what the
        sibling would be allowed to spend if its parent were not there.
        """
        row = self.session(sid)
        window_left = max(0, row["windowCap"] - row["windowSpent"])
        total_left = max(0, row["totalCap"] - row["totalSpent"])
        return {"window": window_left, "total": total_left, "perCharge": row["perChargeCap"],
                "windowHuman": tab402.fmt(window_left), "totalHuman": tab402.fmt(total_left),
                "perChargeHuman": tab402.fmt(row["perChargeCap"])}

    def preview(self, sid: int, amount: int) -> dict:
        q = tab402.preview_charge(self.tab, sid, self.merchant.address, amount)
        return {"allowed": q["code"] == 0, "code": q["code"],
                "reason": tab402.REASON.get(q["code"], ""), "failing": q["failing"]}

    def pay(self, label: str, key: Account, sid: int, amount: int) -> dict:
        """Sign a charge and settle it — the merchant relays, exactly as in the real flow."""
        order_id = os.urandom(32)
        deadline = int(time.time()) + 600
        memo = tab402.resource_memo("/api/v1/market-signal")
        signature = tab402.sign_charge(key.key.to_0x_hex(), self.tab_address, self.w3.eth.chain_id,
                                       sid, self.merchant.address, amount, order_id, deadline, memo)
        rc = tab402.charge(self.w3, self.merchant, self.tab, sid, self.merchant.address, amount,
                           order_id, deadline, memo, signature)
        return {
            "label": label, "txHash": rc["transactionHash"].to_0x_hex(),
            "explorer": tab402.explorer_tx(rc["transactionHash"].to_0x_hex()),
            "block": int(rc["blockNumber"]), "gasUsed": int(rc["gasUsed"]),
            "status": int(rc["status"]), "amount": amount, "amountHuman": tab402.fmt(amount),
            "sessionId": sid, "orderId": "0x" + order_id.hex(),
        }

    def refuse(self, label: str, key: Account, sid: int, amount: int, expect: str) -> dict:
        """Sign the charge anyway and relay it: the refusal becomes a mined status-0 transaction."""
        order_id = os.urandom(32)
        deadline = int(time.time()) + 600
        memo = tab402.resource_memo("/api/v1/market-signal")
        signature = tab402.sign_charge(key.key.to_0x_hex(), self.tab_address, self.w3.eth.chain_id,
                                       sid, self.merchant.address, amount, order_id, deadline, memo)
        try:
            self.tab.functions.charge(sid, self.merchant.address, amount, order_id, deadline,
                                      memo, signature).call({"from": self.merchant.address})
            dry = "no revert (unexpected)"
        except Exception as exc:
            dry = _decode_revert(str(exc))
        fn = self.tab.functions.charge(sid, self.merchant.address, amount, order_id, deadline,
                                       memo, signature)
        tx = fn.build_transaction({
            "from": self.merchant.address,
            "nonce": self.w3.eth.get_transaction_count(self.merchant.address, "pending"),
            "gas": 500_000, "gasPrice": self.w3.eth.gas_price, "chainId": self.w3.eth.chain_id,
        })
        signed = self.merchant.sign_transaction(tx)
        h = self.w3.eth.send_raw_transaction(signed.raw_transaction)
        rc = self.w3.eth.wait_for_transaction_receipt(h, timeout=180)
        entry = {
            "label": label, "sessionId": sid, "amount": amount, "amountHuman": tab402.fmt(amount),
            "expectedError": expect, "dryRunRevert": dry,
            "txHash": rc["transactionHash"].to_0x_hex(),
            "explorer": tab402.explorer_tx(rc["transactionHash"].to_0x_hex()),
            "block": int(rc["blockNumber"]), "gasUsed": int(rc["gasUsed"]),
            "status": int(rc["status"]),
        }
        self.refusals.append(entry)
        ok = entry["status"] == 0 and expect.split("(")[0] in dry
        self.step(f"refused: {label}", f"status {entry['status']}, {dry} — tx {entry['txHash']}")
        if not ok:
            raise RuntimeError(f"expected {expect!r} and status 0, got {dry!r} / {entry['status']}")
        return entry

    def wait_rollover(self, parent_id: int) -> None:
        """Wait for the parent's 60-second window to roll, so only the lifetime cap is left."""
        row = tab402.session(self.tab, parent_id)
        until = int(row["windowStart"]) + int(row["epochLength"]) + 3
        delay = max(0, until - int(time.time()))
        if delay:
            self.step("waiting for the window to roll", f"{delay}s, so the lifetime cap is the only one left")
            time.sleep(delay)

    def recover_payment(self, sid: int) -> dict:
        """Rebuild a settlement already on chain (used when a killed run is resumed)."""
        events = [e for e in tab402.charged_events(self.tab, from_block=max(0, self.w3.eth.block_number - 900))
                  if e["sessionId"] == sid]
        if not events:
            raise RuntimeError(f"no Charged event for session {sid} in the last 900 blocks")
        e = events[-1]
        return {"label": f"session {sid} settled {tab402.fmt(e['amount'])}",
                "txHash": e["txHash"], "explorer": tab402.explorer_tx(e["txHash"]),
                "block": e["blockNumber"], "status": 1, "amount": e["amount"],
                "amountHuman": tab402.fmt(e["amount"]), "sessionId": sid,
                "orderId": e["orderId"]}

    # -- the run --------------------------------------------------------
    def run(self) -> dict:
        before_balance = self.token.functions.balanceOf(self.tab_address).call()
        start_block = int(self.w3.eth.block_number)
        self.step("chain", f"block {start_block}, tab balance {tab402.fmt(before_balance)} tUSD8")
        progress = None if self.fresh else _load_progress()

        if progress:
            parent_id, kids = int(progress["parent"]), {"a": int(progress["a"]), "b": int(progress["b"])}
            self.step("resume", f"parent #{parent_id}, siblings #{kids['a']}/#{kids['b']} "
                                "were already opened and settled by the earlier attempt")
            a_pay = self.recover_payment(kids["a"])
            b_pay = self.recover_payment(kids["b"])
            self.step("sibling A settlement", f"{a_pay['txHash']}")
            self.step("sibling B settlement", f"{b_pay['txHash']}")
            open_parent = None
        else:
            parent_expiry = int(time.time()) + PARENT["expiryDays"] * 86400
            open_parent = None
            if not self.dry:
                open_parent = self.send(
                    "owner opens the parent session (lifetime budget 0.50)",
                    self.owner,
                    self.tab.functions.openSession(
                        self.parent_key.address, 0,
                        (PARENT["perChargeCap"], PARENT["windowCap"], PARENT["totalCap"],
                         PARENT["epoch"], parent_expiry, True, _label("sib-parent")),
                        [],
                    ),
                )
                kids = {}
                parent_id = int(self.tab.functions.sessionCount().call())
                for name, key in (("a", self.key_a), ("b", self.key_b)):
                    self.send(
                        f"parent opens sibling {name.upper()} (its own caps are 0.50)",
                        self.parent_key,
                        self.tab.functions.openSession(
                            key.address, parent_id,
                            (CHILD["perChargeCap"], CHILD["windowCap"], CHILD["totalCap"],
                             CHILD["epoch"], parent_expiry, False, _label(f"sib-{name}")),
                            [],
                        ),
                    )
                    kids[name] = int(self.tab.functions.sessionCount().call())
                _save_progress({"parent": parent_id, **kids})
            else:
                parent_id, kids = 0, {"a": 0, "b": 0}
        self.step("tree", f"parent #{parent_id}, siblings #{kids['a']} and #{kids['b']}, "
                          f"each with {tab402.fmt(CHILD['totalCap'])} of its own")

        if self.dry:
            self.step("plan", "settle 0.25 by A and 0.20 by B, then ask 0.10 more: the parent must "
                              "refuse it while both siblings still hold budget of their own")
            return {"dry": True, "plan": {"parent": PARENT, "child": CHILD,
                                          "spends": [A_SPENDS, B_SPENDS], "asks": B_ASKS}}

        if not progress:
            a_pay = self.pay("sibling A settles 0.25", self.key_a, kids["a"], A_SPENDS)
            self.step("after A", f"parent spent {tab402.fmt(self.session(parent_id)['totalSpent'])} of 0.50")
            b_pay = self.pay("sibling B settles 0.20", self.key_b, kids["b"], B_SPENDS)
            parent = self.session(parent_id)
            self.step("after B", f"parent spent {tab402.fmt(parent['totalSpent'])} of 0.50; "
                                 f"A keeps {self.own_remaining(kids['a'])['totalHuman']} of its own "
                                 f"budget, B keeps {self.own_remaining(kids['b'])['totalHuman']}; the "
                                 f"chain as a whole has {self.remaining(kids['b'])['totalHuman']}")
            _save_progress({"parent": parent_id, **kids, "settled": True})
        parent = self.session(parent_id)

        # 3. the proof: one more call, inside either sibling's own caps, refused by the parent
        preview = self.preview(kids["b"], B_ASKS)
        if preview["allowed"] or preview["failing"] != parent_id:
            raise RuntimeError(f"the parent should refuse this charge, got {preview}")
        expect = EXPECT.get(preview["code"])
        if not expect:
            raise RuntimeError(f"unexpected refusal code {preview['code']}")
        own_b = self.own_remaining(kids["b"])
        first = self.refuse(
            f"sibling B asks {tab402.fmt(B_ASKS)} more with {own_b['totalHuman']} of its own budget "
            f"and a {own_b['perChargeHuman']} per-charge cap",
            self.key_b, kids["b"], B_ASKS, expect,
        )

        # 4. if the window was the budget that bit, roll it and prove the lifetime cap too
        second = None
        preview_total = None
        if preview["code"] == 5:
            self.wait_rollover(parent_id)
            preview_total = self.preview(kids["a"], B_ASKS)
            if preview_total["allowed"] or preview_total["failing"] != parent_id:
                raise RuntimeError(f"the lifetime cap should refuse this charge, got {preview_total}")
            second = self.refuse(
                f"after the window reset, sibling A asks {tab402.fmt(B_ASKS)} with "
                f"{self.own_remaining(kids['a'])['totalHuman']} of its own budget left",
                self.key_a, kids["a"], B_ASKS, EXPECT[preview_total["code"]],
            )

        after_balance = self.token.functions.balanceOf(self.tab_address).call()
        result = {
            "network": "qday-aevum-44005",
            "chainId": int(self.w3.eth.chain_id),
            "tab": self.tab_address,
            "tabExplorer": tab402.explorer_address(self.tab_address),
            "explorer": tab402.AEVUM_EXPLORER,
            "merchant": self.merchant.address,
            "owner": self.owner.address,
            "runAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "startBlock": start_block,
            "endBlock": int(self.w3.eth.block_number),
            "before": {"tabBalance": str(before_balance), "tabBalanceHuman": tab402.fmt(before_balance)},
            "after": {"tabBalance": str(after_balance), "tabBalanceHuman": tab402.fmt(after_balance)},
            "parent": {"sessionId": parent_id, "address": self.parent_key.address,
                       "policy": PARENT, "spentAfter": parent["totalSpent"]},
            "siblings": [
                {"name": "A", "sessionId": kids["a"], "address": self.key_a.address,
                 "spent": a_pay["amount"], "tx": a_pay["txHash"],
                 "ownAfter": self.own_remaining(kids["a"]),
                 "chainAfter": self.remaining(kids["a"])},
                {"name": "B", "sessionId": kids["b"], "address": self.key_b.address,
                 "spent": b_pay["amount"], "tx": b_pay["txHash"],
                 "ownAfter": self.own_remaining(kids["b"]),
                 "chainAfter": self.remaining(kids["b"])},
            ],
            "preview": preview,
            "refusal": first,
            "previewTotal": preview_total,
            "refusalTotal": second,
            "openParent": open_parent,
            "steps": self.steps,
            "transactions": [a_pay, b_pay],
        }
        _save_progress({"parent": parent_id, **kids, "settled": True, "done": True})
        return result


def _load_progress() -> dict | None:
    if not PROGRESS.exists():
        return None
    try:
        data = json.loads(PROGRESS.read_text())
    except Exception:
        return None
    return None if data.get("done") else data


def _save_progress(data: dict) -> None:
    PROGRESS.write_text(json.dumps(data, indent=2))
    PROGRESS.chmod(0o600)


def _decode_revert(text: str) -> str:
    """Selector → `Name(args)` for the contract's custom errors."""
    import re

    from eth_abi import decode as abi_decode

    if re.match(r"^[A-Za-z_]\w*\(", text or ""):
        return text
    m = re.search(r"0x[0-9a-fA-F]{8}", text or "")
    if not m:
        return " ".join((text or "").split())[:200]
    selector = m.group(0).lower()
    for item in tab402.artifact("SpendTab").abi:
        if item.get("type") != "error":
            continue
        sig = item["name"] + "(" + ",".join(i["type"] for i in item["inputs"]) + ")"
        if "0x" + tab402.Web3.keccak(text=sig)[:4].hex() == selector:
            raw = re.match(r"0x[0-9a-fA-F]*", text[m.start():]).group(0)[2:]
            try:
                values = abi_decode([i["type"] for i in item["inputs"]], bytes.fromhex(raw[8:]))
                return f"{item['name']}({', '.join(str(v) for v in values)})"
            except Exception:
                return f"{item['name']}(...)"
    return f"custom error {selector}"


def render(e: dict) -> str:
    parent, a, b = e["parent"], e["siblings"][0], e["siblings"][1]
    lines = [
        "# The sibling proof — two sub-sessions cannot jointly overdraw their parent",
        "",
        "On QDay Aevum (chain 44005), against the same `SpendTab` the judges click. Two sibling",
        "sub-sessions each stay inside their own caps; together they still cannot spend more than the",
        "parent that hired them. The refusal is a **mined transaction with status 0**, raised by the",
        "contract and naming the parent — not a server-side check.",
        "",
        f"- tab: [`{e['tab']}`]({e['tabExplorer']})",
        f"- parent session **#{parent['sessionId']}** — lifetime budget **"
        f"{tab402.fmt(parent['policy']['totalCap'])} tUSD8**",
        f"- sibling A **#{a['sessionId']}** `{a['address']}` — settles **{tab402.fmt(a['spent'])}**",
        f"- sibling B **#{b['sessionId']}** `{b['address']}` — settles **{tab402.fmt(b['spent'])}**, "
        f"then asks for **{tab402.fmt(e['refusal']['amount'])}**",
        f"- merchant (relayer): `{e['merchant']}`",
        "",
        "| step | transaction | status |",
        "|---|---|---|",
        f"| sibling A settles {tab402.fmt(a['spent'])} | [`{a['tx'][:18]}…`]({tab402.explorer_tx(a['tx'])}) | 1 |",
        f"| sibling B settles {tab402.fmt(b['spent'])} | [`{b['tx'][:18]}…`]({tab402.explorer_tx(b['tx'])}) | 1 |",
    ]
    for r in [e["refusal"]] + ([e["refusalTotal"]] if e.get("refusalTotal") else []):
        lines.append(f"| asks {tab402.fmt(r['amount'])} → **{r['dryRunRevert']}** | "
                     f"[`{r['txHash'][:18]}…`]({r['explorer']}) | 0 |")
    lines += [
        "",
        "## Why this is the tree claim, not a per-session one",
        "",
        f"After the two settlements the parent has spent {tab402.fmt(parent['spentAfter'])} of its "
        f"{tab402.fmt(parent['policy']['totalCap'])}. Sibling A still has "
        f"{a['ownAfter']['totalHuman']} of its own lifetime budget left and sibling B still has "
        f"{b['ownAfter']['totalHuman']}; B's per-charge cap is "
        f"{b['ownAfter']['perChargeHuman']}, so a {tab402.fmt(e['refusal']['amount'])} charge "
        "passes every check the contract makes about the sibling. It is refused at the parent, and "
        f"`previewCharge` names **session #{e['preview']['failing']}** — the parent — before anything "
        "is signed.",
        "",
        f"- `previewCharge(#{e['refusal']['sessionId']}, merchant, {tab402.fmt(e['refusal']['amount'])})` "
        f"→ code **{e['preview']['code']}** ({e['preview']['reason']}), failing session "
        f"**#{e['preview']['failing']}**",
    ]
    if e.get("refusalTotal"):
        lines += [
            "",
            f"The window emptied after its {WINDOW}-second epoch; the same "
            f"{tab402.fmt(e['refusalTotal']['amount'])} from sibling A is then refused by the "
            f"parent's *lifetime* cap instead (`{e['refusalTotal']['dryRunRevert']}`). Waiting does "
            "not buy the siblings any more of the parent's money.",
        ]
    lines += [
        "",
        "## Numbers",
        "",
        (f"- tab balance before this proof: {e['before']['tabBalanceHuman']} tUSD8")
        if e['before']['tabBalance'] != e['after']['tabBalance'] else
        (f"- tab balance now: {e['after']['tabBalanceHuman']} tUSD8"),
        f"- settled to the merchant by this proof: {tab402.fmt(a['spent'] + b['spent'])} tUSD8 "
        f"(two mined charges, {tab402.fmt(a['spent'])} + {tab402.fmt(b['spent'])})",
        f"- what the siblings can still sign for as a pair: "
        f"{b['chainAfter']['totalHuman']} tUSD8 (the parent's remainder)",
        f"- blocks {e['startBlock']} → {e['endBlock']} (the refusal is in block {e['refusal']['block']})",
        "",
        "## Every step",
        "",
        "| step | detail |",
        "|---|---|",
    ]
    for s in e["steps"]:
        lines.append(f"| {s['label']} | {str(s['detail']).replace('|', '/')} |")
    lines += ["", "Raw record: `evidence/sibling-run.json`.", ""]
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry", action="store_true", help="plan only; spends nothing")
    ap.add_argument("--fresh", action="store_true", help="ignore a recorded, unfinished run")
    args = ap.parse_args()
    run = SiblingRun(dry=args.dry, fresh=args.fresh)
    result = run.run()
    if args.dry:
        print(json.dumps(result["plan"], indent=2))
        return 0
    EVIDENCE.mkdir(exist_ok=True)
    (EVIDENCE / "sibling-run.json").write_text(json.dumps(result, indent=2) + "\n")
    (EVIDENCE / "SIBLING_RUN.md").write_text(render(result))
    print("\nwrote evidence/sibling-run.json and evidence/SIBLING_RUN.md")
    print(f"refusal tx: {result['refusal']['txHash']}")
    if result.get("refusalTotal"):
        print(f"lifetime refusal tx: {result['refusalTotal']['txHash']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
