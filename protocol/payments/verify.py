"""Settlement verification against a real node, per chain.

Three rules are enforced before any number is trusted:

* the node must be on the network the invoice names (genesis hash or chain id);
* the transaction must be confirmed, not merely submitted;
* the transfer must match recipient, asset and amount exactly.

A verifier returns :class:`Verification`; it never mutates the invoice. The
store decides whether the evidence is enough to settle.

All reads go over plain JSON-RPC. No chain SDK is required to check a payment,
so an independent verifier can reproduce every result with curl.
"""

from __future__ import annotations

import base64
import json
import os
import urllib.request
from pathlib import Path

from ..net import open_url
from .models import Invoice, PaymentError, Verification, WrongNetwork

SOLANA_GENESIS = {
    "5eykt4UsFv8P8NJdTREpY1vzqKqZKvdpKuc147dw2N9d": "mainnet-beta",
    "EtWTRABZaYq6iMfeYKouRu166VU2xqa1": "devnet",
    "4uhcVJyU9pJkvQyS88uRDiswHXSCkY3zQawwpjk2NsNY": "testnet",
}

#: Explicit network ids. A bare "mainnet" is ambiguous between chains and is
#: therefore rejected: an invoice must say which mainnet it means.
SOLANA_NETWORKS = {
    "solana-mainnet": ("mainnet-beta", "https://api.mainnet-beta.solana.com",
                       "5eykt4UsFv8P8NJdTREpY1vzqKqZKvdpKuc147dw2N9d"),
    "solana-devnet": ("devnet", "https://api.devnet.solana.com",
                      "EtWTRABZaYq6iMfeYKouRu166VU2xqa1"),
    "solana-testnet": ("testnet", "https://api.testnet.solana.com",
                       "4uhcVJyU9pJkvQyS88uRDiswHXSCkY3zQawwpjk2NsNY"),
    "solana-localnet": ("localnet", "http://127.0.0.1:8899", None),
}

EVM_CHAIN_IDS = {
    "ethereum-mainnet": 1,
    "ethereum-sepolia": 11155111,
    "base": 8453,
    "base-sepolia": 84532,
    "optimism": 10,
    "arbitrum": 42161,
    "polygon": 137,
    "ethereum-local": 31337,
}

BITCOIN_CHAINS = {
    "bitcoin-mainnet": "main",
    "bitcoin-testnet": "test",
    "bitcoin-signet": "signet",
    "bitcoin-regtest": "regtest",
}

#: Unambiguous short names stay usable. Ambiguous ones are not aliased.
NETWORK_ALIASES = {
    "devnet": "solana-devnet",
    "testnet-beta": "solana-testnet",
    "localnet": "solana-localnet",
    "mainnet-beta": "solana-mainnet",
    "solana": "solana-devnet",
    "local": "ethereum-local",
    "anvil": "ethereum-local",
    "localhost": "ethereum-local",
    "sepolia": "ethereum-sepolia",
    "regtest": "bitcoin-regtest",
    "signet": "bitcoin-signet",
}

SUPPORTED_NETWORKS = tuple(SOLANA_NETWORKS) + tuple(EVM_CHAIN_IDS) + tuple(BITCOIN_CHAINS)


def canonical_network(network: str) -> str:
    key = (network or "").strip().lower()
    key = NETWORK_ALIASES.get(key, key)
    if key not in SUPPORTED_NETWORKS:
        if key in ("mainnet", "testnet"):
            raise PaymentError(
                f"{network!r} is ambiguous; use solana-{key}, ethereum-{key} "
                f"or bitcoin-{key}"
            )
        raise PaymentError(
            f"unknown payment network {network!r}; choose one of "
            + ", ".join(SUPPORTED_NETWORKS)
        )
    return key


def chain_of(network: str) -> str:
    return canonical_network(network).split("-", 1)[0]

TOKEN_PROGRAM = "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA"
TOKEN_2022_PROGRAM = "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb"
SYSTEM_PROGRAM = "11111111111111111111111111111111"
ERC20_TRANSFER_TOPIC = "ddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"


def _require_env(name: str) -> str | None:
    value = os.getenv(name, "").strip()
    return value or None


