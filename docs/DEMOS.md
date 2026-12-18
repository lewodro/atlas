# Atlas protocol demos A-D

These are real runs, not mock-ups. Every chain in these demos is a local one
(`solana-test-validator`, `anvil`, `bitcoind -regtest`); no public network was
written to. Each command below was executed and its output is quoted from the
run. Some long JSON is trimmed to the fields that matter; nothing is invented.

Environment used:

```bash
export PATH="$HOME/.local/share/solana/install/active_release/bin:$HOME/.foundry/bin:/opt/homebrew/bin:$PATH"
export ATLAS_BITCOIN_RPC_USER=atlas ATLAS_BITCOIN_RPC_PASSWORD=atlas-test
```

## Demo A: provenance from file to chain

Hash the artifact, verify the signed manifest against the files, then verify
the same release from three independent chains.

```bash
atlas model hash releases/genesis-0.1/adapters.safetensors
atlas model verify docs/evidence/genesis-0.1-manifest.json --dir releases/genesis-0.1
atlas model check <tx> --chain solana --network localnet \
  --manifest docs/evidence/genesis-0.1-manifest.json
atlas model check <tx> --chain ethereum --network local --rpc-url http://127.0.0.1:8545 \
  --registry 0x5FbDB2315678afecb367f032d93F642f64180aa3 \
  --manifest docs/evidence/genesis-0.1-manifest.json
atlas model check <txid> --chain bitcoin --network regtest \
  --rpc-url http://127.0.0.1:18443 \
  --manifest docs/evidence/genesis-0.1-manifest.json
```

Observed:

```
1934d67a7ce95d2be931b216d47238867b7e220fcfe61ce262b7e36e246d604f  10563230  adapters.safetensors
verified
  release_id: atl-0d84ac4d9ed126d2f8fb7e0d93ab404c
  artifact_root: 838ae57679759a22c921078fdcb514cdf6d227d416b2062cf349db1afec6bbd5
  commitment: 0ae3bc8d9f46bc88196aad7712eecbf3de2d24fd7e4e465a80bf925fd3317d7b
  checked: 8

solana:    "ok": true, "status": "confirmed", "release_id": "atl-0d84ac4d9ed126d2f8fb7e0d93ab404c"
ethereum:  "ok": true, "verified_against_manifest": true,
           "publisher": "0xf39fd6e51aad88f6f4ce6ab8827279cfffb92266"
bitcoin:   "ok": true, "confirmations": 1, "verified_against_manifest": true,
           "release_id": "atl-0d84ac4d9ed126d2f8fb7e0d93ab404c"
```

Chain transactions are recorded in
[`docs/evidence/genesis-0.1-publications.json`](evidence/genesis-0.1-publications.json).
The same `release_id`, `manifest_hash` and `model_commitment` are recovered
from all three, which is the point: identity is a hash, not a transaction id.

## Demo B: real parameters on-chain (Level C)

The tiny model is a genuinely trained 32→64→2 int8 MLP (2,916 bytes). Its
actual learned bytes are written as Solana memo chunks, then reconstructed
from chain data alone.

```bash
atlas model inscribe artifacts/atlas-genesis-tiny-0.1.atltiny \
  --release-id atlas-genesis-tiny-0.1 \
  --model-commitment sha256:4f0850f3c5cf20ef6f47040d626372b4550da724cab7836261a9771403ee5ca5 \
  --network localnet --key publisher

atlas model inscription 4f0850f3c5cf20ef6f47040d626372b4550da724cab7836261a9771403ee5ca5 \
  --publisher BMuoKq6t9STyhw5MeUfF9kYV6GKycCiSZJtafUyySajn \
  --network localnet --expect artifacts/atlas-genesis-tiny-0.1.atltiny --tiny
```

Observed:

```
"chunks": 11,
"chunks_root": "7242bc42aa6b3c563695940f83c1fd9fed49e3f1e184d9da03de2d5d1cf5296c",
"index_signature_valid": true,
"matches_file": true,
"ok": true,
"tiny_model": {
  "reencoded_exactly": true,
  "task": "XOR of bits 0, 8, 16, 24 of a 32-bit input"
}
```

The reconstruction checks every chunk hash, the Merkle root, the index
signature and the exact re-encoding. Full record with signatures:
[`docs/evidence/solana-localnet-tiny-inscription.json`](evidence/solana-localnet-tiny-inscription.json).

## Demo C: a real payment and a receipt

A second keypair paid 0.001 SOL to the publisher on the local validator. An
invoice was settled from that real transaction, claimed, fulfilled, and a
receipt was signed for a later run.

```bash
solana transfer BMuoKq6t9STyhw5MeUfF9kYV6GKycCiSZJtafUyySajn 0.001 -u localhost \
  --keypair payer.json --allow-unfunded-recipient
# signature 2qaHcuRGffnUCuHuiWTYe2DUodQvnkUeBvoGC431w2eNk6zFAuNiJmAL2Mpt3aX1hRt4hyrcbHS7MXY4JCWoe8TS

atlas payment invoice --service inference --amount 1000000 --asset SOL \
  --network solana-localnet --pay-to BMuoKq6t9STyhw5MeUfF9kYV6GKycCiSZJtafUyySajn
atlas payment verify <invoice_id> --tx 2qaHcu...
atlas payment settle <invoice_id> --tx 2qaHcu...
atlas payment claim <invoice_id> --worker demo-worker
atlas payment fulfil <invoice_id> --worker demo-worker --result '{"delivered":"demo C"}'
```

Observed:

```
verify:  "ok": true, "amount": 1000000, "asset": "SOL",
         "payer": "4b1DuLC5jNyyDadJBcNnhn2JsiJx92vP4ietXtJAfgqi",
         "confirmations": 1000, "block": "3216"
settle:  settled True, status paid, paid 1000000
claim:   claimed True, claimed_by demo-worker
fulfil:  status fulfilled
```

Replay protection, same transaction on another invoice:

```
"ok": false,
"reason": "transaction 2qaHcu... is already recorded (invoice inv_19690b782959038f15e398e4)"
```

Receipt (hash-only; the words "summarize this" and "summary: demo" do not
appear in it):

```
receipt_id atlr-165db97ae2ea76abb91cdc2d
input_sha256  04977a057816ca896566479ee4314c4828f573274233a22da836fa31021c772f
output_sha256 247eca7db59aeadb702f55c64144f2fa74fe1d17aee4424212e7f8b6d7cbe602
verify: "ok": true, "matches_manifest": true, "attestation": "self-signed"
```

## Demo D: independent verification, no Atlas server

`spec/verify_manifest.py` imports nothing from Atlas. It re-implements canonical
JSON, the RFC 6962 Merkle root and Ed25519 verification, then checks the
release against the manifest.

```bash
python spec/verify_manifest.py docs/evidence/genesis-0.1-manifest.json \
  --directory releases/genesis-0.1
```

Observed:

```
verified independently
  release_id: atl-0d84ac4d9ed126d2f8fb7e0d93ab404c
  artifact_root: 838ae57679759a22c921078fdcb514cdf6d227d416b2062cf349db1afec6bbd5
  model_commitment: 02caff350030f104d5c93816556604f40d4297394e40c0ae5f3e1d7469801649
  manifest_hash: 0ae3bc8d9f46bc88196aad7712eecbf3de2d24fd7e4e465a80bf925fd3317d7b
  files_checked: 8
```

The same values are shown by the Studio protocol workspace (`atlas serve`,
then `/protocol`), which reads the local registry, key directory, invoice
database and receipts. It shows no sample data when a source is missing.
