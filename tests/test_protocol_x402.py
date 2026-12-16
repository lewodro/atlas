"""x402 v1 wire-format tests against a fake Solana node.

No network access. The facilitator must reject every mutation of a valid
payment: amount, mint, destination owner, fee payer, signatures and network.
"""

from __future__ import annotations

import base64
import copy
import json
import time
import unittest

from protocol import keys
from protocol.encoding import b58encode, b64encode
from protocol.payments import policy as policy_mod
from protocol.payments import svm, x402
from protocol.payments.verify import SOLANA_GENESIS

DEVNET_GENESIS = "EtWTRABZaYq6iMfeYKouRu166VU2xqa1"
MAINNET_GENESIS = "5eykt4UsFv8P8NJdTREpY1vzqKqZKvdpKuc147dw2N9d"
MINT = b58encode(b"\x02" * 32)
SOURCE = b58encode(b"\x01" * 32)
DESTINATION = b58encode(b"\x03" * 32)
BLOCKHASH = b58encode(b"\x00" * 32)


class FakeRpc:
    def __init__(self, genesis=DEVNET_GENESIS, send_signature="5xSentSignature"):
        self.genesis = genesis
        self.sent = []
        self.send_signature = send_signature

    def call(self, method, params=None):
        if method == "getGenesisHash":
            return self.genesis
        if method == "isBlockhashValid":
            return {"value": True}
        if method == "sendTransaction":
            self.sent.append(params[0])
            return self.send_signature
        if method == "getSignatureStatuses":
            return {"value": [{"confirmationStatus": "confirmed", "err": None}]}
        raise AssertionError(f"unexpected RPC call: {method}")


