"""x402 v1 payment scheme for HTTP services, Solana ``exact``.

Wire format follows the published v1 specification; no extensions are
invented:

* a paid resource answers ``402`` with
  ``{"x402Version": 1, "error": ..., "accepts": [PaymentRequirements]}``;
* the client retries with a base64 ``X-PAYMENT`` header carrying
  ``{x402Version, scheme, network, payload}``;
* a facilitator exposes ``POST /verify`` and ``POST /settle``.

The Solana ``exact`` scheme requires exactly one ``TransferChecked`` of the
required amount of the required mint to an account owned by ``payTo``. The
client signs as the token owner and leaves the fee-payer signature slot empty;
the facilitator fills it only after verification succeeds.

Limitations are stated rather than hidden: this facilitator supports legacy
and v0 transactions *without* address-table lookups, and a single transfer
instruction (plus an optional compute-budget price). Anything else is refused
with an explicit reason.
"""

from __future__ import annotations

import base64
import json
import time

from ..encoding import b58encode, b64decode, b64encode
from . import svm
from .models import PaymentError, WrongNetwork
from .verify import SOLANA_GENESIS, JsonRpc, _solana_network_check

X402_VERSION = 1
SCHEME = "exact"
COMPUTE_BUDGET = "ComputeBudget111111111111111111111111111111"


def caip2_network(network: str, genesis: str | None = None) -> str:
    if genesis:
        return f"solana:{genesis}"
    from .verify import SOLANA_NETWORKS, canonical_network
    canonical = canonical_network(network)
    _cluster, _url, digest = SOLANA_NETWORKS[canonical]
    if not digest:
        raise PaymentError(
            f"cannot form a CAIP-2 id for {network!r} without its genesis hash"
        )
    return f"solana:{digest}"


def network_from_caip2(value: str) -> tuple[str, str]:
    namespace, _, reference = (value or "").partition(":")
    if namespace != "solana" or not reference:
        raise WrongNetwork(f"unsupported x402 network: {value!r}")
    name = SOLANA_GENESIS.get(reference, "localnet")
    return name, reference


def requirements(*, amount: int, asset: str, pay_to: str, resource: str,
                 network: str, fee_payer: str, description: str = "",
                 mime_type: str = "application/json", timeout_seconds: int = 60,
                 genesis: str | None = None) -> dict:
    if not isinstance(amount, int) or isinstance(amount, bool) or amount <= 0:
        raise PaymentError("x402 amounts are positive integers in atomic units")
    return {
        "scheme": SCHEME,
        "network": caip2_network(network, genesis),
        "maxAmountRequired": str(amount),
        "resource": resource,
        "description": description,
        "mimeType": mime_type,
        "payTo": pay_to,
        "maxTimeoutSeconds": int(timeout_seconds),
        "asset": asset,
        "extra": {"feePayer": fee_payer},
    }


def challenge(error: str, accepts: list[dict]) -> dict:
    return {"x402Version": X402_VERSION, "error": error, "accepts": accepts}


def parse_header(header: str) -> dict:
    try:
        payload = json.loads(b64decode(header.strip()))
    except Exception as exc:
        raise PaymentError(f"X-PAYMENT is not base64 JSON: {exc}") from exc
    if payload.get("x402Version") != X402_VERSION:
        raise PaymentError(f"unsupported x402Version: {payload.get('x402Version')!r}")
    if not payload.get("scheme") or not payload.get("network"):
        raise PaymentError("X-PAYMENT needs scheme and network")
    if not isinstance(payload.get("payload"), dict):
        raise PaymentError("X-PAYMENT needs a payload object")
    return payload


def encode_header(scheme: str, network: str, payload: dict) -> str:
    return b64encode(json.dumps({
        "x402Version": X402_VERSION, "scheme": scheme,
        "network": network, "payload": payload,
    }, separators=(",", ":")).encode())


def _account_owner(rpc: JsonRpc, address: str) -> dict:
    result = rpc.call("getAccountInfo", [address, {"encoding": "jsonParsed",
                                                   "commitment": "confirmed"}])
    value = (result or {}).get("value")
    if not value:
        raise PaymentError(f"token account {address} does not exist")
    return value


