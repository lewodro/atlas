# Atlas Model Provenance & Agent Payments Interoperability Specification

Version: `atlas-model/1` (protocol version string carried in every manifest)
Status: implemented by the Atlas reference code; this document is normative
for the data formats and verification steps it describes.

## 1. Scope and goals

This specification lets an independent party answer, without trusting or
contacting any Atlas server:

1. Are these model files the ones this manifest describes? (integrity)
2. Did the named publisher sign this manifest? (authorship)
3. Is this release the same one announced on a chain, in another registry, or
   in an invoice? (identity)
4. Was this payment for this invoice, on the right network, for the right
   asset and amount? (settlement)
5. What does an execution receipt claim, and what does it not prove?

It does **not** define model architecture, tokenization, inference APIs or
training. It is a provenance and payment envelope around arbitrary artifacts.

Non-goals: zero-knowledge proofs of inference, proof that a model was loaded,
ownership of weights, legal identity of a publisher.

## 2. Primitives

* **Encoding.** Canonical JSON: UTF-8, object keys sorted by Unicode code
  point, no insignificant whitespace (`separators=(",", ":")`), `ensure_ascii`
  false. Allowed values are `null`, booleans, strings, integers, arrays and
  objects. **Floats are forbidden.** Integers must be within
  `[-2**53, 2**53]`.
* **Hash.** SHA-256. Files are hashed as a stream. A hash is written as 64
  lowercase hexadecimal characters.
* **Merkle tree.** RFC 6962: a leaf is `SHA256(0x00 || data)`, an internal
  node is `SHA256(0x01 || left || right)`, and an odd node is promoted
  unchanged instead of being duplicated. The empty tree root is
  `SHA256("atlas-empty-merkle-v1")`.
* **Key.** Ed25519. Public keys are 32 raw bytes, transported as standard
  base64 (with padding) in manifests and receipts. A Solana-style address is
  the base58 encoding of the same 32 bytes.
* **Signature encoding.** Standard base64 of the 64-byte Ed25519 signature.

## 3. Artifact records

An artifact record is:

```json
{"path": "adapters.safetensors", "size": 10563230, "sha256": "1934d6..."}
```

`path` is a normalized relative POSIX path inside the model directory. It
must not be absolute, must not contain `..`, and must be unique across all
records in a manifest.

`artifact_root` is the RFC 6962 Merkle root over the canonical JSON of every
artifact record, sorted by `path`:

```
artifact_root = merkle_root([ canonical(record) for record in sorted(records, key=path) ])
```

The same record set always gives the same root regardless of input order.

## 4. Manifest

A manifest is a JSON object. Required fields:

| Field | Type | Meaning |
| --- | --- | --- |
| `schema` | string | `atlas.model-manifest/1` |
| `protocol_version` | string | `atlas-model/1` |
| `hash_algorithm` | string | `sha256` |
| `model_id` | string | stable model family name |
| `release` | string | release label, e.g. `0.1` |
| `release_id` | string | derived, see below |
| `base_model` | object | `{id, revision, license}` of the upstream model, if any |
| `architecture` | string | free-form, e.g. `qwen2` |
| `parameters` | integer | total parameters of the full model |
| `quantization` | string | e.g. `4bit`, `none` |
| `weights` | array | non-empty artifact records |
| `adapters` | array | artifact records (may be empty) |
| `extras` | array | distributed non-weight files (may be empty); optional in older manifests |
| `artifact_root` | string | Merkle root of all records |
| `dataset_commitment` | string or null | hash of a dataset commitment document |
| `evaluation_commitment` | string or null | hash of an evaluation commitment document |
| `license` | string | SPDX identifier |
| `locations` | array | mirror descriptors, not trusted for integrity |
| `publisher` | object or null | `{alg, public_key, key_id, address}` |
| `signature` | string or null | Ed25519 over the signing payload |
| `created_at` | string | UTC ISO-8601 `...Z` |
| `previous` | string or null | release id of the predecessor |
| `metadata` | object | optional, non-secret |

### 4.1 Derived identifiers

```
release_id = "atl-" + SHA256(canonical({
    "model_id": ..., "release": ..., "artifact_root": ...
}))[:32]

manifest_hash (commitment) = SHA256(canonical(manifest without "signature"))

model_commitment = SHA256(canonical({
    "schema", "model_id", "release", "artifact_root", "base_model",
    "dataset_commitment", "evaluation_commitment", "license",
    "created_at", "previous"
}))
```

