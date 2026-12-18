# Atlas protocol sprint report

## Outcome

Atlas now has a working, independently verifiable provenance and payments
layer: canonical manifests, content-addressed distribution, commitments on
Solana, Ethereum and Bitcoin, on-chain parameter inscription, signed agent
identities, invoices with replay-safe settlement, x402 with an operator
policy, hash-only execution receipts, a Studio workspace and a doctor. A real
LoRA adapter was trained, documented and published as `Atlas-Genesis 0.1`.

Everything chain-related in this report was executed on **local** chains
(`solana-test-validator`, `anvil`, `bitcoind -regtest`). No public network was
written to, and no public transaction id is claimed.

## Commits

Fourteen commits on `main`, all pushed to `origin`
(`https://github.com/lewodro/atlas`):

| Commit | Change |
| --- | --- |
| `8edc4cc` | Canonical manifests, streaming SHA-256, Merkle roots, Ed25519 artifacts |
| `85ce220` | Verified content-addressed distribution and reconstruction |
| `41f0f85` | Solana provenance commitments and parameter inscription |
| `1bbb69f` | Ethereum model registry (`AtlasRegistry.sol`) and local-chain test |
| `5f2c2cb` | Atlas ID signed agent identities |
| `5667f52` | Atlas Pay invoices, settlement verification and x402 |
| `0e9d3d9` | Lossless reader for the tiny on-chain model format |
| `0458391` | Tiny model parameters inscribed on a local Solana cluster |
| `4807605` | Genesis manifest published on Solana and Ethereum; manifest extras |
| `3094264` | Bitcoin commitment adapter and regtest proof |
| `22abe93` | Signed, hash-only execution receipts |
| `c19db05` | Protocol Studio workspace and `atlas doctor` |
| `0fc0b55` | Interop spec, operator guide, AAE note, demos |
| `d7f1deb` | x402 facilitator policy with separately signed approvals |

Push status: `git push origin main` succeeded
(`38a3bde..d7f1deb  main -> main`). This report is a docs-only follow-up commit.

## Implemented features

**Provenance.** Canonical JSON (no floats), streaming SHA-256, RFC 6962 Merkle
roots, Ed25519 publisher keys, signed manifests with derived `release_id`,
`manifest_hash` and `model_commitment`, a CAS store, verified fetch and
reconstruction, and `atlas model hash|keygen|manifest|verify|list|show|store|
fetch|reconstruct`.

**Chains.** Solana memo commitments and chunked parameter inscription; an
Ethereum registry contract with Foundry tests (including a fuzz test) and
plain-JSON-RPC reads; a Bitcoin `OP_RETURN` commitment adapter over a bitcoind
wallet. Mainnet writes are refused without `ATLAS_ALLOW_MAINNET=1`.

**Identity.** Atlas ID documents with derived ids, `did:key`, versioned signed
updates, and key-bound proofs (Solana message, EIP-191), plus payment-address
linking.

**Payments.** A SQLite invoice state machine with atomic claims, a global
`UNIQUE(network, tx)` replay guard, explicit failed delivery and expiry that is
never revived by a late payment. Settlement verifiers for Solana, Ethereum and
Bitcoin check network identity (genesis hash / chain id / chain name),
confirmation, recipient, asset and amount. x402 v1 implements the published
wire format and the Solana `exact` scheme with a local facilitator.

**Policy.** Per-transaction and daily limits, asset/network/recipient
allowlists, and an approval signed by a separate approver key over the exact
terms and an expiry. Enforced before the facilitator produces a signature.

**Receipts.** `atlas.execution-receipt/1`, signed, hash-only, with the trust
model embedded in each receipt and checked against a manifest.

**Studio and diagnostics.** `/protocol` renders live local state (keys with
modes and public addresses, manifests, publications, invoices, receipts) and
shows nothing rather than fixtures when the backend is unavailable.
`atlas doctor` checks directories, dependencies, key permissions, manifest
signatures, payments, receipts, disk and optionally one chain RPC.

**Independent verification.** `spec/INTEROP.md` is the normative format and
`spec/verify_manifest.py` re-implements verification with only the standard
library and `cryptography`.

## Model

