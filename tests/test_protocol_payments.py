"""Invoice store, state machine and settlement verifier tests.

The verifiers are exercised against canned node responses with the exact
shapes returned by ``getTransaction`` (Solana), ``eth_getTransactionReceipt``
(Ethereum) and ``getrawtransaction`` (Bitcoin). Network, asset, recipient and
amount mismatches must fail before the store is touched.
"""

from __future__ import annotations

import copy
import os
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path

from protocol.payments import models, store, svm, verify
from protocol.payments.models import PaymentError, Verification

SOL_KEY = "BMuoKq6t9STyhw5MeUfF9kYV6GKycCiSZJtafUyySajn"
DEVNET_GENESIS = "EtWTRABZaYq6iMfeYKouRu166VU2xqa1"


class FakeRpc:
    def __init__(self, responses: dict):
        self.responses = responses
        self.calls: list[tuple] = []

    def call(self, method, params=None):
        self.calls.append((method, params))
        if method not in self.responses:
            raise AssertionError(f"unexpected RPC call: {method}")
        value = self.responses[method]
        return copy.deepcopy(value(params) if callable(value) else value)


def _store(tmp: str) -> store.InvoiceStore:
    return store.InvoiceStore(Path(tmp) / "payments.db")


def _invoice(db, **overrides):
    fields = dict(service="inference", amount=1000, asset="SOL", network="devnet",
                  pay_to=SOL_KEY)
    fields.update(overrides)
    return db.create(**fields)


class LifecycleTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = _store(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_create_and_read(self):
        invoice = _invoice(self.db)
        self.assertTrue(invoice.id.startswith("inv_"))
        self.assertEqual(invoice.status, "open")
        loaded = self.db.get(invoice.id)
        self.assertEqual(loaded.amount, 1000)
        self.assertEqual(loaded.remaining, 1000)
        self.assertEqual(self.db.events(invoice.id)[0]["kind"], "created")

    def test_amounts_must_be_positive_integers(self):
        for bad in (0, -1, 1.5, True, "1000"):
            with self.assertRaises(PaymentError):
                _invoice(self.db, amount=bad)

    def test_payment_settles_once_and_records_evidence(self):
        invoice = _invoice(self.db)
        result = self.db.record_settlement(
            invoice.id,
            Verification(amount=1000, asset="SOL", pay_to=SOL_KEY, payer="payer",
                         confirmations=32, block="123",
                         evidence={"tx": "sig-1", "chain": "solana"}),
            "devnet", "sig-1",
        )
        self.assertTrue(result["settled"])
        self.assertEqual(result["invoice"]["status"], "paid")
        settlements = self.db.settlements(invoice.id)
        self.assertEqual(len(settlements), 1)
        self.assertEqual(settlements[0]["confirmations"], 32)

    def test_same_transaction_cannot_settle_twice_or_pay_two_invoices(self):
        first = _invoice(self.db)
        second = _invoice(self.db)
        evidence = Verification(amount=1000, asset="SOL", pay_to=SOL_KEY)
        self.db.record_settlement(first.id, evidence, "devnet", "sig-replay")
        with self.assertRaises(models.DuplicateSettlement):
            self.db.record_settlement(first.id, evidence, "devnet", "sig-replay")
        with self.assertRaises(models.DuplicateSettlement):
            self.db.record_settlement(second.id, evidence, "devnet", "sig-replay")
        self.assertEqual(self.db.get(first.id).paid_amount, 1000)
        self.assertEqual(self.db.get(second.id).status, "open")

    def test_underpayment_stays_open_with_the_remainder(self):
        invoice = _invoice(self.db, amount=1000)
        result = self.db.record_settlement(
            invoice.id, Verification(amount=400, asset="SOL", pay_to=SOL_KEY),
            "devnet", "sig-part",
        )
        self.assertFalse(result["settled"])
        self.assertEqual(result["remaining"], 600)
        self.assertEqual(result["invoice"]["status"], "open")

    def test_partial_payments_add_up(self):
        invoice = _invoice(self.db, amount=1000)
        for index, amount in enumerate((400, 600)):
            result = self.db.record_settlement(
                invoice.id, Verification(amount=amount, asset="SOL", pay_to=SOL_KEY),
                "devnet", f"sig-{index}",
            )
        self.assertTrue(result["settled"])
        self.assertEqual(result["invoice"]["paid_amount"], 1000)

    def test_wrong_asset_network_or_recipient_is_refused(self):
        invoice = _invoice(self.db)
        for verification, network in (
            (Verification(amount=1000, asset="USDC", pay_to=SOL_KEY), "devnet"),
            (Verification(amount=1000, asset="SOL", pay_to=SOL_KEY), "localnet"),
            (Verification(amount=1000, asset="SOL", pay_to="other"), "devnet"),
        ):
            with self.assertRaises(PaymentError):
                self.db.record_settlement(invoice.id, verification, network, "sig-x")
        self.assertEqual(self.db.get(invoice.id).paid_amount, 0)

    def test_claim_is_atomic_under_concurrency(self):
        invoice = _invoice(self.db)
        self.db.record_settlement(
            invoice.id, Verification(amount=1000, asset="SOL", pay_to=SOL_KEY),
            "devnet", "sig-claim",
        )
        results = []

        def worker(name):
            results.append(self.db.claim(invoice.id, name))

        threads = [threading.Thread(target=worker, args=(f"worker-{i}",)) for i in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        winners = [row for row in results if row.get("claimed")]
        self.assertEqual(len(winners), 1)
        self.assertEqual(self.db.get(invoice.id).status, "working")

    def test_fulfil_requires_claim_and_matching_worker(self):
        invoice = _invoice(self.db)
        self.db.record_settlement(
            invoice.id, Verification(amount=1000, asset="SOL", pay_to=SOL_KEY),
            "devnet", "sig-f")
        with self.assertRaises(PaymentError):
            self.db.fulfil(invoice.id)
        self.db.claim(invoice.id, "worker-a")
        with self.assertRaises(PaymentError):
            self.db.fulfil(invoice.id, worker="worker-b")
        done = self.db.fulfil(invoice.id, worker="worker-a", result={"ok": True})
        self.assertEqual(done.status, "fulfilled")
        with self.assertRaises(PaymentError):
            self.db.fulfil(invoice.id, worker="worker-a")

    def test_failed_delivery_is_explicit_and_terminal(self):
        invoice = _invoice(self.db)
        self.db.record_settlement(
            invoice.id, Verification(amount=1000, asset="SOL", pay_to=SOL_KEY),
            "devnet", "sig-fail")
        with self.assertRaises(PaymentError):
            self.db.fail(invoice.id, "")
        failed = self.db.fail(invoice.id, "inference job crashed")
        self.assertEqual(failed.status, "failed")
        self.assertEqual(failed.failure_reason, "inference job crashed")
        with self.assertRaises(PaymentError):
            self.db.claim(invoice.id, "worker")
        with self.assertRaises(PaymentError):
            self.db.fulfil(invoice.id)

    def test_expiry_only_applies_to_unpaid_invoices(self):
        expired = _invoice(self.db, expires_at="2000-01-01T00:00:00Z")
        self.assertEqual(self.db.expire(expired.id).status, "expired")
        paid = _invoice(self.db, expires_at="2000-01-01T00:00:00Z")
        self.db.record_settlement(
            paid.id, Verification(amount=1000, asset="SOL", pay_to=SOL_KEY),
            "devnet", "sig-exp")
        with self.assertRaises(PaymentError):
            self.db.expire(paid.id)

    def test_late_payment_on_expired_invoice_is_refused(self):
        expired = _invoice(self.db, expires_at="2000-01-01T00:00:00Z")
        self.db.expire(expired.id)
        with self.assertRaises(PaymentError):
            self.db.record_settlement(
                expired.id, Verification(amount=1000, asset="SOL", pay_to=SOL_KEY),
                "devnet", "sig-late")

    def test_state_survives_reopen(self):
        invoice = _invoice(self.db)
        self.db.record_settlement(
            invoice.id, Verification(amount=1000, asset="SOL", pay_to=SOL_KEY),
            "devnet", "sig-persist")
        reopened = _store(self.tmp.name)
        loaded = reopened.get(invoice.id)
        self.assertEqual(loaded.status, "paid")
        self.assertEqual(len(reopened.settlements(invoice.id)), 1)

    def test_schema_rejects_a_second_row_for_the_same_transaction(self):
        invoice = _invoice(self.db)
        self.db.record_settlement(
            invoice.id, Verification(amount=1000, asset="SOL", pay_to=SOL_KEY),
            "devnet", "sig-unique")
        with self.assertRaises(sqlite3.IntegrityError):
            with self.db.connect() as connection:
                connection.execute(
                    "INSERT INTO settlements(invoice_id, network, tx, amount, asset, "
                    "pay_to, observed_at) VALUES (?,?,?,?,?,?,?)",
                    (invoice.id, "solana-devnet", "sig-unique", 1, "SOL", SOL_KEY,
                     models.utc_now()),
                )


class SolanaVerifierTests(unittest.TestCase):
    def _invoice(self, **overrides):
        fields = dict(id="inv_test", service="inference", amount=1_000_000,
                      asset="SOL", network="devnet", pay_to=SOL_KEY)
        fields.update(overrides)
        return models.Invoice(**fields)

    def _rpc(self, amount=1_000_000, genesis=DEVNET_GENESIS, destination=SOL_KEY):
        result = {
            "slot": 42,
            "meta": {"err": None, "preTokenBalances": [], "postTokenBalances": []},
            "transaction": {"message": {
                "accountKeys": [{"pubkey": "payer-key"}],
                "instructions": [{
                    "program": "system", "programId": verify.SYSTEM_PROGRAM,
                    "parsed": {"type": "transfer", "info": {
                        "source": "payer-key", "destination": destination,
                        "lamports": amount}},
                }],
            }},
        }
        return FakeRpc({
            "getGenesisHash": genesis,
            "getTransaction": result,
            "getSignatureStatuses": {"value": [{
                "confirmationStatus": "finalized", "confirmations": None, "err": None,
            }]},
        })

    def test_valid_solana_transfer(self):
        result = verify.verify_solana(self._invoice(), "sig", rpc=self._rpc())
        self.assertEqual(result.amount, 1_000_000)
        self.assertEqual(result.asset, "SOL")
        self.assertEqual(result.payer, "payer-key")
        self.assertGreaterEqual(result.confirmations, 1)

    def test_wrong_genesis_is_refused(self):
        rpc = self._rpc(genesis="5eykt4UsFv8P8NJdTREpY1vzqKqZKvdpKuc147dw2N9d")
        with self.assertRaises(models.WrongNetwork):
            verify.verify_solana(self._invoice(), "sig", rpc=rpc)

    def test_transfer_to_another_address_is_refused(self):
        with self.assertRaises(PaymentError):
            verify.verify_solana(self._invoice(), "sig",
                                 rpc=self._rpc(destination="someone-else"))

    def test_underpayment_is_refused(self):
        with self.assertRaises(PaymentError) as raised:
            verify.verify_solana(self._invoice(), "sig", rpc=self._rpc(amount=10))
        self.assertIn("underpayment", str(raised.exception))

    def test_failed_transaction_is_refused(self):
        rpc = self._rpc()
        rpc.responses["getTransaction"]["meta"]["err"] = {"InstructionError": [0, "x"]}
        with self.assertRaises(PaymentError):
            verify.verify_solana(self._invoice(), "sig", rpc=rpc)

    def test_spl_token_delta_must_reach_pay_to(self):
        invoice = self._invoice(asset="Mint1111111111111111111111111111111111111111",
                                amount=500)
        result = {
            "slot": 7, "meta": {
                "err": None,
                "preTokenBalances": [{"accountIndex": 2, "mint": invoice.asset,
                                      "owner": SOL_KEY,
                                      "uiTokenAmount": {"amount": "100"}}],
                "postTokenBalances": [{"accountIndex": 2, "mint": invoice.asset,
                                       "owner": SOL_KEY,
                                       "uiTokenAmount": {"amount": "600"}}],
            },
            "transaction": {"message": {
                "accountKeys": [{"pubkey": "payer"}],
                "instructions": [{
                    "program": "spl-token", "programId": verify.TOKEN_PROGRAM,
                    "parsed": {"type": "transferChecked", "info": {
                        "mint": invoice.asset, "destination": "ata"}},
                }],
            }},
        }
        rpc = FakeRpc({"getGenesisHash": DEVNET_GENESIS, "getTransaction": result,
                       "getSignatureStatuses": {"value": [{"confirmationStatus":
                                                           "confirmed",
                                                           "confirmations": 4}]}})
        verified = verify.verify_solana(invoice, "sig", rpc=rpc)
        self.assertEqual(verified.amount, 500)
        self.assertEqual(verified.asset, invoice.asset)


class EthereumVerifierTests(unittest.TestCase):
    def _invoice(self, asset="ETH", amount=10**18, network="local"):
        return models.Invoice(id="inv_e", service="x", amount=amount, asset=asset,
                              network=network, pay_to="0x" + "ab" * 20)

    def _rpc(self, value=10**18, to=None, logs=None):
        return FakeRpc({
            "eth_chainId": hex(31337),
            "eth_blockNumber": hex(100),
            "eth_getTransactionReceipt": {
                "status": "0x1", "blockNumber": hex(90), "logs": logs or [],
            },
            "eth_getTransactionByHash": {
                "from": "0x" + "cd" * 20,
                "to": to or "0x" + "ab" * 20,
                "value": hex(value),
            },
        })

    def test_native_transfer(self):
        result = verify.verify_ethereum(self._invoice(), "0xtx", rpc=self._rpc())
        self.assertEqual(result.amount, 10**18)
        self.assertEqual(result.confirmations, 11)
        self.assertEqual(result.payer, "0x" + "cd" * 20)

    def test_wrong_chain_is_refused(self):
        rpc = self._rpc()
        rpc.responses["eth_chainId"] = hex(1)
        with self.assertRaises(models.WrongNetwork):
            verify.verify_ethereum(self._invoice(), "0xtx", rpc=rpc)

    def test_reverted_transaction_is_refused(self):
        rpc = self._rpc()
        rpc.responses["eth_getTransactionReceipt"]["status"] = "0x0"
        with self.assertRaises(PaymentError):
            verify.verify_ethereum(self._invoice(), "0xtx", rpc=rpc)

    def test_wrong_recipient_is_refused(self):
        rpc = self._rpc(to="0x" + "ee" * 20)
        with self.assertRaises(PaymentError):
            verify.verify_ethereum(self._invoice(), "0xtx", rpc=rpc)

    def test_erc20_transfer_log(self):
        token = "0x" + "11" * 20
        invoice = self._invoice(asset=token, amount=5000)
        log = {
            "address": token,
            "topics": [
                "0x" + verify.ERC20_TRANSFER_TOPIC,
                "0x" + "00" * 32,
                "0x" + "00" * 12 + invoice.pay_to[2:],
            ],
            "data": hex(5000),
        }
        result = verify.verify_ethereum(invoice, "0xtx", rpc=self._rpc(logs=[log]))
        self.assertEqual(result.amount, 5000)
        self.assertEqual(result.asset, token)

    def test_erc20_to_wrong_address_yields_no_transfer(self):
        token = "0x" + "11" * 20
        invoice = self._invoice(asset=token, amount=5000)
        log = {
            "address": token,
            "topics": ["0x" + verify.ERC20_TRANSFER_TOPIC, "0x" + "00" * 32,
                       "0x" + "00" * 12 + "ee" * 20],
            "data": hex(5000),
        }
        with self.assertRaises(PaymentError):
            verify.verify_ethereum(invoice, "0xtx", rpc=self._rpc(logs=[log]))


class BitcoinVerifierTests(unittest.TestCase):
    def _invoice(self, amount=50_000):
        return models.Invoice(id="inv_b", service="x", amount=amount, asset="BTC",
                              network="regtest", pay_to="bcrt1qexample")

    def _rpc(self, sats=50_000, chain="regtest", address="bcrt1qexample"):
        return FakeRpc({
            "getblockchaininfo": {"chain": chain},
            "getrawtransaction": {
                "txid": "aa" * 32, "confirmations": 3, "blockhash": "bb" * 32,
                "vout": [
                    {"value": 0.0001, "scriptPubKey": {"address": "someone"}},
                    {"value": sats / 100_000_000,
                     "scriptPubKey": {"addresses": [address]}},
                ],
            },
        })

    def test_valid_bitcoin_output(self):
        result = verify.verify_bitcoin(self._invoice(), "aa" * 32, rpc=self._rpc())
        self.assertEqual(result.amount, 50_000)
        self.assertEqual(result.confirmations, 3)

    def test_wrong_chain_is_refused(self):
        with self.assertRaises(models.WrongNetwork):
            verify.verify_bitcoin(self._invoice(), "aa" * 32,
                                  rpc=self._rpc(chain="main"))

    def test_underpayment_is_refused(self):
        with self.assertRaises(PaymentError):
            verify.verify_bitcoin(self._invoice(), "aa" * 32, rpc=self._rpc(sats=10))


class SvmCodecTests(unittest.TestCase):
    def _built(self, amount=1000):
        from protocol import keys
        from protocol.encoding import b58encode
        payer = keys.Keypair.generate()
        facilitator = keys.Keypair.generate()
        blockhash = b58encode(b"\x00" * 32)
        raw = svm.build_transfer_checked(
            fee_payer=facilitator.address, payer=payer.address,
            source=b58encode(b"\x01" * 32),
            mint=b58encode(b"\x02" * 32),
            destination=b58encode(b"\x03" * 32),
            amount=amount, decimals=6, blockhash=blockhash,
        )
        return raw, payer, facilitator

    def test_round_trip_and_signature_slots(self):
        raw, payer, facilitator = self._built()
        transaction = svm.decode(raw)
        self.assertEqual(transaction.version, "v0")
        self.assertEqual(transaction.fee_payer, facilitator.address)
        self.assertEqual(transaction.required_signatures, 2)
        self.assertFalse(transaction.has_lookups)
        signed = svm.sign_slot(transaction, 1, payer)
        decoded = svm.decode(signed)
        states = svm.signed_by(decoded)
        self.assertEqual(states[facilitator.address], "empty")
        self.assertEqual(states[payer.address], "valid")
        transfer = svm.transfer_checked(decoded.instructions[0])
        self.assertEqual(transfer["amount"], 1000)
        self.assertEqual(transfer["decimals"], 6)

    def test_fee_payer_must_match(self):
        raw, _payer, _facilitator = self._built()
        from protocol import keys
        with self.assertRaises(svm.SvmError):
            svm.fill_fee_payer(svm.decode(raw), keys.Keypair.generate())

    def test_truncated_transaction_is_rejected(self):
        raw, _payer, _facilitator = self._built()
        with self.assertRaises(svm.SvmError):
            svm.decode(raw[:-5])


class ChainDispatchTests(unittest.TestCase):
    def test_chain_inference(self):
        self.assertEqual(verify.chain_of("devnet"), "solana")
        self.assertEqual(verify.chain_of("local"), "ethereum")
        self.assertEqual(verify.chain_of("regtest"), "bitcoin")
        with self.assertRaises(PaymentError):
            verify.chain_of("nope")


if __name__ == "__main__":
    unittest.main()
