#!/usr/bin/env python3
"""Live end-to-end check on the deployed merchant: one real payment, then the same order recovered.

Runs against https://tab402.amerb.com with the testnet agent-A session key from secrets/. Proves the
delivery order of this round from the outside: the buyer is charged once, and asking for the order
again (a) returns the same data and (b) charges nothing.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from lib import tab402  # noqa: E402
from sdk.tab402_client import Tab402Client  # noqa: E402

BASE = "https://tab402.amerb.com"
RESOURCE = "/api/v1/market-signal"
PRICE = 250_000  # the catalogue price of RESOURCE on the deployed merchant


def main() -> int:
    state = json.loads((ROOT / "secrets/testnet-state.json").read_text())
    keys = json.loads((ROOT / "secrets/testnet-keys.json").read_text())
    client = Tab402Client(
        keys["agentA"], state["tab"], session_id=int(state["agentA"]["sessionId"]),
        network=BASE, max_price=PRICE, chain_id=int(state["chainId"]),
    )
    before = client.remaining()
    print(f"session {client.session_id} · window {tab402.fmt(before[0])} · lifetime {tab402.fmt(before[1])}")

    paid = client.pay(RESOURCE)
    order = client.last_order_id
    print(f"1) paid  tx={paid.receipt.tx_hash}  amount={paid.receipt.amount}  order={order}")
    print(f"   data keys: {sorted(paid.body['data'])[:6]} …")
    mid = client.remaining()
    print(f"   window {tab402.fmt(mid[0])} · lifetime {tab402.fmt(mid[1])}")

    again = client.recover(BASE + RESOURCE, order)
    print(f"2) recovered the same order: data equal={again.body['data'] == paid.body['data']}")
    after = client.remaining()
    print(f"   window {tab402.fmt(after[0])} · lifetime {tab402.fmt(after[1])}")
    same = after == mid
    print(f"   charged again: {'NO' if same else 'YES — PROBLEM'}")

    third = client.recover(BASE + RESOURCE, order)
    print(f"3) third read of the same order: data equal={third.body['data'] == paid.body['data']}, "
          f"lifetime unchanged={client.remaining() == after}")

    out = {
        "tx": paid.receipt.tx_hash,
        "orderId": order,
        "amount": paid.receipt.amount,
        "sessionId": client.session_id,
        "window": [tab402.fmt(before[0]), tab402.fmt(mid[0]), tab402.fmt(after[0])],
        "lifetime": [tab402.fmt(before[1]), tab402.fmt(mid[1]), tab402.fmt(after[1])],
        "recovered_twice_without_charge": same and client.remaining() == after,
        "explorer": paid.receipt.explorer,
    }
    (ROOT / "evidence/live-recovery-run.json").write_text(json.dumps(out, indent=2) + "\n")
    print(json.dumps(out, indent=2))
    return 0 if out["recovered_twice_without_charge"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