`Atlas-Genesis 0.1` is a **LoRA adapter**, not a from-scratch model:

| Field | Value |
| --- | --- |
| Base | Qwen2.5-1.5B-Instruct, 4-bit quantized |
| Base license | Apache-2.0 |
| Adapter license | Apache-2.0 |
| LoRA | rank 8, 8 layers, 2,637,824 trainable parameters |
| Adapter bytes | 10,563,230 |
| Adapter SHA-256 | `1934d67a7ce95d2be931b216d47238867b7e220fcfe61ce262b7e36e246d604f` |
| Training | 400 iterations, batch 1, lr 1e-5, 187/19/11 train/valid/test examples |
| Loss | base 3.453 (ppl 31.584) → adapter 3.310 (ppl 27.376) |
| Tool-call eval | 9/9 valid JSON, tool-name accuracy 1.0, exact-call accuracy 0.7778 |

The training data is synthetic tool-calling/planning/filesystem/Git/MCP/chain/
payment examples. No personal conversations, credentials or private keys were
used. The loss gain is small and the tool eval has nine examples; neither
supports a claim of general agent competence. The model card is
`docs/models/ATLAS-GENESIS-0.1.md`.

The Level C artifact is a separate, genuinely trained int8 MLP (32→64→2,
2,916 bytes, Apache-2.0) that learns XOR of bits 0, 8, 16, 24: test accuracy
0.9277, quantized 0.9258, trained on synthetic data with 5% label noise.

## Identifiers and evidence

Genesis 0.1 release:

```
release_id         atl-0d84ac4d9ed126d2f8fb7e0d93ab404c
artifact_root      838ae57679759a22c921078fdcb514cdf6d227d416b2062cf349db1afec6bbd5
manifest_hash      0ae3bc8d9f46bc88196aad7712eecbf3de2d24fd7e4e465a80bf925fd3317d7b
model_commitment   02caff350030f104d5c93816556604f40d4297394e40c0ae5f3e1d7469801649
dataset commitment sha256:c6e564ad5e7997eecab459e7a611d18cafff1f3cc2ec8bdc444c5932d92d4791
eval commitment    sha256:e4aa81f0a0924870389817c7c3a2bc2a8eaeb99af6eaf1e451641d87610e3134
```

Tiny artifact inscription:

```
artifact sha256    4f0850f3c5cf20ef6f47040d626372b4550da724cab7836261a9771403ee5ca5
chunks / root      11 / 7242bc42aa6b3c563695940f83c1fd9fed49e3f1e184d9da03de2d5d1cf5296c
index signature    3X3Sij7H26H96rixDor3nzM8kkEHhDUERMRRo5PrADsGa4TSJyisohtegEsEZc26N5ji5JqW1NHcWLTnd4aXWV2U
```

Transactions (all local):

| Chain | Operation | Id |
| --- | --- | --- |
| Solana localnet | publish Genesis commitment | `5PaCZPv2tfqaQPpPod9mThmxtiPXkzPB9tGcf1SNNpdayDSG4AHvTf68jMqDqkGDFQjVFmnL4zNo2xyjuYsDjDYA` |
| Solana localnet | inscription index | `3X3Sij7H26H96rixDor3nzM8kkEHhDUERMRRo5PrADsGa4TSJyisohtegEsEZc26N5ji5JqW1NHcWLTnd4aXWV2U` |
| Ethereum anvil | registry deploy | `0x28ac8643616088f05b00fc92234c3aba563c567f02ff7f5555815eda5600e8cd` |
| Ethereum anvil | publish Genesis | `0xced7621489f5e15387fba176a6705e99352f8db3d0001756d08531331c89b487` (block 2) |
| Bitcoin regtest | publish Genesis | `305eda26e4f6bbe9b0460ba3bdbe0da56650b23c2c995afcf29d9ab945185c5f` (block 102) |
| Solana localnet | payment settlement | `2qaHcuRGffnUCuHuiWTYe2DUodQvnkUeBvoGC431w2eNk6zFAuNiJmAL2Mpt3aX1hRt4hyrcbHS7MXY4JCWoe8TS` |