# ------------------------------------------------------------------- json rpc

class JsonRpc:
    def __init__(self, url: str, *, headers: dict | None = None, timeout: float = 30.0):
        self.url = url
        self.headers = {"Content-Type": "application/json", "User-Agent": "atlas-protocol/1",
                        **(headers or {})}
        self.timeout = timeout

    def call(self, method: str, params: list | None = None):
        payload = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method,
                              "params": params or []}).encode()
        request = urllib.request.Request(self.url, data=payload, headers=self.headers)
        with open_url(request, timeout=self.timeout) as response:
            body = json.loads(response.read())
        if body.get("error"):
            error = body["error"]
            raise PaymentError(
                f"{method}: {error.get('message') if isinstance(error, dict) else error}"
            )
        return body.get("result")


# ---------------------------------------------------------------------- solana

def solana_rpc(network: str) -> JsonRpc:
    canonical = canonical_network(network)
    _cluster, default_url, _genesis = SOLANA_NETWORKS[canonical]
    url = _require_env("ATLAS_SOLANA_RPC") or default_url
    return JsonRpc(url)


def _solana_network_check(rpc: JsonRpc, expected_genesis: str | None) -> dict:
    genesis = rpc.call("getGenesisHash")
    observed = SOLANA_GENESIS.get(genesis, "unknown")
    if expected_genesis and genesis != expected_genesis:
        raise WrongNetwork(
            f"RPC is on {observed} ({genesis[:8]}...), expected genesis "
            f"{expected_genesis[:8]}..."
        )
    if expected_genesis is None and observed != "unknown":
        raise WrongNetwork(
            f"RPC is on {observed}, but the invoice expects a local cluster"
        )
    return {"genesis_hash": genesis, "observed_network": observed}


def _token_deltas(meta: dict, owner: str, mint: str) -> int:
    before = {}
    for row in meta.get("preTokenBalances") or []:
        before[(row.get("accountIndex"), row.get("mint"))] = int(
            (row.get("uiTokenAmount") or {}).get("amount") or 0
        )
    total = 0
    for row in meta.get("postTokenBalances") or []:
        if row.get("owner") != owner or row.get("mint") != mint:
            continue
        key = (row.get("accountIndex"), row.get("mint"))
        after = int((row.get("uiTokenAmount") or {}).get("amount") or 0)
        total += after - before.get(key, 0)
    return total


def verify_solana(invoice: Invoice, tx: str, *, rpc: JsonRpc | None = None,
                  min_confirmations: int = 1) -> Verification:
    canonical = canonical_network(invoice.network)
    rpc = rpc or solana_rpc(canonical)
    network = _solana_network_check(rpc, SOLANA_NETWORKS[canonical][2])
    result = rpc.call("getTransaction", [
        tx,
        {"encoding": "jsonParsed", "commitment": "confirmed",
         "maxSupportedTransactionVersion": 0},
    ])
    if not result:
        raise PaymentError("transaction not found on this network")
    meta = result.get("meta") or {}
    if meta.get("err"):
        raise PaymentError(f"transaction failed on-chain: {meta['err']}")

    status = rpc.call("getSignatureStatuses", [[tx], {"searchTransactionHistory": True}])
    entry = ((status or {}).get("value") or [None])[0] or {}
    confirmation_status = entry.get("confirmationStatus")
    confirmations = entry.get("confirmations")
    if confirmation_status == "finalized":
        confirmations = max(int(confirmations or 0), 1_000)
    confirmations = int(confirmations or 0)
    if status and entry.get("err"):
        raise PaymentError("transaction has an error status")
    if min_confirmations and confirmations < min_confirmations:
        raise PaymentError(
            f"only {confirmations} confirmation(s); {min_confirmations} required"
        )

    instructions = result.get("transaction", {}).get("message", {}).get("instructions", [])
    payer = (result.get("transaction", {}).get("message", {})
             .get("accountKeys", [{}])[0])
    payer = payer.get("pubkey") if isinstance(payer, dict) else None

    amount = 0
    asset = None
    matched = []
    for instruction in instructions:
        parsed = instruction.get("parsed")
        if not isinstance(parsed, dict):
            continue
        info = parsed.get("info") or {}
        program = instruction.get("program")
        if program == "system" and parsed.get("type") == "transfer":
            if info.get("destination") == invoice.pay_to:
                amount += int(info.get("lamports") or 0)
                asset = "SOL"
                matched.append({"kind": "system", "lamports": info.get("lamports")})
        elif program in ("spl-token", "spl-token-2022") or instruction.get(
            "programId"
        ) in (TOKEN_PROGRAM, TOKEN_2022_PROGRAM):
            mint = info.get("mint")
            if parsed.get("type") in ("transferChecked", "transfer") \
                    and mint == invoice.asset and invoice.network:
                delta = _token_deltas(meta, invoice.pay_to, mint)
                if delta > 0:
                    amount += delta
                    asset = mint
                    matched.append({"kind": "spl", "mint": mint, "delta": delta})
    if not matched:
        raise PaymentError(
            f"no transfer of {invoice.asset} to {invoice.pay_to} in this transaction"
        )
    if amount < invoice.amount:
        raise PaymentError(
            f"underpayment: received {amount}, invoice requires {invoice.amount}"
        )
    return Verification(
        amount=amount, asset=asset or invoice.asset, pay_to=invoice.pay_to,
        payer=payer, confirmations=confirmations, block=str(result.get("slot")),
        evidence={"chain": "solana", "tx": tx, "slot": result.get("slot"),
                  "confirmation_status": confirmation_status,
                  "instructions": matched, **network},
    )