def verify(payment: dict, required: dict, *, rpc: JsonRpc | None = None,
           account_lookup=None) -> dict:
    """Return ``{"isValid": bool, "invalidReason"?: str, "payer"?: str}``."""
    def invalid(reason: str) -> dict:
        return {"isValid": False, "invalidReason": reason}

    try:
        if payment.get("scheme") != required.get("scheme"):
            return invalid("scheme mismatch")
        if payment.get("network") != required.get("network"):
            return invalid("network mismatch")
        network, genesis = network_from_caip2(required["network"])
        if rpc is None:
            from .verify import solana_rpc
            rpc = solana_rpc(network)
        _solana_network_check(rpc, genesis)
        raw = b64decode(payment.get("payload", {}).get("transaction", ""))
        transaction = svm.decode(raw)
        if transaction.has_lookups:
            return invalid("address-table lookups are not supported")
        fee_payer = (required.get("extra") or {}).get("feePayer")
        if not fee_payer:
            return invalid("requirements are missing extra.feePayer")
        if transaction.fee_payer != fee_payer:
            return invalid("transaction fee payer does not match the facilitator")

        amount = int(required["maxAmountRequired"])
        mint = required["asset"]
        pay_to = required["payTo"]
        transfers = []
        for instruction in transaction.instructions:
            if instruction.program_id == COMPUTE_BUDGET:
                continue
            if instruction.program_id in (svm.TOKEN_PROGRAM, svm.TOKEN_2022_PROGRAM):
                try:
                    transfers.append(svm.transfer_checked(instruction))
                except svm.SvmError as exc:
                    return invalid(f"unsupported token instruction: {exc}")
            else:
                return invalid(f"unsupported instruction from {instruction.program_id}")
        if len(transfers) != 1:
            return invalid(f"expected exactly one TransferChecked, found {len(transfers)}")
        transfer = transfers[0]
        if transfer["mint"] != mint:
            return invalid("transfer mint does not match the required asset")
        if transfer["amount"] != amount:
            return invalid(
                f"transfer amount {transfer['amount']} does not equal required {amount}"
            )

        lookup = account_lookup or (lambda address: _account_owner(rpc, address))
        destination = lookup(transfer["destination"])
        info = (destination.get("data") or {}).get("parsed", {}).get("info", {})
        if info.get("mint") != mint:
            return invalid("destination token account holds a different mint")
        if info.get("owner") != pay_to:
            return invalid("destination token account is not owned by payTo")

        signers = svm.signed_by(transaction)
        empty = [key for key, state in signers.items() if state == "empty"]
        if empty != [transaction.fee_payer]:
            return invalid("only the fee-payer slot may be unsigned")
        if any(state == "invalid" for state in signers.values()):
            return invalid("a signature does not verify against the message")
        payer = info.get("owner")
        if signers.get(transfer["owner"]) != "valid":
            return invalid("the token owner did not sign the transfer")
        if payer != transfer["owner"]:
            return invalid("destination owner and transfer owner differ")

        validity = rpc.call("isBlockhashValid", [
            transaction.blockhash, {"commitment": "confirmed"},
        ])
        if not (validity or {}).get("value"):
            return invalid("recent blockhash has expired; rebuild the payment")
        return {"isValid": True, "payer": payer,
                "mint": mint, "amount": amount,
                "transaction_hash": svm.message_hash(raw),
                "network": required["network"]}
    except (PaymentError, svm.SvmError, KeyError, ValueError) as exc:
        return invalid(str(exc))


def settle(payment: dict, required: dict, *, signer, rpc: JsonRpc | None = None,
           account_lookup=None, confirm: bool = True, policy=None,
           approval: dict | None = None, spent_today: int = 0) -> dict:
    """Verify, apply operator policy, co-sign as fee payer, broadcast, confirm.

    ``policy`` is optional. When supplied it is evaluated after verification
    and before any signature is produced, so a refused payment is never
    broadcast.
    """
    checked = verify(payment, required, rpc=rpc, account_lookup=account_lookup)
    if not checked.get("isValid"):
        return {"success": False, "errorReason": checked.get("invalidReason", "invalid"),
                "network": required.get("network")}
    if policy is not None:
        decision = policy.check(
            amount=int(required["maxAmountRequired"]), asset=required["asset"],
            network=required["network"], pay_to=required["payTo"],
            spent_today=spent_today, approval=approval,
        )
        if not decision["ok"]:
            return {"success": False,
                    "errorReason": "policy refused: " + "; ".join(decision["reasons"]),
                    "network": required.get("network"), "policy": decision}
    network, _genesis = network_from_caip2(required["network"])
    if rpc is None:
        from .verify import solana_rpc
        rpc = solana_rpc(network)
    raw = b64decode(payment["payload"]["transaction"])
    transaction = svm.decode(raw)
    try:
        signed = svm.fill_fee_payer(transaction, signer)
    except svm.SvmError as exc:
        return {"success": False, "errorReason": str(exc),
                "network": required.get("network")}
    signature = rpc.call("sendTransaction", [
        b64encode(signed),
        {"encoding": "base64", "preflightCommitment": "confirmed"},
    ])
    status = "submitted"
    if confirm:
        for _ in range(30):
            result = rpc.call("getSignatureStatuses", [
                [signature], {"searchTransactionHistory": True},
            ])
            entry = ((result or {}).get("value") or [None])[0]
            if entry and entry.get("err"):
                return {"success": False, "errorReason": f"transaction failed: {entry['err']}",
                        "transaction": signature, "network": required.get("network")}
            if entry and (entry.get("confirmationStatus") in ("confirmed", "finalized")):
                status = entry["confirmationStatus"]
                break
            time.sleep(1.0)
    return {
        "success": True,
        "transaction": signature,
        "network": required.get("network"),
        "payer": checked.get("payer"),
        "status": status,
    }


def build_payment(*, payer_key, source_token_account: str, mint: str, destination: str,
                  amount: int, decimals: int, blockhash: str,
                  facilitator: str) -> dict:
    """Client side: build the payment and sign as the token owner."""
    raw = svm.build_transfer_checked(
        fee_payer=facilitator, payer=payer_key.address, source=source_token_account,
        mint=mint, destination=destination, amount=amount, decimals=decimals,
        blockhash=blockhash,
    )
    transaction = svm.decode(raw)
    slot = transaction.keys.index(payer_key.address)
    signed = svm.sign_slot(transaction, slot, payer_key)
    return {
        "transaction": b64encode(signed),
        "transaction_hash": svm.message_hash(signed),
        "fee_payer": facilitator,
        "payer": payer_key.address,
    }
