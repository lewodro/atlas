"""`atlas model`, `atlas agent`, `atlas payment`, `atlas receipt`.

This module is the command surface for the Atlas protocol. It deliberately
uses only the standard library plus the protocol package, so provenance and
payment checks work without the web UI, an LLM or a running Ollama.
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import sys
import time
from pathlib import Path

from protocol import atlas_id
from protocol import keys as keymod
from protocol import manifest as manifestmod
from protocol import paths
from protocol.cas import Store
from protocol.chains import get_adapter
from protocol.distribution import DistributionError, fetch as fetch_artifacts, reconstruct
from protocol.registry import Registry

DEFAULT_WEIGHT_PATTERNS = (
    "*.safetensors", "*.gguf", "*.bin",
    "config.json", "tokenizer.json", "tokenizer.model",
    "generation_config.json",
)


def _emit(data, as_json: bool, human: str | None = None) -> None:
    if as_json:
        print(json.dumps(data, indent=2, sort_keys=True))
    else:
        print(human if human is not None else json.dumps(data, indent=2, sort_keys=True))


def _expand(directory: Path, patterns: list[str], exclude: set[str]) -> list[str]:
    found: list[str] = []
    for pattern in patterns:
        if any(char in pattern for char in "*?["):
            matches = glob.glob(str(directory / pattern), recursive="**" in pattern)
        else:
            candidate = directory / pattern
            matches = [str(candidate)] if candidate.exists() else []
        for match in matches:
            path = Path(match)
            if not path.is_file():
                continue
            relative = path.relative_to(directory).as_posix()
            if relative in exclude or relative in found:
                continue
            found.append(relative)
    return sorted(found)


def _parse_locations(values: list[str]) -> list[dict]:
    rows = []
    for value in values:
        if "=" not in value:
            raise SystemExit(f"--location expects KIND=URI, got {value!r}")
        kind, uri = value.split("=", 1)
        rows.append({"kind": kind.strip(), "uri": uri.strip()})
    return rows


# ------------------------------------------------------------------ payment

def _payments():
    from protocol.payments.store import InvoiceStore
    return InvoiceStore(paths.payments_db())


def cmd_payment_invoice(args) -> int:
    from protocol.payments.models import PaymentError, default_expiry
    expires = args.expires_at or (default_expiry(args.expires_in)
                                  if args.expires_in else None)
    metadata = json.loads(args.metadata) if args.metadata else None
    try:
        invoice = _payments().create(
            service=args.service, amount=args.amount, asset=args.asset,
            network=args.network, pay_to=args.pay_to, description=args.description,
            expires_at=expires, metadata=metadata,
        )
    except PaymentError as exc:
        print(f"invoice: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(invoice.record(), indent=2, sort_keys=True))
    return 0


def cmd_payment_list(args) -> int:
    rows = [invoice.record() for invoice in _payments().list(args.status, args.limit)]
    if args.json:
        print(json.dumps(rows, indent=2, sort_keys=True))
        return 0
    if not rows:
        print("no invoices")
        return 0
    for row in rows:
        print(f"{row['invoice_id']}  {row['status']:<10} {row['paid_amount']}/"
              f"{row['amount']} {row['asset']}  {row['network']}  {row['service']}")
    return 0


def cmd_payment_show(args) -> int:
    store = _payments()
    invoice = store.get(args.invoice_id)
    if invoice is None:
        print(f"unknown invoice: {args.invoice_id}", file=sys.stderr)
        return 1
    payload = {"invoice": invoice.record(), "settlements": store.settlements(invoice.id),
               "events": store.events(invoice.id)}
    print(json.dumps(payload, indent=2, sort_keys=True))
    return 0


def cmd_payment_verify(args) -> int:
    from protocol.payments import verify as verifier
    from protocol.payments.models import PaymentError
    invoice = _payments().get(args.invoice_id)
    if invoice is None:
        print(f"unknown invoice: {args.invoice_id}", file=sys.stderr)
        return 1
    try:
        result = verifier.verify(invoice, args.tx,
                                 min_confirmations=args.min_confirmations)
    except (PaymentError, OSError) as exc:
        print(json.dumps({"ok": False, "reason": str(exc)}, indent=2))
        return 1
    print(json.dumps({
        "ok": True, "amount": result.amount, "asset": result.asset,
        "pay_to": result.pay_to, "payer": result.payer,
        "confirmations": result.confirmations, "block": result.block,
        "evidence": result.evidence,
    }, indent=2, sort_keys=True))
    return 0


def cmd_payment_settle(args) -> int:
    from protocol.payments import verify as verifier
    from protocol.payments.models import PaymentError
    store = _payments()
    invoice = store.get(args.invoice_id)
    if invoice is None:
        print(f"unknown invoice: {args.invoice_id}", file=sys.stderr)
        return 1
    try:
        evidence = verifier.verify(invoice, args.tx,
                                   min_confirmations=args.min_confirmations)
        result = store.record_settlement(invoice.id, evidence, invoice.network, args.tx)
    except PaymentError as exc:
        print(json.dumps({"ok": False, "reason": str(exc)}, indent=2))
        return 1
    except OSError as exc:
        print(json.dumps({"ok": False, "reason": str(exc)}, indent=2))
        return 1
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


def cmd_payment_claim(args) -> int:
    from protocol.payments.models import PaymentError
    try:
        result = _payments().claim(args.invoice_id, args.worker)
    except PaymentError as exc:
        print(f"claim refused: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if result.get("claimed") else 1


def cmd_payment_fulfil(args) -> int:
    from protocol.payments.models import PaymentError
    result = json.loads(args.result) if args.result else None
    try:
        invoice = _payments().fulfil(args.invoice_id, worker=args.worker, result=result)
    except PaymentError as exc:
        print(f"fulfil refused: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(invoice.record(), indent=2, sort_keys=True))
    return 0


def cmd_payment_fail(args) -> int:
    from protocol.payments.models import PaymentError
    try:
        invoice = _payments().fail(args.invoice_id, args.reason)
    except PaymentError as exc:
        print(f"fail refused: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(invoice.record(), indent=2, sort_keys=True))
    return 0


def cmd_payment_expire(args) -> int:
    from protocol.payments.models import PaymentError
    try:
        invoice = _payments().expire(args.invoice_id)
    except PaymentError as exc:
        print(f"expire refused: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(invoice.record(), indent=2, sort_keys=True))
    return 0


def cmd_payment_cancel(args) -> int:
    from protocol.payments.models import PaymentError
    try:
        invoice = _payments().cancel(args.invoice_id, args.reason)
    except PaymentError as exc:
        print(f"cancel refused: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(invoice.record(), indent=2, sort_keys=True))
    return 0


def cmd_payment_approve(args) -> int:
    from protocol.payments import policy as policymod
    from protocol.payments.verify import canonical_network
    keypair = keymod.Keypair.load(args.key, Path(args.key_dir) if args.key_dir else None)
    approval = policymod.make_approval(
        keypair, amount=args.amount, asset=args.asset,
        network=canonical_network(args.network), pay_to=args.pay_to,
        expires_at=int(time.time()) + args.expires_in, note=args.note,
    )
    text = json.dumps(approval, indent=2, sort_keys=True) + "\n"
    if args.out:
        target = Path(args.out).expanduser()
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
        print(json.dumps({"ok": True, "approval": str(target),
                          "terms_sha256": approval["terms_sha256"],
                          "approver": approval["approver"]}, indent=2))
    else:
        print(text, end="")
    return 0


def cmd_payment_policy_check(args) -> int:
    from protocol.payments import policy as policymod
    from protocol.payments.verify import canonical_network
    path = Path(args.policy).expanduser() if args.policy else \
        paths.protocol_dir() / "x402-policy.json"
    if not path.is_file():
        print(f"no policy file at {path}; write one or pass --policy", file=sys.stderr)
        return 2
    approval = None
    if args.approval:
        approval = json.loads(Path(args.approval).expanduser().read_text(encoding="utf-8"))
    try:
        decision = policymod.SpendingPolicy.load(path).check(
            amount=args.amount, asset=args.asset,
            network=canonical_network(args.network), pay_to=args.pay_to,
            spent_today=args.spent_today, approval=approval,
        )
    except policymod.PolicyError as exc:
        print(json.dumps({"ok": False, "reason": str(exc)}, indent=2))
        return 2
    print(json.dumps(decision, indent=2, sort_keys=True))
    return 0 if decision["ok"] else 1


# ------------------------------------------------------------------ agent

def _load_key(args) -> keymod.Keypair:
    return keymod.Keypair.load(args.key, Path(args.key_dir) if args.key_dir else None)


def cmd_agent_keygen(args) -> int:
    keypair = keymod.Keypair.generate()
    try:
        path = keypair.save(args.name, Path(args.directory) if args.directory else None)
    except FileExistsError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    print(json.dumps({
        "name": args.name, "path": str(path), "public_key": keypair.public_key,
        "address": keypair.address, "key_id": keypair.key_id,
    }, indent=2))
    return 0


def cmd_agent_create(args) -> int:
    try:
        keypair = _load_key(args)
    except (FileNotFoundError, PermissionError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    model = None
    if args.model_release:
        record = Registry().get_manifest(args.model_release)
        if not record:
            print(f"unknown model release: {args.model_release}", file=sys.stderr)
            return 2
        model = atlas_id.model_reference(record)
    document = atlas_id.create(
        keypair, args.display_name, operator=args.operator, model=model,
        capabilities=args.capability,
        services=json.loads(args.services) if args.services else None,
    )
    if args.solana:
        document = atlas_id.add_solana_payment(document, keypair)
    path = atlas_id.save(document)
    print(json.dumps({
        "ok": True, "agent_id": document["agent_id"], "did": document["did"],
        "public_key": document["public_key"], "address": keypair.address,
        "path": str(path), "version": document["version"],
        "file": path.name,
    }, indent=2))
    return 0


def cmd_agent_list(args) -> int:
    rows = atlas_id.list_agents()
    if args.json:
        print(json.dumps(rows, indent=2))
        return 0
    for row in rows:
        print(f"{row['agent_id']}  v{row['version']}  {row['display_name']}")
    if not rows:
        print("no local identities; create one with `atlas agent create --display-name ...`")
    return 0


def cmd_agent_show(args) -> int:
    document = atlas_id.load(args.agent_id) if args.agent_id else None
    if document is None:
        rows = atlas_id.list_agents()
        if len(rows) == 1:
            document = rows[0]
        else:
            print("specify an agent id", file=sys.stderr)
            return 2
    print(json.dumps(document, indent=2, sort_keys=True))
    return 0


def cmd_agent_verify(args) -> int:
    if args.file:
        document = json.loads(Path(args.file).expanduser().read_text(encoding="utf-8"))
    else:
        document = atlas_id.load(args.agent_id) if args.agent_id else None
        if document is None and not args.agent_id:
            rows = atlas_id.list_agents()
            document = rows[0] if len(rows) == 1 else None
    if document is None:
        print("unknown agent", file=sys.stderr)
        return 2
    result = atlas_id.verify(document, require_payment_proofs=args.require_payment_proofs)
    result["signature_valid"] = atlas_id.verify_document(document)
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if result["ok"] else 1


def cmd_agent_update(args) -> int:
    document = atlas_id.load(args.agent_id)
    if document is None:
        print("unknown agent", file=sys.stderr)
        return 2
    keypair = _load_key(args)
    changes = {}
    if args.display_name:
        changes["display_name"] = args.display_name
    if args.operator is not None:
        changes["operator"] = args.operator
    if args.capability:
        changes["capabilities"] = sorted(set(args.capability))
    if args.model_release:
        record = Registry().get_manifest(args.model_release)
        if not record:
            print(f"unknown model release: {args.model_release}", file=sys.stderr)
            return 2
        changes["model"] = atlas_id.model_reference(record)
    try:
        updated = atlas_id.update(document, keypair, **changes)
    except atlas_id.IdentityError as exc:
        print(f"update refused: {exc}", file=sys.stderr)
        return 1
    path = atlas_id.save(updated)
    print(json.dumps({"ok": True, "agent_id": updated["agent_id"],
                      "version": updated["version"], "path": str(path)}, indent=2))
    return 0


def cmd_agent_link_payment(args) -> int:
    document = atlas_id.load(args.agent_id) if args.agent_id else None
    if document is None:
        rows = atlas_id.list_agents()
        document = rows[0] if len(rows) == 1 else None
    if document is None:
        print("specify an agent id", file=sys.stderr)
        return 2
    keypair = _load_key(args)
    try:
        if args.network == "solana":
            updated = atlas_id.add_solana_payment(document, keypair)
        elif args.network == "ethereum":
            if not args.address or not args.signature:
                print("ethereum needs --address and an EIP-191 --signature", file=sys.stderr)
                return 2
            updated = atlas_id.add_eip191_payment(document, keypair, args.address,
                                                  args.signature)
        else:
            print(f"unsupported payment network: {args.network}", file=sys.stderr)
            return 2
    except atlas_id.IdentityError as exc:
        print(f"link refused: {exc}", file=sys.stderr)
        return 1
    path = atlas_id.save(updated)
    result = atlas_id.verify(updated, require_payment_proofs=True)
    print(json.dumps({**result, "path": str(path), "version": updated["version"]},
                     indent=2, sort_keys=True))
    return 0 if result["ok"] else 1


# ------------------------------------------------------------------ model

def cmd_model_hash(args) -> int:
    results = []
    for pattern in args.paths:
        for match in glob.glob(pattern):
            path = Path(match)
            if not path.is_file():
                continue
            digest, size = manifestmod.hash_and_size(path)
            results.append({"path": str(path), "size": size, "sha256": digest})
    if not results:
        print("no files matched", file=sys.stderr)
        return 2
    for row in results:
        if args.json:
            continue
        print(f"{row['sha256']}  {row['size']:>12}  {row['path']}")
    if args.json:
        print(json.dumps(results, indent=2))
    return 0


def cmd_model_keygen(args) -> int:
    directory = Path(args.directory).expanduser() if args.directory else None
    keypair = keymod.Keypair.generate()
    try:
        path = keypair.save(args.name, directory)
    except FileExistsError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    print(json.dumps({
        "name": args.name,
        "path": str(path),
        "public_key": keypair.public_key,
        "key_id": keypair.key_id,
        "address": keypair.address,
        "note": "The private key stays in this file. Never paste it into a model prompt.",
    }, indent=2))
    return 0


def cmd_model_manifest(args) -> int:
    directory = Path(args.directory).expanduser().resolve()
    exclude = set(args.exclude or [])
    weights = _expand(directory, args.weights or list(DEFAULT_WEIGHT_PATTERNS), exclude)
    adapters = _expand(directory, args.adapters, exclude) if args.adapters else []
    extras = _expand(directory, args.extra, exclude) if args.extra else []
    if not weights:
        print("no weight files found; pass --weights", file=sys.stderr)
        return 2
    try:
        document = manifestmod.build(
            directory,
            model_id=args.model_id,
            release=args.release,
            weights=weights,
            adapters=adapters,
            extras=extras,
            base_model={
                "id": args.base_model,
                "revision": args.base_revision,
                "license": args.base_license,
            },
            architecture=args.architecture,
            parameters=args.parameters,
            quantization=args.quantization,
            license=args.license,
            locations=_parse_locations(args.location or []),
            dataset_commitment=args.dataset_commitment,
            evaluation_commitment=args.evaluation_commitment,
            created_at=args.created_at,
            previous=args.previous,
            metadata=json.loads(args.metadata) if args.metadata else None,
        )
    except manifestmod.ManifestError as exc:
        print(f"manifest: {exc}", file=sys.stderr)
        return 2
    signed = False
    if not args.no_sign:
        try:
            keypair = keymod.Keypair.load(args.key, Path(args.key_dir) if args.key_dir else None)
        except (FileNotFoundError, PermissionError) as exc:
            print(f"signing key: {exc}", file=sys.stderr)
            return 2
        document = manifestmod.sign(document, keypair)
        signed = True
    out = Path(args.out).expanduser() if args.out else directory / "atlas-manifest.json"
    manifestmod.dump(document, out)
    Registry().add_manifest(document)
    print(json.dumps({
        "ok": True,
        "manifest": str(out),
        "signed": signed,
        "release_id": document["release_id"],
        "artifact_root": document["artifact_root"],
        "commitment": manifestmod.commitment(document),
        "weights": len(document["weights"]),
        "adapters": len(document["adapters"]),
        "extras": len(document.get("extras", [])),
    }, indent=2))
    return 0


def cmd_model_verify(args) -> int:
    path = Path(args.manifest).expanduser()
    try:
        document = manifestmod.load(path)
    except (OSError, ValueError) as exc:
        _emit({"ok": False, "reason": str(exc)}, args.json)
        return 1
    directory = Path(args.directory).expanduser() if args.directory else None
    result = manifestmod.verify_manifest(
        document, directory, require_signature=not args.allow_unsigned,
    )
    result["manifest"] = str(path)
    if args.json:
        _emit(result, True)
    else:
        print("verified" if result["ok"] else "FAILED")
        for key in ("release_id", "artifact_root", "commitment", "checked", "reason"):
            if key in result:
                print(f"  {key}: {result[key]}")
    return 0 if result["ok"] else 1


def cmd_model_list(args) -> int:
    rows = Registry().manifests()
    if args.json:
        print(json.dumps(rows, indent=2))
        return 0
    if not rows:
        print("no local manifests yet; create one with `atlas model manifest`")
        return 0
    for row in rows:
        print(f"{row['release_id']}  {row['model_id']}@{row['release']}  "
              f"{row['license']}  {row['created_at']}")
    return 0


def cmd_model_show(args) -> int:
    document = Registry().get_manifest(args.release_id)
    if not document:
        print(f"unknown release: {args.release_id}", file=sys.stderr)
        return 1
    print(json.dumps(document, indent=2, sort_keys=True))
    return 0


def cmd_model_publish(args) -> int:
    document = manifestmod.load(Path(args.manifest).expanduser())
    keypair = keymod.Keypair.load(args.key, Path(args.key_dir) if args.key_dir else None)
    adapter = get_adapter(args.chain)
    options = {}
    if args.chain == "ethereum":
        options["registry"] = getattr(args, "registry", None)
    try:
        publication = adapter.publish(
            document, keypair, network=args.network, rpc_url=args.rpc_url,
            allow_mainnet=args.allow_mainnet, confirm=not args.no_confirm,
            **options,
        )
    except Exception as exc:
        print(f"publish failed: {exc}", file=sys.stderr)
        return 1
    record = publication.record()
    Registry().add_publication(record)
    print(json.dumps(record, indent=2, sort_keys=True))
    return 0


def cmd_model_check(args) -> int:
    adapter = get_adapter(args.chain)
    document = manifestmod.load(Path(args.manifest).expanduser()) if args.manifest else None
    options = {}
    if args.chain == "ethereum":
        options["registry"] = getattr(args, "registry", None)
    try:
        result = adapter.verify_publication(
            args.tx, network=args.network, rpc_url=args.rpc_url,
            allow_mainnet=args.allow_mainnet, document=document, **options,
        )
    except Exception as exc:
        print(f"verification failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if result.get("ok") else 1


def cmd_model_airdrop(args) -> int:
    keypair = keymod.Keypair.load(args.key, Path(args.key_dir) if args.key_dir else None)
    adapter = get_adapter("solana")
    try:
        result = adapter.airdrop(keypair.address, args.lamports,
                                 network=args.network, rpc_url=args.rpc_url)
    except Exception as exc:
        print(f"airdrop failed: {exc}", file=sys.stderr)
        return 1
    result["address"] = keypair.address
    print(json.dumps(result, indent=2))
    return 0


def cmd_model_publications(args) -> int:
    rows = Registry().publications(args.release_id, args.chain)
    print(json.dumps(rows, indent=2, sort_keys=True))
    return 0


def cmd_model_inscribe(args) -> int:
    data = Path(args.file).expanduser().read_bytes()
    keypair = keymod.Keypair.load(args.key, Path(args.key_dir) if args.key_dir else None)
    adapter = get_adapter(args.chain)
    try:
        result = adapter.inscribe(
            data, keypair, release_id=args.release_id,
            model_commitment=args.model_commitment, network=args.network,
            rpc_url=args.rpc_url, allow_mainnet=args.allow_mainnet,
        )
    except Exception as exc:
        print(f"inscription failed: {exc}", file=sys.stderr)
        return 1
    result["file"] = args.file
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


def cmd_model_inscription(args) -> int:
    """Resolve an inscription from chain data and prove the bytes are intact."""
    from protocol import tiny_model
    from protocol.canonical import sha256_bytes

    adapter = get_adapter(args.chain)
    if args.chain != "solana":
        print("inscription reconstruction is currently implemented for solana",
              file=sys.stderr)
        return 2
    try:
        result = adapter.resolve_inscription(
            args.inscription_id, args.publisher, network=args.network,
            rpc_url=args.rpc_url, allow_mainnet=args.allow_mainnet,
        )
    except Exception as exc:
        print(f"resolution failed: {exc}", file=sys.stderr)
        return 1
    data = result.pop("data")
    digest = sha256_bytes(data)
    report = {
        **result,
        "ok": digest == args.inscription_id,
        "sha256": digest,
    }
    if args.output:
        target = Path(args.output).expanduser()
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        report["written"] = str(target)
    if args.expect:
        expected = Path(args.expect).expanduser().read_bytes()
        report["matches_file"] = expected == data
        report["ok"] = report["ok"] and expected == data
    if args.tiny:
        model = tiny_model.loads(data)
        header = model["header"]
        report["tiny_model"] = {
            "schema": header.get("schema"),
            "task": header.get("task"),
            "metrics": header.get("metrics"),
            "reencoded_exactly": tiny_model.reencode(model) == data,
        }
        report["ok"] = report["ok"] and report["tiny_model"]["reencoded_exactly"]
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if report["ok"] else 1


def cmd_model_deploy_evm(args) -> int:
    adapter = get_adapter("ethereum")
    try:
        result = adapter.deploy(rpc_url=args.rpc_url, network=args.network,
                                allow_mainnet=args.allow_mainnet)
    except Exception as exc:
        print(f"deployment failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


def cmd_model_resolve(args) -> int:
    adapter = get_adapter(args.chain)
    if args.chain != "ethereum":
        print("resolve is currently implemented for ethereum; use `model check` "
              "with a transaction for other chains", file=sys.stderr)
        return 2
    try:
        result = adapter.resolve(args.release_id, network=args.network,
                                 rpc_url=args.rpc_url, registry=args.registry)
    except Exception as exc:
        print(f"resolve failed: {exc}", file=sys.stderr)
        return 1
    if result is None:
        print(json.dumps({"ok": False, "reason": "unknown release"}, indent=2))
        return 1
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


def cmd_model_fetch(args) -> int:
    document = manifestmod.load(Path(args.manifest).expanduser())
    try:
        result = fetch_artifacts(
            document, Path(args.directory).expanduser(),
            Store(paths.cas_dir()), extra_mirrors=args.mirror or [],
            gateway=args.gateway,
        )
    except (DistributionError, OSError) as exc:
        print(f"fetch failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


def cmd_model_reconstruct(args) -> int:
    document = manifestmod.load(Path(args.manifest).expanduser())
    try:
        result = reconstruct(
            document, Path(args.source).expanduser(), Path(args.directory).expanduser()
        )
    except (DistributionError, OSError) as exc:
        print(f"reconstruction failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


def cmd_model_store(args) -> int:
    store = Store(paths.cas_dir())
    if args.action == "stats":
        print(json.dumps(store.stats(), indent=2))
        return 0
    if args.action == "add":
        for pattern in args.paths:
            for match in glob.glob(pattern):
                digest, size = store.add_file(match)
                print(f"{digest}  {size:>12}  {match}")
        return 0
    print("usage: atlas model store {stats|add}", file=sys.stderr)
    return 2


# ------------------------------------------------------------------ receipt

def _hash_arg(value: str | None, file: str | None, name: str) -> str | None:
    from protocol import receipts
    if value and file:
        raise SystemExit(f"pass --{name}-hash or --{name}-file, not both")
    if value:
        return value
    if file:
        return receipts.hash_file(Path(file).expanduser())
    return None


def _tool_call(spec: str) -> dict:
    from protocol import receipts
    parts = spec.split(":", 2)
    if len(parts) < 1 or not parts[0]:
        raise SystemExit("--tool needs NAME[:ARGUMENTS_FILE[:RESULT_FILE]]")
    record = {"name": parts[0]}
    if len(parts) > 1 and parts[1]:
        record["arguments_hash"] = receipts.hash_file(Path(parts[1]).expanduser())
    if len(parts) > 2 and parts[2]:
        record["result_hash"] = receipts.hash_file(Path(parts[2]).expanduser())
    return record


def cmd_receipt_create(args) -> int:
    from protocol import receipts
    document = manifestmod.load(Path(args.manifest).expanduser())
    keypair = keymod.Keypair.load(args.key, Path(args.key_dir) if args.key_dir else None)
    try:
        receipt = receipts.build(
            model=document, keypair=keypair,
            input_hash=_hash_arg(args.input_hash, args.input_file, "input"),
            output_hash=_hash_arg(args.output_hash, args.output_file, "output"),
            tool_calls=[_tool_call(spec) for spec in args.tool or []],
            status=args.status, error=args.error,
            started_at=args.started_at, finished_at=args.finished_at,
            agent_id=args.agent_id,
        )
        signed = receipts.sign(receipt, keypair)
    except receipts.ReceiptError as exc:
        print(f"receipt: {exc}", file=sys.stderr)
        return 2
    text = receipts.to_json(signed)
    if args.out:
        target = Path(args.out).expanduser()
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
        print(json.dumps({"ok": True, "receipt": str(target),
                          "receipt_id": signed["receipt_id"],
                          "input_sha256": signed["execution"]["input_sha256"],
                          "output_sha256": signed["execution"]["output_sha256"]},
                         indent=2))
    else:
        print(text, end="")
    return 0


def cmd_receipt_verify(args) -> int:
    from protocol import receipts
    try:
        receipt = receipts.load(Path(args.receipt).expanduser())
    except (OSError, ValueError) as exc:
        print(json.dumps({"ok": False, "reason": str(exc)}, indent=2))
        return 1
    document = manifestmod.load(Path(args.manifest).expanduser()) if args.manifest else None
    result = receipts.verify_receipt(receipt, document)
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if result["ok"] else 1


def cmd_receipt_show(args) -> int:
    from protocol import receipts
    try:
        receipt = receipts.load(Path(args.receipt).expanduser())
    except (OSError, ValueError) as exc:
        print(f"receipt: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(receipt, indent=2, sort_keys=True))
    return 0


# ------------------------------------------------------------------ doctor

def cmd_doctor(args) -> int:
    from protocol import studio
    result = studio.doctor(chain=args.chain, network=args.network,
                           rpc_url=args.rpc_url)
    if args.json:
        print(json.dumps(result, indent=2, sort_keys=True))
    else:
        print(f"protocol dir: {result['protocol_dir']}")
        for check in result["checks"]:
            print(f"  {check['status']:<4}  {check['name']:<22} {check['detail']}")
        print("ok" if result["ok"] else "problems found")
    return 0 if result["ok"] else 1


def cmd_receipt_list(args) -> int:
    from protocol import studio
    rows = studio.receipts()
    if args.json:
        print(json.dumps(rows, indent=2, sort_keys=True))
        return 0
    if not rows:
        print("no saved receipts")
        return 0
    for row in rows:
        print(f"{row.get('receipt_id') or row['file']}  {row.get('status', '?'):<7} "
              f"{row.get('model_commitment', '')[:16]}  {row.get('created_at', '')}")
    return 0


# ------------------------------------------------------------------ parser

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="atlas", description="Atlas protocol commands")
    groups = parser.add_subparsers(dest="group", required=True)

    model = groups.add_parser("model", help="model artifacts and manifests")
    actions = model.add_subparsers(dest="action", required=True)

    hash_cmd = actions.add_parser("hash", help="streaming SHA-256 of files")
    hash_cmd.add_argument("paths", nargs="+")
    hash_cmd.add_argument("--json", action="store_true")
    hash_cmd.set_defaults(func=cmd_model_hash)

    keygen = actions.add_parser("keygen", help="create an Ed25519 publisher key")
    keygen.add_argument("--name", default="publisher")
    keygen.add_argument("--directory")
    keygen.set_defaults(func=cmd_model_keygen)

    make = actions.add_parser("manifest", help="hash a model directory and sign a manifest")
    make.add_argument("directory")
    make.add_argument("--model-id", required=True)
    make.add_argument("--release", required=True)
    make.add_argument("--weights", nargs="*")
    make.add_argument("--adapters", nargs="*")
    make.add_argument("--extra", action="append",
                      help="additional distributed files (globs); repeatable")
    make.add_argument("--exclude", nargs="*")
    make.add_argument("--base-model", required=True)
    make.add_argument("--base-revision", default="main")
    make.add_argument("--base-license", default="")
    make.add_argument("--architecture", required=True)
    make.add_argument("--parameters", type=int, required=True)
    make.add_argument("--quantization", default="none")
    make.add_argument("--license", required=True)
    make.add_argument("--dataset-commitment")
    make.add_argument("--evaluation-commitment")
    make.add_argument("--location", action="append")
    make.add_argument("--previous")
    make.add_argument("--created-at")
    make.add_argument("--metadata", help="JSON object with extra non-secret metadata")
    make.add_argument("--key", default="publisher")
    make.add_argument("--key-dir")
    make.add_argument("--no-sign", action="store_true")
    make.add_argument("--out")
    make.set_defaults(func=cmd_model_manifest)

    verify = actions.add_parser("verify", help="verify a manifest and its artifacts")
    verify.add_argument("manifest")
    verify.add_argument("--dir", dest="directory")
    verify.add_argument("--allow-unsigned", action="store_true")
    verify.add_argument("--json", action="store_true")
    verify.set_defaults(func=cmd_model_verify)

    listing = actions.add_parser("list", help="local manifests")
    listing.add_argument("--json", action="store_true")
    listing.set_defaults(func=cmd_model_list)

    show = actions.add_parser("show", help="print one manifest")
    show.add_argument("release_id")
    show.set_defaults(func=cmd_model_show)

    fetch = actions.add_parser("fetch", help="download artifacts and verify every hash")
    fetch.add_argument("manifest")
    fetch.add_argument("--dir", dest="directory", required=True)
    fetch.add_argument("--mirror", action="append",
                       help="URL template; {sha256} and {path} expand per artifact")
    fetch.add_argument("--gateway", help="IPFS HTTP gateway for ipfs:// locations")
    fetch.set_defaults(func=cmd_model_fetch)

    rebuild = actions.add_parser("reconstruct", help="copy and verify a local artifact set")
    rebuild.add_argument("manifest")
    rebuild.add_argument("--source", required=True)
    rebuild.add_argument("--dir", dest="directory", required=True)
    rebuild.set_defaults(func=cmd_model_reconstruct)

    publish = actions.add_parser("publish", help="publish a signed manifest commitment on a chain")
    publish.add_argument("manifest")
    publish.add_argument("--chain", default="solana")
    publish.add_argument("--network", default="devnet")
    publish.add_argument("--rpc-url")
    publish.add_argument("--key", default="publisher")
    publish.add_argument("--key-dir")
    publish.add_argument("--allow-mainnet", action="store_true")
    publish.add_argument("--no-confirm", action="store_true")
    publish.add_argument("--registry", help="EVM registry contract address")
    publish.set_defaults(func=cmd_model_publish)

    check = actions.add_parser("check", help="verify a published commitment from chain data")
    check.add_argument("tx")
    check.add_argument("--chain", default="solana")
    check.add_argument("--network", default="devnet")
    check.add_argument("--rpc-url")
    check.add_argument("--manifest")
    check.add_argument("--allow-mainnet", action="store_true")
    check.add_argument("--registry", help="EVM registry contract address")
    check.set_defaults(func=cmd_model_check)

    airdrop = actions.add_parser("airdrop", help="request devnet SOL for a local key")
    airdrop.add_argument("--network", default="devnet")
    airdrop.add_argument("--rpc-url")
    airdrop.add_argument("--key", default="publisher")
    airdrop.add_argument("--key-dir")
    airdrop.add_argument("--lamports", type=int, default=1_000_000_000)
    airdrop.set_defaults(func=cmd_model_airdrop)

    publications = actions.add_parser("publications", help="local publication records")
    publications.add_argument("--release-id")
    publications.add_argument("--chain")
    publications.set_defaults(func=cmd_model_publications)

    inscribe = actions.add_parser("inscribe", help="store real parameter bytes on a chain")
    inscribe.add_argument("file")
    inscribe.add_argument("--release-id", required=True)
    inscribe.add_argument("--model-commitment", required=True)
    inscribe.add_argument("--chain", default="solana")
    inscribe.add_argument("--network", default="devnet")
    inscribe.add_argument("--rpc-url")
    inscribe.add_argument("--key", default="publisher")
    inscribe.add_argument("--key-dir")
    inscribe.add_argument("--allow-mainnet", action="store_true")
    inscribe.set_defaults(func=cmd_model_inscribe)

    inscription = actions.add_parser(
        "inscription", help="reconstruct inscribed bytes and verify the hash")
    inscription.add_argument("inscription_id")
    inscription.add_argument("--publisher", required=True)
    inscription.add_argument("--chain", default="solana")
    inscription.add_argument("--network", default="devnet")
    inscription.add_argument("--rpc-url")
    inscription.add_argument("--allow-mainnet", action="store_true")
    inscription.add_argument("--output", help="write the reconstructed bytes here")
    inscription.add_argument("--expect", help="compare against this local file")
    inscription.add_argument("--tiny", action="store_true",
                             help="parse the bytes as an atlas tiny model")
    inscription.set_defaults(func=cmd_model_inscription)

    deploy_evm = actions.add_parser("deploy-evm", help="deploy the Atlas registry contract")
    deploy_evm.add_argument("--network", default="local")
    deploy_evm.add_argument("--rpc-url", default="http://127.0.0.1:8545")
    deploy_evm.add_argument("--allow-mainnet", action="store_true")
    deploy_evm.set_defaults(func=cmd_model_deploy_evm)

    resolve = actions.add_parser("resolve", help="read a published release from a chain")
    resolve.add_argument("release_id")
    resolve.add_argument("--chain", default="ethereum")
    resolve.add_argument("--network", default="local")
    resolve.add_argument("--rpc-url", default="http://127.0.0.1:8545")
    resolve.add_argument("--registry")
    resolve.set_defaults(func=cmd_model_resolve)

    store = actions.add_parser("store", help="content-addressed artifact store")
    store.add_argument("store_command", nargs="?", default="stats",
                       choices=["stats", "add"])
    store.add_argument("paths", nargs="*")
    store.set_defaults(func=cmd_model_store)

    agent = groups.add_parser("agent", help="Atlas ID identities")
    agent_actions = agent.add_subparsers(dest="action", required=True)

    agent_keygen = agent_actions.add_parser("keygen", help="create an identity key")
    agent_keygen.add_argument("--name", default="agent")
    agent_keygen.add_argument("--directory")
    agent_keygen.set_defaults(func=cmd_agent_keygen)

    agent_create = agent_actions.add_parser("create", help="create a signed identity")
    agent_create.add_argument("--display-name", required=True)
    agent_create.add_argument("--key", default="agent")
    agent_create.add_argument("--key-dir")
    agent_create.add_argument("--operator")
    agent_create.add_argument("--model-release")
    agent_create.add_argument("--capability", action="append")
    agent_create.add_argument("--services", help="JSON list of services")
    agent_create.add_argument("--solana", action="store_true",
                              help="bind the identity key's Solana address")
    agent_create.set_defaults(func=cmd_agent_create)

    agent_list = agent_actions.add_parser("list", help="local identities")
    agent_list.add_argument("--json", action="store_true")
    agent_list.set_defaults(func=cmd_agent_list)

    agent_show = agent_actions.add_parser("show", help="print one identity")
    agent_show.add_argument("agent_id", nargs="?")
    agent_show.set_defaults(func=cmd_agent_show)

    agent_verify = agent_actions.add_parser("verify", help="verify a signed identity")
    agent_verify.add_argument("agent_id", nargs="?")
    agent_verify.add_argument("--file")
    agent_verify.add_argument("--require-payment-proofs", action="store_true")
    agent_verify.set_defaults(func=cmd_agent_verify)

    agent_update = agent_actions.add_parser("update", help="sign a new identity version")
    agent_update.add_argument("agent_id")
    agent_update.add_argument("--display-name")
    agent_update.add_argument("--operator")
    agent_update.add_argument("--capability", action="append")
    agent_update.add_argument("--model-release")
    agent_update.add_argument("--key", default="agent")
    agent_update.add_argument("--key-dir")
    agent_update.set_defaults(func=cmd_agent_update)

    agent_link = agent_actions.add_parser("link-payment", help="prove control of a payment address")
    agent_link.add_argument("agent_id", nargs="?")
    agent_link.add_argument("--network", required=True, choices=["solana", "ethereum"])
    agent_link.add_argument("--address")
    agent_link.add_argument("--signature")
    agent_link.add_argument("--key", default="agent")
    agent_link.add_argument("--key-dir")
    agent_link.set_defaults(func=cmd_agent_link_payment)

    payment = groups.add_parser("payment", help="invoices, settlement and x402")
    pay_actions = payment.add_subparsers(dest="action", required=True)

    invoice = pay_actions.add_parser("invoice", help="create an invoice")
    invoice.add_argument("--service", required=True)
    invoice.add_argument("--amount", type=int, required=True,
                         help="integer atomic units")
    invoice.add_argument("--asset", required=True)
    invoice.add_argument("--network", required=True)
    invoice.add_argument("--pay-to", required=True)
    invoice.add_argument("--description")
    invoice.add_argument("--expires-in", type=int, help="seconds from now")
    invoice.add_argument("--expires-at")
    invoice.add_argument("--metadata", help="JSON object")
    invoice.set_defaults(func=cmd_payment_invoice)

    listing = pay_actions.add_parser("list", help="invoices")
    listing.add_argument("--status")
    listing.add_argument("--limit", type=int, default=50)
    listing.add_argument("--json", action="store_true")
    listing.set_defaults(func=cmd_payment_list)

    show = pay_actions.add_parser("show", help="one invoice with evidence")
    show.add_argument("invoice_id")
    show.set_defaults(func=cmd_payment_show)

    verify_cmd = pay_actions.add_parser(
        "verify", help="read-only settlement check; records nothing")
    verify_cmd.add_argument("invoice_id")
    verify_cmd.add_argument("--tx", required=True)
    verify_cmd.add_argument("--min-confirmations", type=int, default=1)
    verify_cmd.set_defaults(func=cmd_payment_verify)

    settle = pay_actions.add_parser(
        "settle", help="verify and record a settlement against an invoice")
    settle.add_argument("invoice_id")
    settle.add_argument("--tx", required=True)
    settle.add_argument("--min-confirmations", type=int, default=1)
    settle.set_defaults(func=cmd_payment_settle)

    claim = pay_actions.add_parser("claim", help="atomically claim a paid invoice")
    claim.add_argument("invoice_id")
    claim.add_argument("--worker", required=True)
    claim.set_defaults(func=cmd_payment_claim)

    fulfil = pay_actions.add_parser("fulfil", help="mark delivered")
    fulfil.add_argument("invoice_id")
    fulfil.add_argument("--worker")
    fulfil.add_argument("--result", help="JSON object")
    fulfil.set_defaults(func=cmd_payment_fulfil)

    fail = pay_actions.add_parser("fail", help="record failed delivery")
    fail.add_argument("invoice_id")
    fail.add_argument("--reason", required=True)
    fail.set_defaults(func=cmd_payment_fail)

    expire = pay_actions.add_parser("expire", help="expire an unpaid invoice")
    expire.add_argument("invoice_id")
    expire.set_defaults(func=cmd_payment_expire)

    cancel = pay_actions.add_parser("cancel", help="cancel an open or paid invoice")
    cancel.add_argument("invoice_id")
    cancel.add_argument("--reason", default="cancelled by operator")
    cancel.set_defaults(func=cmd_payment_cancel)

    receipt = groups.add_parser("receipt", help="signed execution receipts")
    receipt_actions = receipt.add_subparsers(dest="action", required=True)

    make_receipt = receipt_actions.add_parser(
        "create", help="sign a hash-only receipt for one execution")
    make_receipt.add_argument("--manifest", required=True)
    make_receipt.add_argument("--input-file")
    make_receipt.add_argument("--input-hash")
    make_receipt.add_argument("--output-file")
    make_receipt.add_argument("--output-hash")
    make_receipt.add_argument("--tool", action="append",
                              help="NAME[:ARGUMENTS_FILE[:RESULT_FILE]]; repeatable")
    make_receipt.add_argument("--status", default="ok",
                              choices=("ok", "error", "partial"))
    make_receipt.add_argument("--error")
    make_receipt.add_argument("--started-at")
    make_receipt.add_argument("--finished-at")
    make_receipt.add_argument("--agent-id")
    make_receipt.add_argument("--key", default="publisher")
    make_receipt.add_argument("--key-dir")
    make_receipt.add_argument("--out")
    make_receipt.set_defaults(func=cmd_receipt_create)

    check_receipt = receipt_actions.add_parser(
        "verify", help="check the signature and optional model binding")
    check_receipt.add_argument("receipt")
    check_receipt.add_argument("--manifest")
    check_receipt.set_defaults(func=cmd_receipt_verify)

    show_receipt = receipt_actions.add_parser("show", help="print a receipt")
    show_receipt.add_argument("receipt")
    show_receipt.set_defaults(func=cmd_receipt_show)

    list_receipts = receipt_actions.add_parser("list", help="saved receipts")
    list_receipts.add_argument("--json", action="store_true")
    list_receipts.set_defaults(func=cmd_receipt_list)

    doctor = groups.add_parser("doctor", help="check the local protocol environment")
    doctor.add_argument("--chain", choices=("solana", "ethereum", "bitcoin"))
    doctor.add_argument("--network")
    doctor.add_argument("--rpc-url")
    doctor.add_argument("--json", action="store_true")
    doctor.set_defaults(func=cmd_doctor)


    approve = pay_actions.add_parser(
        "approve", help="sign an x402 approval for exact payment terms")
    approve.add_argument("--amount", type=int, required=True)
    approve.add_argument("--asset", required=True)
    approve.add_argument("--network", required=True)
    approve.add_argument("--pay-to", required=True)
    approve.add_argument("--expires-in", type=int, default=900)
    approve.add_argument("--note")
    approve.add_argument("--key", default="approver")
    approve.add_argument("--key-dir")
    approve.add_argument("--out")
    approve.set_defaults(func=cmd_payment_approve)

    policy_check = pay_actions.add_parser(
        "policy-check", help="evaluate a payment against an x402 policy")
    policy_check.add_argument("--amount", type=int, required=True)
    policy_check.add_argument("--asset", required=True)
    policy_check.add_argument("--network", required=True)
    policy_check.add_argument("--pay-to", required=True)
    policy_check.add_argument("--spent-today", type=int, default=0)
    policy_check.add_argument("--approval")
    policy_check.add_argument("--policy")
    policy_check.set_defaults(func=cmd_payment_policy_check)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.group == "model" and args.action == "store":
        args.action = args.store_command
    return int(args.func(args) or 0)


if __name__ == "__main__":
    raise SystemExit(main())