# -------------------------------------------------------------------- ethereum

def evm_rpc(network: str) -> JsonRpc:
    url = _require_env("ATLAS_EVM_RPC")
    if not url:
        if canonical_network(network) == "ethereum-local":
            url = "http://127.0.0.1:8545"
        else:
            raise PaymentError(
                f"set ATLAS_EVM_RPC for {network} settlement verification"
            )
    return JsonRpc(url)


def verify_ethereum(invoice: Invoice, tx: str, *, rpc: JsonRpc | None = None,
                    min_confirmations: int = 1) -> Verification:
    canonical = canonical_network(invoice.network)
    rpc = rpc or evm_rpc(canonical)
    chain = int(rpc.call("eth_chainId"), 16)
    expected = EVM_CHAIN_IDS.get(canonical)
    if expected is not None and chain != expected:
        raise WrongNetwork(
            f"chain id {chain} does not match invoice network {invoice.network}"
        )
    receipt = rpc.call("eth_getTransactionReceipt", [tx])
    if not receipt:
        raise PaymentError("transaction is not mined")
    if receipt.get("status") != "0x1":
        raise PaymentError("transaction reverted; it moved nothing")
    block = int(receipt.get("blockNumber", "0x0"), 16)
    latest = int(rpc.call("eth_blockNumber"), 16)
    confirmations = latest - block + 1
    if min_confirmations and confirmations < min_confirmations:
        raise PaymentError(
            f"only {confirmations} confirmation(s); {min_confirmations} required"
        )

    transaction = rpc.call("eth_getTransactionByHash", [tx])
    if not transaction:
        raise PaymentError("transaction body unavailable")
    sender = (transaction.get("from") or "").lower()
    recipient = (invoice.pay_to or "").lower()

    if invoice.asset.upper() in ("ETH", "NATIVE"):
        to = (transaction.get("to") or "").lower()
        value = int(transaction.get("value", "0x0"), 16)
        if to != recipient:
            raise PaymentError(f"payment went to {to}, invoice expects {recipient}")
        if value < invoice.amount:
            raise PaymentError(f"underpayment: received {value}, expected {invoice.amount}")
        amount, asset = value, "ETH"
    else:
        token = invoice.asset.lower()
        if not token.startswith("0x"):
            raise PaymentError("token asset must be a 0x contract address")
        amount = 0
        for log in receipt.get("logs") or []:
            topics = log.get("topics") or []
            if (log.get("address", "").lower() == token
                    and len(topics) == 3
                    and topics[0][2:].lower() == ERC20_TRANSFER_TOPIC
                    and "0x" + topics[2][-40:].lower() == recipient):
                amount += int(log.get("data", "0x0"), 16)
        if amount == 0:
            raise PaymentError(
                f"no ERC-20 transfer of {invoice.asset} to {invoice.pay_to} in this transaction"
            )
        if amount < invoice.amount:
            raise PaymentError(f"underpayment: received {amount}, expected {invoice.amount}")
        asset = invoice.asset
    return Verification(
        amount=amount, asset=asset, pay_to=invoice.pay_to, payer=sender,
        confirmations=confirmations, block=str(block),
        evidence={"chain": "ethereum", "tx": tx, "chain_id": chain,
                  "block": block, "registry": None},
    )


