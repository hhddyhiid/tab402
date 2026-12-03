"""The `/api/export` contract: the shape is a promise, and these tests are what keeps it one.

The export is the part of Tab402 an accountant or a judge can check without reading code, so its
field names, types, CSV column order and totals have to be stable — a renamed field silently breaks
every spreadsheet built on it. `server/audit.EXPORT_SCHEMA` (served at `/api/export/contract`) is
the promise; this file validates real payloads against it, and checks the arithmetic and the CSV
row-for-row agreement that a schema cannot express.

Run: `python3 tests/test_export_contract.py` or `python3 -m pytest tests/test_export_contract.py -q`.
"""

from __future__ import annotations

import csv
import io
import json
import re
import sys
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from server import audit  # noqa: E402

TAB = "0x64b6549d64De6B51CC75948932135f9C4203E4AD"
OWNER = "0xA903d243889f868D39b8C57dE309355F95ee9F11"
TOKEN = "0x456569838f1d43009A91ebA4263147Afd7233483"

SNAPSHOT = {
    "address": TAB,
    "owner": OWNER,
    "token": TOKEN,
    "tokenSymbol": "tUSD8",
    "feeBps": 300,
    "asOfBlock": 4_748_075,
    "sessionCount": 2,
    "sessions": [
        {"id": 18, "parent": 15, "depth": 2, "key": "0xaa", "labelText": "research-child",
         "perChargeCap": 500_000, "windowCap": 500_000, "totalCap": 500_000,
         "windowSpent": 250_000, "totalSpent": 250_000, "expiresAt": 2_000,
         "active": True, "status": {"live": True, "reason": ""}},
        {"id": 19, "parent": 15, "depth": 2, "key": "0xbb", "labelText": "ci-bot",
         "perChargeCap": 200_000, "windowCap": 200_000, "totalCap": 200_000,
         "windowSpent": 200_000, "totalSpent": 200_000, "expiresAt": 2_000,
         "active": True, "status": {"live": True, "reason": ""}},
    ],
}

CHARGES = [
    {"sessionId": 18, "payee": "0x9fc008E16F826Db6dA94671925C4412231277720", "amount": 250_000,
     "orderId": "0x" + "11" * 32, "signer": "0xbb", "windowSpent": 250_000, "totalSpent": 250_000,
     "memo": "0x6d31", "txHash": "0x" + "aa" * 32, "blockNumber": 10},
    {"sessionId": 19, "payee": "0x9fc008E16F826Db6dA94671925C4412231277720", "amount": 200_000,
     "orderId": "0x" + "22" * 32, "signer": "0xcc", "windowSpent": 200_000, "totalSpent": 200_000,
     "memo": "0x6d32", "txHash": "0x" + "bb" * 32, "blockNumber": 5},
]

FEES = [
    {"sessionId": 18, "payee": "0x9fc0", "merchantAmount": 242_500, "facilitator": "0xdf84",
     "fee": 7_500, "txHash": "0x" + "AA" * 32, "blockNumber": 10},
    {"sessionId": 19, "payee": "0x9fc0", "merchantAmount": 194_000, "facilitator": "0xdf84",
     "fee": 6_000, "txHash": "0x" + "bb" * 32, "blockNumber": 5},
]


def _validate(value, schema, path="$"):
    """A JSON-Schema subset, enough for the keywords this contract uses. Returns a list of errors.

    Written out rather than pulled from a package: the test suite installed nothing, and a merchant
    validating a payload in CI should not have to either.
    """
    errors: list[str] = []
    expected = schema.get("type")
    types = {
        "object": dict, "array": list, "string": str, "boolean": bool, "integer": int,
    }
    if expected in types:
        if expected == "integer" and isinstance(value, bool):
            errors.append(f"{path}: expected integer, found boolean")
            return errors
        if not isinstance(value, types[expected]):
            errors.append(f"{path}: expected {expected}, found {type(value).__name__}")
            return errors
    if "const" in schema and value != schema["const"]:
        errors.append(f"{path}: expected {schema['const']!r}, found {value!r}")
    if "minimum" in schema and isinstance(value, int) and value < schema["minimum"]:
        errors.append(f"{path}: {value} is below the minimum {schema['minimum']}")
    if "pattern" in schema and isinstance(value, str) and not re.match(schema["pattern"], value):
        errors.append(f"{path}: {value!r} does not match {schema['pattern']}")
    if isinstance(value, dict):
        for name in schema.get("required", []):
            if name not in value:
                errors.append(f"{path}: missing required field {name!r}")
        properties = schema.get("properties", {})
        for name, child in value.items():
            if name in properties:
                errors += _validate(child, properties[name], f"{path}.{name}")
            elif schema.get("additionalProperties") is False:
                errors.append(f"{path}: unexpected field {name!r}")
    if isinstance(value, list) and "items" in schema:
        for i, item in enumerate(value):
            errors += _validate(item, schema["items"], f"{path}[{i}]")
    return errors


