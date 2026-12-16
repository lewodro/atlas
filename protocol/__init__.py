"""Atlas protocol: verifiable model artifacts, identities and payments.

The package is intentionally independent of the Atlas web UI and of any
particular model provider. Everything here can be used from a script:

    from protocol import manifest, keys, cas

    key = keys.Keypair.load("publisher")
    doc = manifest.build("path/to/model", model_id="atlas-genesis", ...)
    signed = manifest.sign(doc, key)
    manifest.verify_manifest(signed, "path/to/model")
"""

from . import canonical, cas, encoding, keys, manifest  # noqa: F401

__all__ = ["canonical", "cas", "encoding", "keys", "manifest"]
