# Atlas and AAE: separate systems, possible future interoperation

AAE (Last Seat) and Atlas are independent projects. Nothing in this document
makes one a dependency of the other, and no AAE code, configuration, model or
deployment is imported, modified or required by Atlas.

At the time of writing, the AAE baseline was left untouched
(`be14609`, PR #187, tag `pre-graphics-overhaul-v1`). Any AAE work happens in
its own repository, under its own review.

## Why talk about interop at all

Both systems are local-first agent runtimes. A user may reasonably run both,
or move a conversation, a model or an agent identity between them. Interop is
useful only if it goes through formats that either side can implement alone.

## Candidate shared surfaces

These are *proposals*, not implemented agreements:

1. **Model manifests.** The `atlas.model-manifest/1` format
   ([spec/INTEROP.md](../spec/INTEROP.md)) is a hash-and-signature envelope
   around arbitrary files. Any runtime could emit or consume one without
   linking Atlas code.
2. **Execution receipts.** `atlas.execution-receipt/1` is hash-only and
   self-signed. It is a natural audit record to exchange between runtimes,
   with the same stated trust limits.
3. **Payments.** x402 v1 is an open HTTP convention. An AAE service and an
   Atlas service could both charge through it without sharing an
   implementation.
4. **Agent identity documents.** A signed identity with a `did:key`-style
   identifier could be recognized by both, as a *claim* rather than an
   authority.

## Principles for any future work

* No AAE code or dependency in Atlas, and none in the other direction.
* Interop through versioned, documented file formats and HTTP, never through
  shared mutable state.
* Each side verifies independently; neither is trusted by the other.
* AAE's decisions belong to AAE's maintainers. Atlas can publish a format and
  a conformance script; it cannot declare AAE compatible.
* No user data leaves either runtime unless the user explicitly exports it.

## What exists today

Only on the Atlas side: the spec, the reference verifier
(`spec/verify_manifest.py`) and the receipt format. There is no AAE
integration, and none is claimed.
