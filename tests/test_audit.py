"""Tests for the audit export — no chain, no network: the module is pure by design."""

from __future__ import annotations

import csv
import io
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from server import audit  # noqa: E402

SNAPSHOT = {
    "address": "0x64b6549d64De6B51CC75948932135f9C4203E4AD",
    "owner": "0xA90300000000000000000000000000000000 9F11".replace(" ", ""),
    "token": "0x456569838f1d43009A91ebA4263147Afd7233483",
    "tokenSymbol": "tUSD8",
    "feeBps": 300,
    "asOfBlock": 1000,
    "sessionCount": 3,
    "sessions": [
        {"id": 17, "parent": 0, "depth": 1, "key": "0xaa", "labelText": "root", "perChargeCap": 500000,
         "windowCap": 500000, "totalCap": 500000, "windowSpent": 450000, "totalSpent": 450000,
         "expiresAt": 2000, "active": True, "status": {"live": True, "reason": ""}},
        {"id": 18, "parent": 17, "depth": 2, "key": "0xbb", "labelText": "research", "perChargeCap": 250000,
         "windowCap": 250000, "totalCap": 250000, "windowSpent": 250000, "totalSpent": 250000,
         "expiresAt": 2000, "active": True, "status": {"live": True, "reason": ""}},
        {"id": 19, "parent": 17, "depth": 2, "key": "0xcc", "labelText": "summariser", "perChargeCap": 200000,
         "windowCap": 200000, "totalCap": 200000, "windowSpent": 200000, "totalSpent": 200000,
         "expiresAt": 2000, "active": False, "status": {"live": False, "reason": "Session revoked"}},
    ],
}

CHARGES = [
    {"sessionId": 18, "payee": "0x9fc0", "amount": 250000, "orderId": "0x01", "signer": "0xbb",
     "windowSpent": 250000, "totalSpent": 250000, "memo": "0x6d31", "txHash": "0xAAA", "blockNumber": 10},
    {"sessionId": 19, "payee": "0x9fc0", "amount": 200000, "orderId": "0x02", "signer": "0xcc",
     "windowSpent": 200000, "totalSpent": 200000, "memo": "0x6d32", "txHash": "0xBBB", "blockNumber": 5},
]

FEES = [
    {"sessionId": 18, "payee": "0x9fc0", "merchantAmount": 242500, "facilitator": "0xdf84", "fee": 7500,
     "txHash": "0xaaa", "blockNumber": 10},
    {"sessionId": 19, "payee": "0x9fc0", "merchantAmount": 194000, "facilitator": "0xdf84", "fee": 6000,
     "txHash": "0xbbb", "blockNumber": 5},
]


class LedgerTest(unittest.TestCase):
    def setUp(self):
        self.export = audit.ledger(SNAPSHOT, CHARGES, FEES)

    def test_one_row_per_charge_ordered_by_block(self):
        rows = self.export["charges"]
        self.assertEqual([r["tx"] for r in rows], ["0xBBB", "0xAAA"])

    def test_fee_is_joined_by_transaction_hash_case_insensitively(self):
        rows = {r["tx"]: r for r in self.export["charges"]}
        self.assertEqual(rows["0xAAA"]["fee"], 7500)
        self.assertEqual(rows["0xAAA"]["net"], 242500)

    def test_decimal_forms_never_use_floats(self):
        row = next(r for r in self.export["charges"] if r["tx"] == "0xAAA")
        self.assertEqual(row["grossTusd8"], "0.250000")
        self.assertEqual(row["feeTusd8"], "0.007500")
        self.assertEqual(row["netTusd8"], "0.242500")

    def test_totals_sum_gross_fee_and_net(self):
        totals = self.export["totals"]
        self.assertEqual(totals["charges"], 2)
        self.assertEqual(totals["gross"], 450000)
        self.assertEqual(totals["fee"], 13500)
        self.assertEqual(totals["net"], 436500)
        self.assertEqual(totals["grossTusd8"], "0.450000")

    def test_per_session_groups_the_tree(self):
        per = {row["session"]: row for row in self.export["perSession"]}
        self.assertEqual(per[18]["charges"], 1)
        self.assertEqual(per[19]["net"], 194000)
        self.assertEqual(per[18]["label"], "research")

    def test_a_charge_without_a_fee_row_is_kept_and_flagged(self):
        export = audit.ledger(SNAPSHOT, CHARGES, FEES[:1])
        self.assertEqual(export["charges"][0]["tx"], "0xBBB")
        self.assertIn("0xBBB", export["unmatchedFee"])
        self.assertEqual(export["charges"][0]["fee"], 0)

    def test_no_fee_logs_at_all_is_not_an_error(self):
        export = audit.ledger(SNAPSHOT, CHARGES, [])
        self.assertEqual(export["totals"]["fee"], 0)
        self.assertEqual(export["unmatchedFee"], [])

    def test_sessions_carry_caps_and_liveness(self):
        sessions = {s["id"]: s for s in self.export["sessions"]}
        self.assertEqual(sessions[17]["totalCap"], 500000)
        self.assertTrue(sessions[18]["live"])
        self.assertFalse(sessions[19]["active"])
        self.assertEqual(sessions[19]["status"], "Session revoked")

    def test_empty_tab_exports_cleanly(self):
        export = audit.ledger(SNAPSHOT, [], [])
        self.assertEqual(export["totals"]["charges"], 0)
        self.assertEqual(export["totals"]["grossTusd8"], "0.000000")

    def test_csv_has_one_header_and_one_row_per_charge(self):
        text = audit.to_csv(self.export)
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["block"], "5")
        self.assertEqual(rows[1]["gross_tusd8"], "0.250000")
        self.assertTrue(rows[1]["explorer"].endswith("/tx/0xAAA"))

    def test_csv_quotes_a_memo_that_contains_a_comma(self):
        charges = [dict(CHARGES[0], memo="0x2c2c")]  # a comma inside the field
        text = audit.to_csv(audit.ledger(SNAPSHOT, charges, FEES))
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual(rows[0]["memo"], "0x2c2c")


if __name__ == "__main__":
    unittest.main()