class X402Tests(unittest.TestCase):
    def setUp(self):
        self.payer = keys.Keypair.generate()
        self.facilitator = keys.Keypair.generate()
        self.rpc = FakeRpc()
        self.required = x402.requirements(
            amount=250_000, asset=MINT, pay_to=self.payer.address,
            resource="http://127.0.0.1:8765/v1/agent/inference",
            network="devnet", fee_payer=self.facilitator.address,
            description="Atlas inference call", timeout_seconds=60,
        )

    def _payment(self, amount=250_000, pay_to=None):
        payment = x402.build_payment(
            payer_key=self.payer, source_token_account=SOURCE, mint=MINT,
            destination=DESTINATION, amount=amount, decimals=6,
            blockhash=BLOCKHASH, facilitator=self.facilitator.address,
        )
        return {"x402Version": 1, "scheme": "exact",
                "network": self.required["network"],
                "payload": {"transaction": payment["transaction"]}}

    def _lookup(self, owner=None, mint=MINT):
        def lookup(address):
            return {"data": {"parsed": {"info": {
                "mint": mint, "owner": owner or self.payer.address,
            }}}}
        return lookup

    def _verify(self, payment, **kwargs):
        return x402.verify(payment, self.required, rpc=self.rpc,
                           account_lookup=kwargs.pop("lookup", self._lookup()), **kwargs)

    def test_requirements_match_the_v1_shape(self):
        self.assertEqual(self.required["scheme"], "exact")
        self.assertEqual(self.required["network"], f"solana:{DEVNET_GENESIS}")
        self.assertEqual(self.required["maxAmountRequired"], "250000")
        self.assertIsInstance(self.required["maxAmountRequired"], str)
        self.assertEqual(self.required["extra"]["feePayer"], self.facilitator.address)
        challenge = x402.challenge("X-PAYMENT header is required", [self.required])
        self.assertEqual(challenge["x402Version"], 1)
        self.assertEqual(challenge["accepts"][0]["scheme"], "exact")

    def test_header_round_trip(self):
        payment = self._payment()
        header = x402.encode_header("exact", self.required["network"],
                                    payment["payload"])
        parsed = x402.parse_header(header)
        self.assertEqual(parsed["x402Version"], 1)
        self.assertEqual(parsed["network"], self.required["network"])
        self.assertIn("transaction", parsed["payload"])

    def test_bad_header_is_rejected(self):
        with self.assertRaises(Exception):
            x402.parse_header("not-base64")
        with self.assertRaises(Exception):
            x402.parse_header(b64encode(b'{"x402Version":2,"scheme":"exact",'
                                        b'"network":"solana:x","payload":{}}'))
        with self.assertRaises(Exception):
            x402.parse_header(b64encode(b'{"x402Version":1,"scheme":"exact",'
                                        b'"network":"solana:x","payload":[]}'))

    def test_valid_payment_verifies(self):
        result = self._verify(self._payment())
        self.assertTrue(result["isValid"], result)
        self.assertEqual(result["payer"], self.payer.address)
        self.assertEqual(result["amount"], 250_000)

    def test_amount_must_match_exactly(self):
        result = self._verify(self._payment(amount=249_999))
        self.assertFalse(result["isValid"])
        self.assertIn("amount", result["invalidReason"])

    def test_network_must_match(self):
        payment = self._payment()
        payment["network"] = "solana:5eykt4UsFv8P8NJdTREpY1vzqKqZKvdpKuc147dw2N9d"
        self.assertFalse(self._verify(payment)["isValid"])

    def test_rpc_must_be_on_the_chosen_network(self):
        self.rpc.genesis = MAINNET_GENESIS
        result = self._verify(self._payment())
        self.assertFalse(result["isValid"])
        self.assertIn("expected genesis", result["invalidReason"])

    def test_destination_owner_must_be_pay_to(self):
        result = self._verify(self._payment(), lookup=self._lookup(owner="someone"))
        self.assertFalse(result["isValid"])
        self.assertIn("owned", result["invalidReason"])

    def test_destination_mint_must_match(self):
        result = self._verify(self._payment(),
                              lookup=self._lookup(mint=b58encode(b"\x09" * 32)))
        self.assertFalse(result["isValid"])

    def test_fee_payer_must_be_the_facilitator(self):
        payment = x402.build_payment(
            payer_key=self.payer, source_token_account=SOURCE, mint=MINT,
            destination=DESTINATION, amount=250_000, decimals=6,
            blockhash=BLOCKHASH, facilitator=keys.Keypair.generate().address,
        )
        result = self._verify({"x402Version": 1, "scheme": "exact",
                               "network": self.required["network"],
                               "payload": {"transaction": payment["transaction"]}})
        self.assertFalse(result["isValid"])
        self.assertIn("fee payer", result["invalidReason"])

    def test_unsigned_payer_is_rejected(self):
        payment = x402.build_payment(
            payer_key=keys.Keypair.generate(), source_token_account=SOURCE,
            mint=MINT, destination=DESTINATION, amount=250_000, decimals=6,
            blockhash=BLOCKHASH, facilitator=self.facilitator.address,
        )
        # Replace the payer signature block with zeros.
        raw = bytearray(base64.b64decode(payment["transaction"]))
        raw[1 + 64:1 + 128] = b"\x00" * 64
        result = self._verify({"x402Version": 1, "scheme": "exact",
                               "network": self.required["network"],
                               "payload": {"transaction": b64encode(bytes(raw))}})
        self.assertFalse(result["isValid"])
        self.assertIn("unsigned", result["invalidReason"])

    def test_expired_blockhash_is_rejected(self):
        def rpc_call(method, params=None):
            if method == "getGenesisHash":
                return DEVNET_GENESIS
            if method == "isBlockhashValid":
                return {"value": False}
            raise AssertionError(method)
        original = self.rpc.call
        self.rpc.call = rpc_call
        try:
            result = self._verify(self._payment())
        finally:
            self.rpc.call = original
        self.assertFalse(result["isValid"])
        self.assertIn("blockhash", result["invalidReason"])

    def test_settle_fills_fee_payer_and_broadcasts(self):
        payment = self._payment()
        result = x402.settle(payment, self.required, signer=self.facilitator,
                             rpc=self.rpc, account_lookup=self._lookup())
        self.assertTrue(result["success"], result)
        self.assertEqual(result["transaction"], "5xSentSignature")
        self.assertEqual(len(self.rpc.sent), 1)
        signed = svm.decode(base64.b64decode(self.rpc.sent[0]))
        states = svm.signed_by(signed)
        self.assertEqual(states[self.facilitator.address], "valid")
        self.assertEqual(states[self.payer.address], "valid")

    def test_settle_refuses_an_invalid_payment(self):
        result = x402.settle(self._payment(amount=1), self.required,
                             signer=self.facilitator, rpc=self.rpc,
                             account_lookup=self._lookup())
        self.assertFalse(result["success"])
        self.assertEqual(self.rpc.sent, [])

    def test_policy_is_enforced_before_broadcast(self):
        policy = policy_mod.SpendingPolicy(max_per_transaction=1000)
        result = x402.settle(self._payment(), self.required, signer=self.facilitator,
                             rpc=self.rpc, account_lookup=self._lookup(),
                             policy=policy)
        self.assertFalse(result["success"])
        self.assertIn("policy refused", result["errorReason"])
        self.assertEqual(self.rpc.sent, [])

    def test_separately_signed_approval_allows_settlement(self):
        approver = keys.Keypair.generate()
        policy = policy_mod.SpendingPolicy(
            max_per_transaction=250_000, require_approval=True,
            approver_public_key=approver.public_key,
        )
        denied = x402.settle(self._payment(), self.required, signer=self.facilitator,
                             rpc=self.rpc, account_lookup=self._lookup(),
                             policy=policy)
        self.assertFalse(denied["success"])
        self.assertEqual(self.rpc.sent, [])
        approval = policy_mod.make_approval(
            approver, amount=250_000, asset=MINT, network=self.required["network"],
            pay_to=self.payer.address, expires_at=int(time.time()) + 60,
        )
        allowed = x402.settle(self._payment(), self.required, signer=self.facilitator,
                              rpc=self.rpc, account_lookup=self._lookup(),
                              policy=policy, approval=approval)
        self.assertTrue(allowed["success"], allowed)
        self.assertEqual(len(self.rpc.sent), 1)

    def test_transaction_hash_is_deterministic(self):
        first = self._payment()
        second = self._payment()
        self.assertEqual(first["payload"]["transaction"], second["payload"]["transaction"])


if __name__ == "__main__":
    unittest.main()
