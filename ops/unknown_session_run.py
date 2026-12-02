#!/usr/bin/env python3
"""Mine one `UnknownSession` refusal, so the lab's last card has a transaction too.

The lab's "a session id the tab never issued" card (preview code 12) had no mined counterpart:
preview can be asked about #65535 for free, but nothing had ever *relayed* a charge for an id the
tab never issued. This is that one transaction:

    charge(65535, merchant, 0.05, orderId, deadline, memo, signature)  ->  UnknownSession(65535)

`SpendTab.charge` checks the session row before the signature (there is no key to check a
signature against), so the transaction is a genuine, status-0 revert naming the id. It moves no
tokens and needs no session.

    python3 ops/unknown_session_run.py
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SECRETS = ROOT / "secrets"
EVIDENCE = ROOT / "evidence"
sys.path.insert(0, str(ROOT))

from eth_account import Account  # noqa: E402

from lib import tab402  # noqa: E402
from ops.sibling_run import _decode_revert  # noqa: E402

UNISSUED = 65535
AMOUNT = 50_000


def main() -> int:
    state = json.loads((SECRETS / "testnet-state.json").read_text())
    keys = json.loads((SECRETS / "testnet-keys.json").read_text())
    w3 = tab402.connect(state.get("rpc") or tab402.AEVUM_RPC)
    tab = w3.eth.contract(address=tab402.Web3.to_checksum_address(state["tab"]),
                          abi=tab402.artifact("SpendTab").abi)
    merchant = Account.from_key(keys["merchant"])
    signer = Account.from_key(keys["agentA"])  # any key: the row is checked before the signature

    order_id = os.urandom(32)
    deadline = int(time.time()) + 600
    memo = tab402.resource_memo("/api/v1/market-signal")
    signature = tab402.sign_charge(signer.key.to_0x_hex(), state["tab"], w3.eth.chain_id,
                                   UNISSUED, merchant.address, AMOUNT, order_id, deadline, memo)
    try:
        tab.functions.charge(UNISSUED, merchant.address, AMOUNT, order_id, deadline, memo,
                             signature).call({"from": merchant.address})
        raise SystemExit("unexpected: the dry run did not revert")
    except Exception as exc:
        dry = _decode_revert(str(exc))
    if "UnknownSession" not in dry:
        raise SystemExit(f"expected UnknownSession, got {dry}")

    fn = tab.functions.charge(UNISSUED, merchant.address, AMOUNT, order_id, deadline, memo, signature)
    tx = fn.build_transaction({
        "from": merchant.address,
        "nonce": w3.eth.get_transaction_count(merchant.address, "pending"),
        "gas": 300_000, "gasPrice": w3.eth.gas_price, "chainId": w3.eth.chain_id,
    })
    h = w3.eth.send_raw_transaction(merchant.sign_transaction(tx).raw_transaction)
    rc = w3.eth.wait_for_transaction_receipt(h, timeout=180)
    out = {
        "network": "qday-aevum-44005", "chainId": int(w3.eth.chain_id), "tab": state["tab"],
        "sessionId": UNISSUED, "amount": AMOUNT, "expectedError": "UnknownSession",
        "dryRunRevert": dry, "txHash": rc["transactionHash"].to_0x_hex(),
        "explorer": tab402.explorer_tx(rc["transactionHash"].to_0x_hex()),
        "block": int(rc["blockNumber"]), "gasUsed": int(rc["gasUsed"]), "status": int(rc["status"]),
        "runAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    EVIDENCE.mkdir(exist_ok=True)
    (EVIDENCE / "unknown-session-run.json").write_text(json.dumps(out, indent=2) + "\n")
    print(json.dumps(out, indent=2))
    return 0 if out["status"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