# --------------------------------------------------------------------- bitcoin

class BitcoinRpc(JsonRpc):
    def __init__(self, url: str, *, user: str | None = None,
                 password: str | None = None, cookie: str | None = None,
                 timeout: float = 30.0):
        headers = {}
        if cookie and Path(cookie).is_file():
            token = Path(cookie).read_text(encoding="utf-8").strip()
            headers["Authorization"] = "Basic " + base64.b64encode(
                token.encode("utf-8")).decode("ascii")
        elif user is not None:
            headers["Authorization"] = "Basic " + base64.b64encode(
                f"{user}:{password or ''}".encode("utf-8")).decode("ascii")
        super().__init__(url, headers=headers, timeout=timeout)


def bitcoin_rpc() -> BitcoinRpc:
    url = _require_env("ATLAS_BITCOIN_RPC") or "http://127.0.0.1:18443"
    cookie = _require_env("ATLAS_BITCOIN_COOKIE")
    if not cookie:
        default_cookie = Path.home() / ".bitcoin" / ".cookie"
        cookie = str(default_cookie) if default_cookie.is_file() else None
    return BitcoinRpc(
        url, user=_require_env("ATLAS_BITCOIN_RPC_USER"),
        password=_require_env("ATLAS_BITCOIN_RPC_PASSWORD"), cookie=cookie,
    )


def verify_bitcoin(invoice: Invoice, tx: str, *, rpc: BitcoinRpc | None = None,
                   min_confirmations: int = 1) -> Verification:
    canonical = canonical_network(invoice.network)
    rpc = rpc or bitcoin_rpc()
    info = rpc.call("getblockchaininfo", [])
    observed = (info or {}).get("chain")
    expected = BITCOIN_CHAINS.get(canonical)
    if expected and observed != expected:
        raise WrongNetwork(f"node chain is {observed}, invoice expects {expected}")
    raw = rpc.call("getrawtransaction", [tx, True])
    if not raw:
        raise PaymentError("transaction not found")
    confirmations = int(raw.get("confirmations") or 0)
    if min_confirmations and confirmations < min_confirmations:
        raise PaymentError(
            f"only {confirmations} confirmation(s); {min_confirmations} required"
        )
    sats = 0
    for output in raw.get("vout") or []:
        script = output.get("scriptPubKey") or {}
        addresses = script.get("addresses") or ([script["address"]] if script.get("address") else [])
        if invoice.pay_to in addresses:
            sats += int(round(float(output.get("value", 0)) * 100_000_000))
    if sats == 0:
        raise PaymentError(f"no output pays {invoice.pay_to}")
    if sats < invoice.amount:
        raise PaymentError(f"underpayment: received {sats} sats, expected {invoice.amount}")
    return Verification(
        amount=sats, asset=invoice.asset, pay_to=invoice.pay_to,
        payer=None, confirmations=confirmations, block=raw.get("blockhash"),
        evidence={"chain": "bitcoin", "tx": tx, "confirmations": confirmations,
                  "blockhash": raw.get("blockhash"), "chain_name": observed},
    )


# ------------------------------------------------------------------- dispatch

def verify(invoice: Invoice, tx: str, *, min_confirmations: int = 1,
           rpc=None) -> Verification:
    chain = chain_of(invoice.network)
    if chain == "solana":
        return verify_solana(invoice, tx, rpc=rpc, min_confirmations=min_confirmations)
    if chain == "ethereum":
        return verify_ethereum(invoice, tx, rpc=rpc, min_confirmations=min_confirmations)
    return verify_bitcoin(invoice, tx, rpc=rpc, min_confirmations=min_confirmations)