Settlement evidence: invoice `inv_19690b782959038f15e398e4` for 1,000,000
lamports, paid by `4b1DuLC5jNyyDadJBcNnhn2JsiJx92vP4ietXtJAfgqi`, verified at
finalized status with 1000 effective confirmations, then claimed and
fulfilled. A second invoice refused the same transaction as already recorded.
Receipt `atlr-165db97ae2ea76abb91cdc2d` verifies against the Genesis manifest.

Recorded evidence files:
`docs/evidence/genesis-0.1-manifest.json`,
`docs/evidence/genesis-0.1-publications.json`,
`docs/evidence/solana-localnet-tiny-inscription.json`.

## Tests

```
cd ~/devAI/atlas && uv run python -m unittest discover -s tests
Ran 382 tests in 21.6s
OK
```

This includes offline protocol tests, a real anvil deploy/publish/verify/
resolve test, and a real regtest bitcoind publish/verify test (both start
their own nodes and skip when the binary is absent). The original 210-test
baseline suite still passes.

## Security boundaries

Enforced: keys live outside the repository with mode `0600` and are refused
otherwise; no key is printed or sent to a model; the EVM key stays in the
operator environment (Foundry signs); Bitcoin writes use a bitcoind wallet;
mainnet writes are refused without an explicit environment approval; network
identity is checked from the node, not the URL; a transaction settles at most
one invoice; x402 co-signs only after full transfer checks, optionally after a
policy with a separately signed approval; receipts contain hashes only.

Not claimed: zero-knowledge or TEE proof of inference; proof that a model was
loaded; hardware attestation; Ordinals-style taproot inscription on Bitcoin;
hardware-wallet signing. The policy engine covers x402 facilitator co-signing,
not the operator's direct chain writes.

## Blockers and limitations

* **Solana devnet funding.** The RPC faucet is closed and the web faucet
  requires a captcha; no funded devnet wallet was available. All Solana work
  is on a local validator, and that is stated wherever it appears.
* **Public testnets.** No Ethereum testnet funds or credentials; anvil only.
* **Bitcoin.** Regtest only. The commitment memo is 492 bytes, so the node was
  configured with `-datacarriersize=1000`; default relay policy would reject
  it. An Ordinals taproot envelope was not implemented.
* **Hardware.** Apple M1 with 8 GB RAM: only small models/adapters were
  trained. Disk space stayed tight (single-digit GiB free), so caches were
  pruned.
* **x402 live end-to-end.** The facilitator is covered by unit tests with a
  fake node and a real Solana transaction codec; it was not run against a
  live cluster with an SPL mint in this sprint.
* **AAE.** Not touched. Its baseline (`be14609`, PR #187, tag
  `pre-graphics-overhaul-v1`) is unchanged, and no interop is implemented;
  `docs/AAE-FUTURE.md` only proposes shared formats.

## Exact commands

```bash
# tests
cd ~/devAI/atlas && uv run python -m unittest discover -s tests

# local verification of the published release
atlas model verify docs/evidence/genesis-0.1-manifest.json \
  --dir ~/devAI/atlas-training/releases/genesis-0.1
python spec/verify_manifest.py docs/evidence/genesis-0.1-manifest.json \
  --directory ~/devAI/atlas-training/releases/genesis-0.1

# read one chain back (local node required)
atlas model check 5PaCZPv2tfqaQPpPod9mThmxtiPXkzPB9tGcf1SNNpdayDSG4AHvTf68jMqDqkGDFQjVFmnL4zNo2xyjuYsDjDYA \
  --chain solana --network localnet --manifest docs/evidence/genesis-0.1-manifest.json

# Level C reconstruction
atlas model inscription 4f0850f3c5cf20ef6f47040d626372b4550da724cab7836261a9771403ee5ca5 \
  --publisher BMuoKq6t9STyhw5MeUfF9kYV6GKycCiSZJtafUyySajn --network localnet \
  --expect ~/devAI/atlas-training/artifacts/atlas-genesis-tiny-0.1.atltiny --tiny

# Studio and diagnostics
atlas serve            # http://localhost:7777/protocol
atlas doctor
```

Full demo transcripts are in `docs/DEMOS.md`; the operator guide is
`docs/PROTOCOL.md`; the format specification is `spec/INTEROP.md`.
