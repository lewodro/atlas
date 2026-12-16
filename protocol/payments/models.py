"""Invoice and settlement primitives for Atlas Pay.

Money is always integer atomic units. There is no floating point anywhere in
this package, and ``canonical`` will reject one if it ever appears in signed
data.

The lifecycle is explicit and every edge is a guarded transition:

    open ──payment────▶ paid ──claim──▶ working ──fulfil──▶ fulfilled
      │                   │               │
      │                   │               └──fail──▶ failed
      │                   └──fail─────────────────▶ failed
      └──expire──▶ expired

A payment that arrives after expiry does not silently revive the invoice: it is
recorded against the expired invoice and left for an operator decision.
"""

from __future__ import annotations

import json
import secrets
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

STATES = ("open", "paid", "working", "fulfilled", "failed", "expired", "cancelled")
PAYABLE = {"open", "paid"}
TRANSITIONS = {
    "open": {"paid", "expired", "cancelled"},
    "paid": {"working", "failed", "cancelled"},
    "working": {"fulfilled", "failed"},
    "fulfilled": set(),
    "failed": set(),
    "expired": set(),
    "cancelled": set(),
}


class PaymentError(ValueError):
    """A caller asked for something the invoice state does not allow."""


class DuplicateSettlement(PaymentError):
    """This transaction was already recorded for some invoice."""


class WrongNetwork(PaymentError):
    """Observed chain does not match the invoice network."""


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def parse_time(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def atomic(value, name: str = "amount") -> int:
    """Integer atomic units, rejecting bools and floats."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise PaymentError(f"{name} must be an integer in atomic units")
    if value < 0:
        raise PaymentError(f"{name} must not be negative")
    return value


@dataclass
class Invoice:
    id: str
    service: str
    amount: int
    asset: str
    network: str
    pay_to: str
    status: str = "open"
    description: str | None = None
    created_at: str = field(default_factory=utc_now)
    expires_at: str | None = None
    paid_at: str | None = None
    paid_amount: int = 0
    claimed_by: str | None = None
    claimed_at: str | None = None
    fulfilled_at: str | None = None
    failed_at: str | None = None
    failure_reason: str | None = None
    metadata: dict = field(default_factory=dict)

    @property
    def remaining(self) -> int:
        return max(0, self.amount - self.paid_amount)

    @property
    def is_expired(self) -> bool:
        if not self.expires_at:
            return False
        return parse_time(self.expires_at) <= datetime.now(timezone.utc)

    def checkout(self) -> dict:
        """What a client needs in order to pay. Contains no secrets."""
        return {
            "invoice_id": self.id,
            "service": self.service,
            "amount": self.amount,
            "remaining": self.remaining,
            "asset": self.asset,
            "network": self.network,
            "pay_to": self.pay_to,
            "status": self.status,
            "expires_at": self.expires_at,
            "description": self.description,
        }

    def record(self) -> dict:
        return {
            **self.checkout(),
            "paid_amount": self.paid_amount,
            "paid_at": self.paid_at,
            "created_at": self.created_at,
            "claimed_by": self.claimed_by,
            "claimed_at": self.claimed_at,
            "fulfilled_at": self.fulfilled_at,
            "failed_at": self.failed_at,
            "failure_reason": self.failure_reason,
            "metadata": self.metadata,
        }


@dataclass
class Verification:
    """Raw evidence from a chain read. Not yet trusted, not yet persisted."""

    amount: int
    asset: str
    pay_to: str
    payer: str | None = None
    confirmations: int = 0
    block: str | None = None
    evidence: dict = field(default_factory=dict)


def new_id(prefix: str = "inv_") -> str:
    return prefix + secrets.token_hex(12)


def default_expiry(seconds: int = 900) -> str:
    return (datetime.now(timezone.utc) + timedelta(seconds=seconds)).replace(
        microsecond=0
    ).isoformat().replace("+00:00", "Z")


def dumps(value: dict) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def loads(text: str) -> dict:
    try:
        return json.loads(text)
    except (TypeError, json.JSONDecodeError):
        return {}