* `release_id` binds the artifact set to a family and release label.
* `model_commitment` is the signature-independent identity of the artifact:
  two publications of the same release on different chains must have the
  same value. It deliberately excludes mirrors and the publisher signature.
* `manifest_hash` changes when any signed field changes, so it is the value a
  chain commitment should carry alongside `model_commitment`.

The publisher signs `canonical(manifest without "signature")`. Verification
uses `publisher.public_key`.

## 5. Verification procedure (no server)

Given a manifest and a directory of files:

1. Parse JSON; reject floats, duplicate paths and unknown schema.
2. Recompute each record's `size` and `sha256` from disk.
3. Recompute `artifact_root` from the records and compare.
4. Recompute `release_id` and compare.
5. Recompute the signing payload and verify the Ed25519 signature against
   `publisher.public_key`.
6. Optionally recompute `model_commitment` and `manifest_hash` and compare
   them with values published elsewhere (chain memo, registry, invoice,
   receipt).

Any mismatch fails the whole check; there is no partial trust. Step 6 is what
links a local artifact to a remote announcement, and it is only as strong as
the chain or registry you read.

`spec/verify_manifest.py` implements steps 1-6 using only the standard library
and `cryptography`, and reproduces the reference values exactly.

## 6. Chain commitment memos

A chain commitment is a canonical JSON memo, signed by the publisher.

### 6.1 `atlas-model/1` commitment

```json
{"at":1797388445,"mc":"02caff...","mh":"0ae3bc...","msig":"1vGr...",
 "op":"commitment","p":"atlas-model/1","pub":"mfAv...","rel":"atl-0d84...","sig":"pTWD..."}
```

| Key | Meaning |
| --- | --- |
| `p`, `op` | protocol and operation |
| `rel` | `release_id` |
| `mc` | `model_commitment` |
| `mh` | `manifest_hash` |
| `pub` | publisher public key, base64 |
| `msig` | the manifest's own signature |
| `at` | Unix seconds |
| `sig` | Ed25519 over `canonical(memo without "sig")` |

A verifier checks `sig` against `pub`, then checks `msig` against the manifest
signing payload, then compares `rel`, `mc` and `mh` with the manifest.

Short keys are not cosmetic: a Solana Memo instruction has a compute budget of
roughly 540 bytes on current clusters, so a verbose memo cannot be included in
one transaction.

### 6.2 `atlas-data/1` parameter inscription

Real learned bytes can be stored as a sequence of chunk memos plus an index:

```
atlas-data/1:<inscription_id>:<index>:<count>:<chunk_sha256>:<base64 chunk>
```

`inscription_id` is the SHA-256 of the whole artifact. The index memo:

```json
{"at":1797388208,"bytes":2916,"cb":288,"id":"4f08...","mc":"sha256:4f08...",
 "n":11,"op":"index","p":"atlas-data/1","pub":"BMuo...","rel":"atlas-genesis-tiny-0.1",
 "root":"7242bc...","sig":"JdFt..."}
```

Reconstruction requires every index `0..n-1`. Each chunk is hashed on receipt.
Identical duplicate chunks (a retried inscription) are idempotent; conflicting
duplicates are an error. The final bytes must hash to `id`, and `root` must
equal the Merkle root of the ordered chunks. This proves the bytes are exactly
those committed to; it does not prove they are useful weights. That is a
separate claim about training.

## 7. Payments and x402

Payment amounts are **integer atomic units** of an asset (lamports, wei,
sats, token base units). No floats anywhere.

A network identifier must be explicit: `solana-devnet`, `solana-mainnet`,
`ethereum-local`, `ethereum-sepolia`, `bitcoin-regtest`, ... Bare `mainnet` or
`testnet` is ambiguous between chains and is rejected. Unambiguous aliases
(`devnet`, `regtest`, `local`) may be accepted.

Settlement verification reads a node over plain JSON-RPC and requires:

1. the node is on the network the invoice names (Solana genesis hash, EVM
   chain id, Bitcoin `chain`);
2. the transaction is mined/confirmed and did not fail;
3. a transfer to the invoice recipient, of the invoice asset, of at least the
   invoice amount (underpayment is refused; overpayment settles the invoice
   once).

