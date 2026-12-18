"""Operator policy for an x402 facilitator.

A facilitator pays transaction fees and co-signs payments it did not author.
Policy is the operator's answer to "which payments am I willing to co-sign?"
It is checked *after* the cryptographic verification and *before* the
fee-payer signature is produced.

Limits are in integer atomic units. An optional approver key enforces
separation of duties: the facilitator key cannot approve its own exceptions.
An approval is a signed statement about the exact payment terms with an
expiry, so it cannot be reused for a different amount, asset, network or
recipient, or after it has expired.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path

from ..canonical import canonical_bytes, sha256_bytes
from ..keys import Keypair, verify


class PolicyError(ValueError):
    pass


@dataclass(frozen=True)
class SpendingPolicy:
    max_per_transaction: int | None = None
    daily_limit: int | None = None
    allowed_assets: tuple[str, ...] = ()
    allowed_networks: tuple[str, ...] = ()
    allowed_recipients: tuple[str, ...] = ()
    approver_public_key: str | None = None
    require_approval: bool = False

    @classmethod
    def from_dict(cls, data: dict) -> "SpendingPolicy":
        def integer(name):
            value = data.get(name)
            if value is None:
                return None
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise PolicyError(f"{name} must be a non-negative integer")
            return value

        def strings(name):
            value = data.get(name) or []
            if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
                raise PolicyError(f"{name} must be a list of strings")
            return tuple(value)

        return cls(
            max_per_transaction=integer("max_per_transaction"),
            daily_limit=integer("daily_limit"),
            allowed_assets=strings("allowed_assets"),
            allowed_networks=strings("allowed_networks"),
            allowed_recipients=strings("allowed_recipients"),
            approver_public_key=data.get("approver_public_key"),
            require_approval=bool(data.get("require_approval")),
        )

    @classmethod
    def load(cls, path: str | Path) -> "SpendingPolicy":
        return cls.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))

    def to_dict(self) -> dict:
        return {
            "max_per_transaction": self.max_per_transaction,
            "daily_limit": self.daily_limit,
            "allowed_assets": list(self.allowed_assets),
            "allowed_networks": list(self.allowed_networks),
            "allowed_recipients": list(self.allowed_recipients),
            "approver_public_key": self.approver_public_key,
            "require_approval": self.require_approval,
        }

    def check(self, *, amount: int, asset: str, network: str, pay_to: str,
              spent_today: int = 0, approval: dict | None = None,
              now: int | None = None) -> dict:
        if isinstance(amount, bool) or not isinstance(amount, int) or amount < 0:
            raise PolicyError("amount must be a non-negative integer")
        reasons: list[str] = []
        if self.max_per_transaction is not None and amount > self.max_per_transaction:
            reasons.append(
                f"amount {amount} exceeds the per-transaction limit "
                f"{self.max_per_transaction}"
            )
        if self.daily_limit is not None and spent_today + amount > self.daily_limit:
            reasons.append(
                f"amount {amount} plus {spent_today} spent today exceeds the "
                f"daily limit {self.daily_limit}"
            )
        if self.allowed_assets and asset not in self.allowed_assets:
            reasons.append(f"asset {asset} is not allowed")
        if self.allowed_networks and network not in self.allowed_networks:
            reasons.append(f"network {network} is not allowed")
        if self.allowed_recipients and pay_to not in self.allowed_recipients:
            reasons.append(f"recipient {pay_to} is not allowed")

        needs_approval = self.require_approval or bool(self.approver_public_key)
        approval_result = None
        if needs_approval:
            approval_result = self._check_approval(
                approval, amount=amount, asset=asset, network=network,
                pay_to=pay_to, now=now,
            )
            if not approval_result["ok"]:
                reasons.append(approval_result["reason"])
        return {
            "ok": not reasons,
            "reasons": reasons,
            "terms_sha256": terms_hash(amount=amount, asset=asset, network=network,
                                       pay_to=pay_to),
            "approval": approval_result,
        }

    def _check_approval(self, approval: dict | None, *, amount: int, asset: str,
                        network: str, pay_to: str, now: int | None) -> dict:
        if not approval:
            return {"ok": False, "reason": "this payment requires an operator approval"}
        if not self.approver_public_key:
            return {"ok": False,
                    "reason": "approval is required but no approver key is configured"}
        if approval.get("approver") != self.approver_public_key:
            return {"ok": False, "reason": "approval was signed by a different key"}
        body = {key: value for key, value in approval.items() if key != "sig"}
        if not verify(self.approver_public_key, approval.get("sig", ""),
                      canonical_bytes(body)):
            return {"ok": False, "reason": "approval signature is invalid"}
        expires_at = approval.get("expires_at")
        if not isinstance(expires_at, int) or expires_at <= (now if now is not None else int(time.time())):
            return {"ok": False, "reason": "approval has expired"}
        expected = {"amount": amount, "asset": asset, "network": network,
                    "pay_to": pay_to}
        mismatched = [key for key, value in expected.items()
                      if approval.get(key) != value]
        if mismatched:
            return {"ok": False,
                    "reason": "approval is for different terms: " + ", ".join(mismatched)}
        return {"ok": True, "reason": "approved", "expires_at": expires_at}


def terms_hash(*, amount: int, asset: str, network: str, pay_to: str) -> str:
    return sha256_bytes(canonical_bytes({
        "amount": amount, "asset": asset, "network": network, "pay_to": pay_to,
    }))


def make_approval(approver: Keypair, *, amount: int, asset: str, network: str,
                  pay_to: str, expires_at: int, note: str | None = None) -> dict:
    """Sign an approval for exactly these terms. The approver key stays here."""
    approval = {
        "schema": "atlas.x402-approval/1",
        "amount": amount, "asset": asset, "network": network, "pay_to": pay_to,
        "expires_at": int(expires_at),
        "terms_sha256": terms_hash(amount=amount, asset=asset, network=network,
                                   pay_to=pay_to),
    }
    if note:
        approval["note"] = note
    approval["approver"] = approver.public_key
    approval["sig"] = approver.signature_b64(canonical_bytes(approval))
    return approval
