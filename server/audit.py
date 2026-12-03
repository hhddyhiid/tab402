"""The audit export: one tab's sessions and settled charges as a ledger.

This module is deliberately chain-free. It takes a `tab_snapshot()` payload plus the tab's `Charged`
and `FeePaid` logs and produces one row per settled charge, the per-session totals an accountant
asks for, and a CSV with the same rows. Keeping it pure is what makes it tesable without an RPC:
the server's route only fetches the three inputs.

The numbers are tUSD8 base units (6 decimals) and are exported both raw and decimal, because a
spreadsheet should not have to guess a scale, and a script should not have to parse a formatted
string back.
"""

from __future__ import annotations

import csv
import io
from decimal import Decimal

DECIMALS = 6
_SCALE = Decimal(10) ** DECIMALS

CSV_COLUMNS = [
    "block",
    "tx",
    "session",
    "payee",
    "gross_tusd8",
    "fee_tusd8",
    "net_tusd8",
    "order_id",
    "memo",
    "signer",
    "explorer",
]


def tusd8(value: int) -> str:
    """6-decimal fixed string, no float rounding anywhere in the path."""
    return str((Decimal(int(value)) / _SCALE).quantize(Decimal("0.000001")))


def ledger(snapshot: dict, charges: list[dict], fees: list[dict]) -> dict:
    """Join settlements to their fee events and to the session tree.

    A charge with no `FeePaid` row is exported with a zero fee and flagged in `unmatchedFee`, not
    dropped: a missing fee row is exactly the kind of thing an audit export exists to surface.
    """
    fee_by_tx = {str(row.get("txHash", "")).lower(): int(row.get("fee", 0)) for row in fees}
    sessions = {int(s["id"]): s for s in snapshot.get("sessions", [])}

    rows: list[dict] = []
    unmatched_fee: list[str] = []
    for charge in charges:
        tx = str(charge.get("txHash", ""))
        sid = int(charge.get("sessionId", 0))
        gross = int(charge.get("amount", 0))
        fee = fee_by_tx.get(tx.lower())
        if fee is None and fees:
            unmatched_fee.append(tx)
            fee = 0
        fee = fee or 0
        session = sessions.get(sid) or {}
        rows.append(
            {
                "block": int(charge.get("blockNumber", 0)),
                "tx": tx,
                "session": sid,
                "sessionLabel": session.get("labelText", ""),
                "payee": charge.get("payee", ""),
                "signer": charge.get("signer", ""),
                "orderId": charge.get("orderId", ""),
                "memo": charge.get("memo", ""),
                "gross": gross,
                "fee": fee,
                "net": gross - fee,
                "grossTusd8": tusd8(gross),
                "feeTusd8": tusd8(fee),
                "netTusd8": tusd8(gross - fee),
                "windowSpent": int(charge.get("windowSpent", 0)),
                "totalSpent": int(charge.get("totalSpent", 0)),
                "explorer": _tx_url(tx),
            }
        )
    rows.sort(key=lambda r: (r["block"], r["tx"]))

    per_session: dict[int, dict] = {}
    for row in rows:
        agg = per_session.setdefault(
            row["session"],
            {"session": row["session"], "label": row["sessionLabel"], "charges": 0, "gross": 0, "fee": 0, "net": 0},
        )
        agg["charges"] += 1
        agg["gross"] += row["gross"]
        agg["fee"] += row["fee"]
        agg["net"] += row["net"]
    for agg in per_session.values():
        agg["grossTusd8"] = tusd8(agg["gross"])
        agg["feeTusd8"] = tusd8(agg["fee"])
        agg["netTusd8"] = tusd8(agg["net"])

    totals = {
        "charges": len(rows),
        "gross": sum(r["gross"] for r in rows),
        "fee": sum(r["fee"] for r in rows),
        "net": sum(r["net"] for r in rows),
    }
    totals.update({f"{k}Tusd8": tusd8(v) for k, v in totals.items() if k != "charges"})

    return {
        "tab": snapshot.get("address", ""),
        "owner": snapshot.get("owner", ""),
        "token": snapshot.get("token", ""),
        "tokenSymbol": snapshot.get("tokenSymbol", "tUSD8"),
        "feeBps": snapshot.get("feeBps", 0),
        "asOfBlock": snapshot.get("asOfBlock", 0),
        "sessionCount": snapshot.get("sessionCount", len(sessions)),
        "sessions": [
            {
                "id": int(s["id"]),
                "parent": int(s.get("parent", 0)),
                "depth": int(s.get("depth", 0)),
                "key": s.get("key", ""),
                "label": s.get("labelText", ""),
                "perChargeCap": int(s.get("perChargeCap", 0)),
                "windowCap": int(s.get("windowCap", 0)),
                "totalCap": int(s.get("totalCap", 0)),
                "windowSpent": int(s.get("windowSpent", 0)),
                "totalSpent": int(s.get("totalSpent", 0)),
                "expiresAt": int(s.get("expiresAt", 0)),
                "active": bool(s.get("active", False)),
                "live": bool((s.get("status") or {}).get("live", False)),
                "status": (s.get("status") or {}).get("reason", ""),
            }
            for s in sorted(sessions.values(), key=lambda x: int(x["id"]))
        ],
        "charges": rows,
        "perSession": list(per_session.values()),
        "totals": totals,
        "unmatchedFee": unmatched_fee,
        "note": (
            "Every row is a Charge event the tab emitted, joined to its FeePaid event by transaction hash. "
            "Amounts are tUSD8 base units (6 decimals) and their decimal form; net = gross - fee. "
            "The export is read from chain 44005 and is only as complete as the block range scanned."
        ),
    }


def to_csv(export: dict) -> str:
    """The charges ledger as RFC 4180 CSV (the accounting view of one tab)."""
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=CSV_COLUMNS, extrasaction="ignore", lineterminator="\n")
    writer.writeheader()
    for row in export.get("charges", []):
        writer.writerow(
            {
                "block": row["block"],
                "tx": row["tx"],
                "session": row["session"],
                "payee": row["payee"],
                "gross_tusd8": row["grossTusd8"],
                "fee_tusd8": row["feeTusd8"],
                "net_tusd8": row["netTusd8"],
                "order_id": row["orderId"],
                "memo": row["memo"],
                "signer": row["signer"],
                "explorer": row["explorer"],
            }
        )
    return buffer.getvalue()


def _tx_url(tx: str) -> str:
    if not tx:
        return ""
    return f"https://explorer-test.qday.info/tx/{tx}"