class ExportContractTest(unittest.TestCase):
    def setUp(self) -> None:
        self.export = audit.ledger(SNAPSHOT, CHARGES, FEES, chain_id=44005)

    # -- the contract document itself ------------------------------------
    def test_the_contract_names_itself_and_its_csv_columns(self) -> None:
        doc = audit.contract()
        self.assertEqual(doc["name"], "tab402.audit-export")
        self.assertEqual(doc["version"], audit.CONTRACT_VERSION)
        self.assertEqual(doc["csvColumns"], audit.CSV_COLUMNS)
        self.assertEqual(doc["schema"]["properties"]["contract"]["properties"]["version"]["const"],
                         audit.CONTRACT_VERSION)
        self.assertEqual(doc["decimals"], 6)

    def test_the_contract_documents_every_status_the_route_can_answer(self) -> None:
        statuses = audit.EXPORT_SCHEMA["x-status"]
        for code in ("200", "400", "404", "429", "503"):
            self.assertIn(code, statuses)
            self.assertTrue(statuses[code])

    # -- the payload ------------------------------------------------------
    def test_a_real_export_validates_against_the_contract(self) -> None:
        self.assertEqual(_validate(self.export, audit.EXPORT_SCHEMA), [])

    def test_the_export_says_which_contract_it_follows(self) -> None:
        self.assertEqual(self.export["contract"]["name"], audit.CONTRACT_NAME)
        self.assertEqual(self.export["contract"]["version"], audit.CONTRACT_VERSION)
        self.assertEqual(self.export["chainId"], 44005)
        self.assertEqual(self.export["tab"], TAB)

    def test_totals_are_the_sum_of_the_rows(self) -> None:
        totals = self.export["totals"]
        self.assertEqual(totals["charges"], len(self.export["charges"]))
        for field in ("gross", "fee", "net"):
            self.assertEqual(totals[field], sum(row[field] for row in self.export["charges"]))
        self.assertEqual(totals["net"], totals["gross"] - totals["fee"])
        self.assertEqual(totals["grossTusd8"], "0.450000")
        self.assertEqual(totals["feeTusd8"], "0.013500")
        self.assertEqual(totals["netTusd8"], "0.436500")

    def test_each_row_balances_and_its_decimal_form_agrees(self) -> None:
        for row in self.export["charges"]:
            self.assertEqual(row["net"], row["gross"] - row["fee"])
            self.assertEqual(row["grossTusd8"], f"{row['gross'] / 1e6:.6f}")
            self.assertEqual(row["feeTusd8"], f"{row['fee'] / 1e6:.6f}")
            self.assertEqual(row["netTusd8"], f"{row['net'] / 1e6:.6f}")

    def test_the_per_session_subtotals_reconcile_with_the_rows(self) -> None:
        by_session = {row["session"]: row for row in self.export["perSession"]}
        for session, subtotal in by_session.items():
            rows = [row for row in self.export["charges"] if row["session"] == session]
            self.assertEqual(subtotal["charges"], len(rows))
            self.assertEqual(subtotal["gross"], sum(row["gross"] for row in rows))
            self.assertEqual(subtotal["fee"], sum(row["fee"] for row in rows))
            self.assertEqual(subtotal["net"], sum(row["net"] for row in rows))
        self.assertEqual(sum(s["charges"] for s in by_session.values()),
                         len(self.export["charges"]))

    def test_a_charge_without_a_fee_row_is_exported_and_named_in_unmatched_fee(self) -> None:
        export = audit.ledger(SNAPSHOT, CHARGES, FEES[:1], chain_id=44005)
        missing = CHARGES[1]["txHash"]
        self.assertEqual(len(export["charges"]), 2)          # never dropped
        self.assertIn(missing, export["unmatchedFee"])
        row = next(r for r in export["charges"] if r["tx"] == missing)
        self.assertEqual(row["fee"], 0)
        self.assertEqual(row["net"], row["gross"])

    # -- the CSV ----------------------------------------------------------
    def test_the_csv_header_is_the_contract_columns_in_order(self) -> None:
        text = audit.to_csv(self.export)
        header = next(csv.reader(io.StringIO(text)))
        self.assertEqual(header, audit.CSV_COLUMNS)
        self.assertEqual(header, audit.EXPORT_SCHEMA["properties"]["contract"]["properties"]["csvColumns"]["const"])

    def test_the_csv_has_one_row_per_charge_in_the_same_order(self) -> None:
        rows = list(csv.DictReader(io.StringIO(audit.to_csv(self.export))))
        self.assertEqual(len(rows), len(self.export["charges"]))
        for csv_row, charge in zip(rows, self.export["charges"]):
            self.assertEqual(csv_row["tx"], charge["tx"])
            self.assertEqual(csv_row["session"], str(charge["session"]))
            self.assertEqual(csv_row["gross_tusd8"], charge["grossTusd8"])
            self.assertEqual(csv_row["fee_tusd8"], charge["feeTusd8"])
            self.assertEqual(csv_row["net_tusd8"], charge["netTusd8"])
            self.assertEqual(csv_row["order_id"], charge["orderId"])
            self.assertEqual(csv_row["memo"], charge["memo"])

    def test_the_csv_survives_a_comma_in_a_session_label(self) -> None:
        """A label with a comma must be quoted, not shatter the row: the export feeds spreadsheets."""
        snapshot = dict(SNAPSHOT)
        snapshot["sessions"] = [dict(SNAPSHOT["sessions"][0], labelText="research, child")]
        export = audit.ledger(snapshot, CHARGES[:1], FEES[:1], chain_id=44005)
        rows = list(csv.DictReader(io.StringIO(audit.to_csv(export))))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["gross_tusd8"], "0.250000")

    def test_an_empty_tab_is_still_a_valid_export(self) -> None:
        export = audit.ledger({**SNAPSHOT, "sessions": []}, [], [], chain_id=44005)
        self.assertEqual(_validate(export, audit.EXPORT_SCHEMA), [])
        self.assertEqual(export["totals"]["charges"], 0)
        self.assertEqual(export["charges"], [])
        self.assertEqual(audit.to_csv(export).strip(), ",".join(audit.CSV_COLUMNS))

    # -- the route --------------------------------------------------------
    def test_the_route_serves_the_contract_without_touching_the_chain(self) -> None:
        import os
        import tempfile
        import threading

        os.environ.setdefault("TAB_ADDRESS", "0xEcdc7Ccb888E2737a5a2853fa8ddab44B27179a5")
        os.environ.setdefault("TAB402_STATE_DIR", tempfile.mkdtemp(prefix="tab402-contract-test-"))
        os.environ.setdefault("MERCHANT_KEY", "0x" + "22" * 32)
        os.environ.setdefault("DEMO_MODE", "0")
        from server import app as merchant  # noqa: E402  (imported here: env first)

        httpd = merchant.Server(("127.0.0.1", 0), merchant.Handler)
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        url = f"http://127.0.0.1:{httpd.server_address[1]}/api/export/contract"
        try:
            with urllib.request.urlopen(url, timeout=10) as resp:
                self.assertEqual(resp.status, 200)
                self.assertIn("application/json", resp.headers.get("content-type", ""))
                doc = json.loads(resp.read())
        except urllib.error.HTTPError as exc:  # pragma: no cover - a failure should say so
            self.fail(f"contract route answered {exc.code}: {exc.read()[:200]}")
        self.assertEqual(doc["name"], audit.CONTRACT_NAME)
        self.assertEqual(doc["csvColumns"], audit.CSV_COLUMNS)
        self.assertIn("x-status", doc["schema"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
