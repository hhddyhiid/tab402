"""Policy templates: the numbers must be valid, comparable, and inherited correctly."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from sdk import tab402_policies as pol  # noqa: E402

NOW = 1_800_000_000


class TemplatesTest(unittest.TestCase):
    def test_every_shipped_template_validates(self):
        self.assertGreaterEqual(len(pol.names()), 5)
        for name in pol.names():
            doc = pol.load(name)
            self.assertIn("description", doc)
            self.assertTrue(pol.describe(doc))

    def test_unknown_template_names_the_available_ones(self):
        with self.assertRaises(pol.PolicyError) as ctx:
            pol.load("does-not-exist")
        self.assertIn("research-agent", str(ctx.exception))

    def test_caps_are_converted_without_floats(self):
        doc = pol.load("research-agent")
        policy = pol.policy_tuple(doc, now=NOW)
        self.assertEqual(policy[0], 20_000)       # 0.02
        self.assertEqual(policy[1], 250_000)      # 0.25
        self.assertEqual(policy[2], 2_000_000)    # 2.00
        self.assertEqual(policy[4], NOW + 168 * 3600)

    def test_a_zero_or_inverted_cap_is_rejected(self):
        doc = dict(pol.load("ci-bot"), perChargeCap="0.20", windowCap="0.10")
        with self.assertRaises(pol.PolicyError):
            pol.validate(doc)
        doc = dict(pol.load("ci-bot"), perChargeCap="0")
        with self.assertRaises(pol.PolicyError):
            pol.validate(doc)

    def test_more_than_six_decimals_is_rejected_rather_than_rounded(self):
        doc = dict(pol.load("ci-bot"), perChargeCap="0.0000001")
        with self.assertRaises(pol.PolicyError):
            pol.validate(doc)

    def test_label_must_fit_bytes32(self):
        doc = dict(pol.load("ci-bot"), label="x" * 33)
        with self.assertRaises(pol.PolicyError):
            pol.validate(doc)

    def test_missing_field_is_named(self):
        doc = dict(pol.load("ci-bot"))
        del doc["totalCap"]
        with self.assertRaises(pol.PolicyError) as ctx:
            pol.validate(doc)
        self.assertIn("totalCap", str(ctx.exception))

    def test_the_shipped_child_fits_under_its_parent(self):
        parent = pol.load("research-agent")
        child = pol.load("research-child")
        # the child is opened by the parent's key, so its version carries the parent id
        child = dict(child, parent=7)
        self.assertTrue(pol.fits_under(child, parent, now=NOW))
        self.assertEqual(pol.why_not_under(child, parent, now=NOW), [])

    def test_a_child_larger_than_its_parent_is_refused_with_the_number(self):
        parent = pol.load("research-agent")
        child = dict(pol.load("research-child"), parent=7, totalCap="9.00")
        self.assertFalse(pol.fits_under(child, parent, now=NOW))
        reasons = pol.why_not_under(child, parent, now=NOW)
        self.assertTrue(any("totalCap" in r for r in reasons))

    def test_a_child_cannot_outlive_its_parent(self):
        parent = pol.load("support-agent")
        child = dict(pol.load("research-child"), parent=3, expiresInHours=48)
        self.assertFalse(pol.fits_under(child, parent, now=NOW))
        self.assertTrue(any("expiresAt" in r for r in pol.why_not_under(child, parent, now=NOW)))

    def test_a_root_policy_fits_under_nothing(self):
        child = pol.load("research-agent")
        self.assertTrue(pol.fits_under(child, child, now=NOW))

    def test_open_session_args_follow_the_abi_order(self):
        doc = pol.load("support-agent")
        key, parent, policy, allow = pol.open_session_args(doc, "0x" + "11" * 20, now=NOW)
        self.assertEqual(key, "0x" + "11" * 20)
        self.assertEqual(parent, 0)
        self.assertEqual(len(policy), 7)
        self.assertIsInstance(policy[6], int)
        self.assertEqual(allow, [])

    def test_describe_reads_like_a_sentence(self):
        text = pol.describe(pol.load("ci-bot"))
        self.assertIn("per charge", text)
        self.assertIn("cannot delegate", text)


if __name__ == "__main__":
    unittest.main()
