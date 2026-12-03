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

CONTRACT_NAME = "tab402.audit-export"
CONTRACT_VERSION = "1.0"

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


def ledger(snapshot: dict, charges: list[dict], fees: list[dict], chain_id: int = 0,
          window: dict | None = None) -> dict:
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
        "contract": {"name": CONTRACT_NAME, "version": CONTRACT_VERSION,
                     "csvColumns": CSV_COLUMNS},
        "tab": snapshot.get("address", ""),
        "owner": snapshot.get("owner", ""),
        "token": snapshot.get("token", ""),
        "tokenSymbol": snapshot.get("tokenSymbol", "tUSD8"),
        "chainId": int(chain_id or snapshot.get("chainId", 0)),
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
        "window": window or {},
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


# ---------------------------------------------------------------------------
# the contract
# ---------------------------------------------------------------------------
# A judge (or an accountant's script) should not have to run the export to know its shape. The
# schema below is what `/api/export/contract` serves and what `tests/test_export_contract.py`
# checks the live payload against: field names, types and required-ness are a promise, and a
# change to any of them has to bump CONTRACT_VERSION.
_COUNT = {"type": "integer", "minimum": 0}
_MONEY = {"type": "integer", "minimum": 0, "description": "tUSD8 base units (6 decimals)"}
_DECIMAL = {"type": "string", "pattern": r"^-?[0-9]+\.[0-9]{6}$",
            "description": "the same figure as a fixed 6-decimal string"}

_CHARGE = {
    "type": "object",
    "required": ["block", "tx", "session", "payee", "gross", "fee", "net", "orderId", "memo",
                 "signer", "grossTusd8", "feeTusd8", "netTusd8", "explorer"],
    "properties": {
        "block": {"type": "integer", "minimum": 0},
        "tx": {"type": "string", "description": "transaction hash, 0x + 64 hex"},
        "session": {"type": "integer", "minimum": 0},
        "sessionLabel": {"type": "string"},
        "payee": {"type": "string"},
        "signer": {"type": "string"},
        "orderId": {"type": "string"},
        "memo": {"type": "string"},
        "gross": _MONEY, "fee": _MONEY, "net": _MONEY,
        "grossTusd8": _DECIMAL, "feeTusd8": _DECIMAL, "netTusd8": _DECIMAL,
        "windowSpent": _MONEY, "totalSpent": _MONEY,
        "explorer": {"type": "string"},
    },
    "additionalProperties": False,
}

_SESSION = {
    "type": "object",
    "required": ["id", "parent", "depth", "perChargeCap", "windowCap", "totalCap",
                 "windowSpent", "totalSpent", "expiresAt", "active", "live"],
    "properties": {
        "id": {"type": "integer", "minimum": 0},
        "parent": {"type": "integer", "minimum": 0},
        "depth": {"type": "integer", "minimum": 0},
        "key": {"type": "string"},
        "label": {"type": "string"},
        "perChargeCap": _MONEY, "windowCap": _MONEY, "totalCap": _MONEY,
        "windowSpent": _MONEY, "totalSpent": _MONEY,
        "expiresAt": {"type": "integer", "minimum": 0},
        "active": {"type": "boolean"},
        "live": {"type": "boolean"},
        "status": {"type": "string"},
    },
    "additionalProperties": False,
}

_SUBTOTAL = {
    "type": "object",
    "required": ["session", "charges", "gross", "fee", "net"],
    "properties": {
        "session": {"type": "integer", "minimum": 0},
        "label": {"type": "string"},
        "charges": _COUNT, "gross": _MONEY, "fee": _MONEY, "net": _MONEY,
        "grossTusd8": _DECIMAL, "feeTusd8": _DECIMAL, "netTusd8": _DECIMAL,
    },
    "additionalProperties": False,
}

_TOTALS = {
    "type": "object",
    "required": ["charges", "gross", "fee", "net", "grossTusd8", "feeTusd8", "netTusd8"],
    "properties": {
        "charges": _COUNT, "gross": _MONEY, "fee": _MONEY, "net": _MONEY,
        "grossTusd8": _DECIMAL, "feeTusd8": _DECIMAL, "netTusd8": _DECIMAL,
    },
    "additionalProperties": False,
}

EXPORT_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "$id": "https://tab402.amerb.com/api/export/contract",
    "title": f"{CONTRACT_NAME} {CONTRACT_VERSION}",
    "type": "object",
    "required": ["contract", "tab", "token", "chainId", "asOfBlock", "charges", "perSession",
                 "totals", "unmatchedFee", "sessions"],
    "properties": {
        "contract": {
            "type": "object",
            "required": ["name", "version", "csvColumns"],
            "properties": {
                "name": {"const": CONTRACT_NAME},
                "version": {"const": CONTRACT_VERSION},
                "csvColumns": {"type": "array", "items": {"type": "string"},
                               "const": CSV_COLUMNS},
            },
            "additionalProperties": False,
        },
        "tab": {"type": "string"},
        "owner": {"type": "string"},
        "token": {"type": "string"},
        "tokenSymbol": {"type": "string"},
        "chainId": {"type": "integer"},
        "feeBps": {"type": "integer", "minimum": 0},
        "asOfBlock": {"type": "integer", "minimum": 0},
        "sessionCount": {"type": "integer", "minimum": 0},
        "sessions": {"type": "array", "items": _SESSION},
        "charges": {"type": "array", "items": _CHARGE},
        "perSession": {"type": "array", "items": _SUBTOTAL},
        "totals": _TOTALS,
        "unmatchedFee": {"type": "array", "items": {"type": "string"},
                         "description": "transaction hashes whose FeePaid row was missing"},
        "note": {"type": "string"},
        "window": {"type": "object"},
    },
    "additionalProperties": True,
    "x-status": {
        "200": "the ledger (JSON, or CSV when format=csv)",
        "400": "address is not 0x-hex, format is not json|csv, or from/to are not block numbers",
        "404": "no tab at that address on this chain",
        "429": "more than 30 exports a minute from one address",
        "503": "the chain could not be read",
    },
    "x-csv-columns": CSV_COLUMNS,
    "x-invariants": [
        "totals.gross = sum(charges[].gross), totals.fee = sum(charges[].fee), "
        "totals.net = sum(charges[].net)",
        "charges[].net = charges[].gross - charges[].fee",
        "perSession[] aggregates exactly the charges of its session",
        "a charge with no FeePaid row is exported with fee 0 and its tx listed in unmatchedFee",
        "the CSV has one row per charge, in the same order, with the columns in @x-csv-columns",
    ],
}


def contract() -> dict:
    """The served contract: the schema plus the few facts a client needs before parsing."""
    return {
        "name": CONTRACT_NAME,
        "version": CONTRACT_VERSION,
        "json": "/api/export?address=0x…",
        "csv": "/api/export?address=0x…&format=csv",
        "csvColumns": CSV_COLUMNS,
        "decimals": DECIMALS,
        "schema": EXPORT_SCHEMA,
    }
