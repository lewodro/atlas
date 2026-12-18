# Atlas Protocol: operator and developer guide

The protocol layer covers model provenance, agent identities, payments and
execution receipts. Its data formats are specified independently in
[`spec/INTEROP.md`](../spec/INTEROP.md). This guide is about using it.

## Design rules

* **Verification is local.** Nothing requires an Atlas server. A manifest, a
  chain memo, an invoice or a receipt can be checked by any party with the
  spec and a node.
* **Keys are never in model context.** Private keys live in files with mode
  `0600`; commands that sign load them inside the process that needs them. No
  key is ever printed, logged or sent to an LLM.
* **Separate the work.** Reasoning produces text; signing takes a key; chain
  access takes an RPC. `protocol_cli.py` is the only layer that signs.
* **Local and test networks by default.** Mainnet writes are refused unless
  `ATLAS_ALLOW_MAINNET=1` (and, for EVM, the chain id is not 1 without it).
* **Integer money.** Amounts are atomic units. Floats are rejected by the
  canonical encoder that signs everything.

## Where state lives

`ATLAS_PROTOCOL_DIR` (default `<atlas data>/protocol`, in a checkout
`./data/protocol`):

```
keys/            Ed25519 private keys, 0600
cas/             content-addressed artifacts
registry/        manifests/ and publications.jsonl
payments.db      SQLite invoices, settlements, events
receipts/        saved signed receipts
```

`ATLAS_KEY_DIR` points the key store at a separate directory, which is useful
for keeping signing keys off a demo state directory. `data/` is git-ignored.

## Dependencies

The protocol package needs `cryptography` (Ed25519, AES-free) and `certifi`
(TLS trust store for RPC calls). Chain writes additionally need Foundry
(`cast`, `forge`, `anvil`) for Ethereum, `bitcoind` for Bitcoin, and a funded
Solana keypair for Solana. Reads are plain JSON-RPC.

## Commands

### Models and provenance

```bash
atlas model keygen --name publisher
atlas model hash file1 file2
atlas model manifest ./release --model-id atlas-genesis --release 0.1 \
  --weights '*.safetensors' --base-model Qwen/Qwen2.5-1.5B-Instruct \
  --architecture qwen2 --parameters 1543000000 --quantization 4bit \
  --license apache-2.0 --extra ATLAS-GENESIS-0.1.md
atlas model verify release/atlas-manifest.json --dir release
atlas model list
atlas model show <release_id>

atlas model store stats
atlas model store add ./release/*.safetensors
atlas model fetch atlas-manifest.json --dir ./restored --mirror 'https://host/{path}'
atlas model reconstruct atlas-manifest.json --source ./release --dir ./copy
```

`--extra` (repeatable) adds non-weight files to the manifest: model cards,
dataset and evaluation commitments. They are part of `artifact_root`, so they
are verified exactly like weights.

### Chain publications

```bash
# Solana
atlas model publish atlas-manifest.json --chain solana --network localnet --key publisher
atlas model check <signature> --chain solana --network localnet --manifest atlas-manifest.json

# Ethereum (registry deployed with `atlas model deploy-evm`)
export ATLAS_EVM_PRIVATE_KEY=...      # operator environment, never a prompt
atlas model deploy-evm --network local --rpc-url http://127.0.0.1:8545
atlas model publish atlas-manifest.json --chain ethereum --network local \
  --rpc-url http://127.0.0.1:8545 --registry 0x...
atlas model check <tx> --chain ethereum --network local --rpc-url http://127.0.0.1:8545 \
  --registry 0x... --manifest atlas-manifest.json
atlas model resolve <release_id> --network local --rpc-url http://127.0.0.1:8545 --registry 0x...

# Bitcoin (bitcoind wallet; regtest shown)
export ATLAS_BITCOIN_RPC_USER=... ATLAS_BITCOIN_RPC_PASSWORD=...
atlas model publish atlas-manifest.json --chain bitcoin --network regtest \
  --rpc-url http://127.0.0.1:18443
atlas model check <txid> --chain bitcoin --network regtest \
  --rpc-url http://127.0.0.1:18443 --manifest atlas-manifest.json
```

Environment for chain endpoints: `ATLAS_SOLANA_RPC`, `ATLAS_EVM_RPC`,
`ATLAS_BITCOIN_RPC`, `ATLAS_BITCOIN_COOKIE`, `ATLAS_BITCOIN_RPC_USER`,
`ATLAS_BITCOIN_RPC_PASSWORD`.

### On-chain parameter inscription (Level C)