An invoice is identified by `invoice_id`. A settlement is recorded at most
once per `(network, tx)`; replaying it against the same or another invoice is
refused by a database uniqueness constraint, not by application optimism.

x402 v1 (HTTP 402 payments) is implemented as published: a resource answers
`402` with `{"x402Version":1,"error":...,"accepts":[PaymentRequirements]}`, the
client retries with a base64 `X-PAYMENT` header, and a facilitator exposes
`/verify` and `/settle`. Solana CAIP-2 network ids are `solana:<genesis hash>`.
The `exact` scheme requires exactly one `TransferChecked` of the required mint
and amount to an account owned by `payTo`; the facilitator fills only the
fee-payer signature slot, and only after verification. Address-table lookups
and extra instructions are refused explicitly.

## 8. Execution receipts

Schema `atlas.execution-receipt/1`. A receipt contains the model identity
(`release_id`, `model_commitment`, `manifest_hash`, `artifact_root`), the
SHA-256 of input and output, per-tool argument/result hashes, a status, an
environment summary, a nonce and a self-signature. It never contains prompts,
completions, tool arguments or results.

Trust model: a receipt proves that the holder of the signing key made this
statement about these hashes. It does **not** prove the work happened, that
the model was loaded, or that any particular hardware ran it. Binding to a
model is the hash comparison in step 6 above. Stronger claims require
independent attestation, which this specification does not define.

## 9. Trust levels

| Level | Question | Mechanism | Proves |
| --- | --- | --- | --- |
| 0 | Do the bytes match? | SHA-256 + Merkle root | Integrity only |
| 1 | Who claims them? | Ed25519 manifest signature | Authorship of a statement |
| 2 | Is it announced? | Signed chain memo | A publisher tied a commitment to a chain record |
| 3 | Are the parameters on-chain? | Chunk + index inscription | The committed bytes are retrievable from the chain |
| 4 | Did inference happen? | *not implemented* | Requires attestation or challenge protocols |

Do not describe level 2 or 3 as proof of level 4.

## 10. Test vectors (from the Genesis 0.1 release)

These are real values produced by the reference implementation. An
independent implementation should reproduce them from the same manifest:

```
manifest file                docs/evidence/genesis-0.1-manifest.json
release_id                   atl-0d84ac4d9ed126d2f8fb7e0d93ab404c
artifact_root                838ae57679759a22c921078fdcb514cdf6d227d416b2062cf349db1afec6bbd5
manifest_hash                0ae3bc8d9f46bc88196aad7712eecbf3de2d24fd7e4e465a80bf925fd3317d7b
model_commitment             02caff350030f104d5c93816556604f40d4297394e40c0ae5f3e1d7469801649
adapter sha256               1934d67a7ce95d2be931b216d47238867b7e220fcfe61ce262b7e36e246d604f
tiny artifact sha256         4f0850f3c5cf20ef6f47040d626372b4550da724cab7836261a9771403ee5ca5
tiny inscription chunks      11
tiny chunks root             7242bc42aa6b3c563695940f83c1fd9fed49e3f1e184d9da03de2d5d1cf5296c
publisher address            BMuoKq6t9STyhw5MeUfF9kYV6GKycCiSZJtafUyySajn
```

Canonical example: `{"a":1,"b":[true,null,"x"]}` encodes as
`{"a":1,"b":[true,null,"x"]}` (no spaces), and `{"b":2,"a":1}` encodes to the
same bytes as `{"a":1,"b":2}`.

## 11. Versioning

`protocol_version` is carried in the manifest and `p` in every memo. A
verifier must reject a version it does not implement rather than guess. New
optional manifest fields are compatible; changing a derived identifier's input
set is not, and requires a new protocol version.

## 12. Conformance checklist

- [ ] Rejects floats in signed data.
- [ ] Rejects absolute or traversing artifact paths.
- [ ] Recomputes `artifact_root` order-independently.
- [ ] Verifies Ed25519 over the canonical payload, not over raw file bytes.
- [ ] Compares `model_commitment` across chains rather than transaction ids.
- [ ] Treats amounts as integers and refuses ambiguous network names.
- [ ] Refuses replay of a `(network, tx)` settlement.
- [ ] States the trust level of every claim it displays.
