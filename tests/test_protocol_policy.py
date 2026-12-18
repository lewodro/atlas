"""Facilitator policy: limits, allowlists and separately signed approvals."""

from __future__ import annotations

import json
import tempfile
import time
import unittest
from pathlib import Path

from protocol import keys
from protocol.payments.policy import (
    PolicyError,
    SpendingPolicy,
    make_approval,
    terms_hash,
)

TERMS = dict(amount=250_000, asset="Mint111", network="solana:abc",
             pay_to="PayToAddress111")


class LimitTests(unittest.TestCase):
    def test_per_transaction_limit(self):
        policy = SpendingPolicy(max_per_transaction=1000)
        self.assertTrue(policy.check(**{**TERMS, "amount": 1000})["ok"])
        refused = policy.check(**{**TERMS, "amount": 1001})
        self.assertFalse(refused["ok"])
        self.assertIn("per-transaction", refused["reasons"][0])

    def test_daily_limit_counts_prior_spend(self):
        policy = SpendingPolicy(daily_limit=5000)
        self.assertTrue(policy.check(**{**TERMS, "amount": 3000,
                                        "spent_today": 2000})["ok"])
        self.assertFalse(policy.check(**{**TERMS, "amount": 3000,
                                         "spent_today": 2001})["ok"])

    def test_allowlists(self):
        policy = SpendingPolicy(allowed_assets=("Mint111",),
                                allowed_networks=("solana:abc",),
                                allowed_recipients=("PayToAddress111",))
        self.assertTrue(policy.check(**TERMS)["ok"])
        for change, words in (({"asset": "Other"}, "asset"),
                              ({"network": "solana:def"}, "network"),
                              ({"pay_to": "Someone"}, "recipient")):
            result = policy.check(**{**TERMS, **change})
            self.assertFalse(result["ok"])
            self.assertIn(words, result["reasons"][0])

    def test_negative_amounts_are_rejected(self):
        with self.assertRaises(PolicyError):
            SpendingPolicy().check(**{**TERMS, "amount": -1})
        with self.assertRaises(PolicyError):
            SpendingPolicy().check(**{**TERMS, "amount": True})


class ApprovalTests(unittest.TestCase):
    def setUp(self):
        self.approver = keys.Keypair.generate()
        self.policy = SpendingPolicy(require_approval=True,
                                     approver_public_key=self.approver.public_key)
        self.expires = int(time.time()) + 300

    def _approval(self, **overrides):
        fields = dict(TERMS, expires_at=self.expires)
        fields.update(overrides)
        return make_approval(self.approver, **fields)

    def test_valid_approval(self):
        result = self.policy.check(**TERMS, approval=self._approval())
        self.assertTrue(result["ok"], result)
        self.assertTrue(result["approval"]["ok"])

    def test_missing_approval_is_refused(self):
        result = self.policy.check(**TERMS)
        self.assertFalse(result["ok"])
        self.assertIn("requires an operator approval", result["reasons"][0])

    def test_approval_is_bound_to_terms(self):
        approval = self._approval(amount=1)
        result = self.policy.check(**TERMS, approval=approval)
        self.assertFalse(result["ok"])
        self.assertIn("amount", result["reasons"][0])

    def test_expired_approval_is_refused(self):
        approval = self._approval(expires_at=int(time.time()) - 1)
        result = self.policy.check(**TERMS, approval=approval)
        self.assertFalse(result["ok"])
        self.assertIn("expired", result["reasons"][0])

    def test_approval_from_another_key_is_refused(self):
        approval = make_approval(keys.Keypair.generate(), **TERMS,
                                 expires_at=self.expires)
        result = self.policy.check(**TERMS, approval=approval)
        self.assertFalse(result["ok"])
        self.assertIn("different key", result["reasons"][0])

    def test_tampered_approval_is_refused(self):
        approval = self._approval()
        approval["amount"] = approval["amount"] * 2
        result = self.policy.check(**{**TERMS, "amount": approval["amount"]},
                                   approval=approval)
        self.assertFalse(result["ok"])
        self.assertIn("signature", result["reasons"][0])

    def test_approval_carries_only_public_material(self):
        approval = self._approval()
        text = json.dumps(approval)
        self.assertNotIn("PRIVATE", text)
        self.assertEqual(approval["approver"], self.approver.public_key)
        self.assertEqual(approval["terms_sha256"], terms_hash(**TERMS))

    def test_policy_round_trips_through_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "policy.json"
            path.write_text(json.dumps(self.policy.to_dict()))
            loaded = SpendingPolicy.load(path)
            self.assertEqual(loaded, self.policy)

    def test_malformed_policy_is_rejected(self):
        for bad in ({"max_per_transaction": -5}, {"daily_limit": "10"},
                    {"allowed_assets": "Mint"}, {"max_per_transaction": True}):
            with self.assertRaises(PolicyError):
                SpendingPolicy.from_dict(bad)


if __name__ == "__main__":
    unittest.main()