```bash
atlas model inscribe tiny.atltiny --release-id atlas-genesis-tiny-0.1 \
  --model-commitment sha256:<artifact sha> --network localnet --key publisher
atlas model inscription <inscription_id> --publisher <address> --network localnet \
  --expect tiny.atltiny --tiny
```

`inscription` reads only chain data, rebuilds the bytes, checks the chunk hashes,
the Merkle root, the index signature and (with `--tiny`) that the artifact
re-encodes exactly. Chunk size is 288 bytes because the Memo program's compute
budget, not the transaction size, is the limiting factor.

### Agent identities

```bash
atlas agent keygen
atlas agent create --name "Atlas Demo" --key-dir ./keys
atlas agent list
atlas agent verify <agent_id>
atlas agent update <agent_id> --name "Renamed"
atlas agent link-payment <agent_id> --address <payment address> --chain solana
```

An Atlas ID is a signed, versioned document with a derived `did:key`-style
identifier. Linking a payment address is a proof of key control for that
address, not a proof of inference.

### Payments

```bash
atlas payment invoice --service inference --amount 1000000 --asset SOL \
  --network solana-localnet --pay-to <address> --expires-in 900
atlas payment list
atlas payment show <invoice_id>
atlas payment verify <invoice_id> --tx <signature>   # read-only
atlas payment settle <invoice_id> --tx <signature>   # verifies then records
atlas payment claim <invoice_id> --worker w1
atlas payment fulfil <invoice_id> --worker w1 --result '{"ok":true}'
atlas payment fail <invoice_id> --reason "inference crashed"
atlas payment expire <invoice_id>

# x402 facilitator policy (limits, allowlists, approvals)
atlas payment approve --amount 250000 --asset USDC --network solana-devnet \
  --pay-to <address> --expires-in 900 --key approver --out approval.json
atlas payment policy-check --amount 250000 --asset USDC --network solana-devnet \
  --pay-to <address> --approval approval.json
```

The facilitator reads `x402-policy.json` from the protocol directory:
per-transaction and daily limits, asset/network/recipient allowlists and an
optional approver key. An approval is signed by the approver over the exact
terms and an expiry, so it cannot authorize a different payment or outlive
its window. `x402.settle` checks policy after cryptographic verification and
before it produces any signature.

States: `open -> paid -> working -> fulfilled`, with `failed`, `expired` and
`cancelled` as explicit terminals. Claims are atomic in SQLite; a payment can
settle at most one invoice ever.

### Receipts

```bash
atlas receipt create --manifest atlas-manifest.json \
  --input-file prompt.txt --output-file answer.txt \
  --tool "search:args.json:results.json" --agent-id atlas:agent:demo \
  --out receipts/run-1.json
atlas receipt verify receipts/run-1.json --manifest atlas-manifest.json
atlas receipt list
```

### Studio and diagnostics

```bash
atlas serve            # web UI; the protocol workspace is at /protocol
atlas doctor           # keys, manifests, payments, receipts, disk
atlas doctor --chain solana --network localnet
atlas doctor --chain ethereum --rpc-url http://127.0.0.1:8545
atlas doctor --chain bitcoin --network regtest --rpc-url http://127.0.0.1:18443
```

Studio renders live local state. If an API is unavailable it shows nothing
rather than sample data, and a pill marks fixture data explicitly.

## Security boundaries

What the system enforces:

* no mainnet write without an explicit environment approval;
* the EVM private key never enters Atlas (Foundry signs; Atlas shells out);
* Bitcoin writes go through a bitcoind wallet, so Atlas never holds a Bitcoin key;
* key files must be `0600` or they are refused (and reported by `doctor`);
* settlement is checked against the node's network identity, not just a URL;
* replaying a transaction is refused by a database constraint;
* x402 facilitators co-sign only after a full transfer/mint/amount/owner check,
  and optionally after an operator policy (limits, allowlists, signed approval);
* receipts contain hashes only.

What it does **not** do (yet):

* the policy engine covers x402 facilitator co-signing, not the operator's own
  chain writes (`model publish` is guarded by the mainnet refusal, not by a
  budget);
* no hardware wallet or remote signer integration;
* no zero-knowledge or TEE attestation of inference;
* no Ordinals-style taproot envelope on Bitcoin, so the commitment memo needs
  a raised `-datacarriersize`;
* no token distribution, presale or NFT collection, by design.

## Tests

```bash
uv run python -m unittest discover -s tests
```

Chain integration tests start their own local nodes when the binaries are
installed and skip otherwise.
