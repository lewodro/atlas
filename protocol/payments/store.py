"""SQLite invoice store with atomic, replay-safe settlement.

Why SQLite: the state machine must survive a crash and must be safe when two
workers race for the same paid invoice. Every transition is a single
``BEGIN IMMEDIATE`` transaction with a conditional ``UPDATE``; the winner is
decided by the database, not by the process's optimism.

``settlements`` has a global ``UNIQUE(network, tx)``. A transaction can settle
at most one invoice, ever, and re-submitting it is reported as a duplicate
rather than counted twice.
"""

from __future__ import annotations

import sqlite3
import threading
from contextlib import closing
from pathlib import Path

from .models import (
    DuplicateSettlement,
    Invoice,
    PaymentError,
    STATES,
    TRANSITIONS,
    Verification,
    atomic,
    dumps,
    loads,
    new_id,
    utc_now,
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS invoices (
    id             TEXT PRIMARY KEY,
    service        TEXT NOT NULL,
    description    TEXT,
    amount         INTEGER NOT NULL CHECK (amount > 0),
    asset          TEXT NOT NULL,
    network        TEXT NOT NULL,
    pay_to         TEXT NOT NULL,
    status         TEXT NOT NULL,
    created_at     TEXT NOT NULL,
    expires_at     TEXT,
    paid_at        TEXT,
    paid_amount    INTEGER NOT NULL DEFAULT 0,
    claimed_by     TEXT,
    claimed_at     TEXT,
    fulfilled_at   TEXT,
    failed_at      TEXT,
    failure_reason TEXT,
    metadata       TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS settlements (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    invoice_id    TEXT NOT NULL REFERENCES invoices(id),
    network       TEXT NOT NULL,
    tx            TEXT NOT NULL,
    payer         TEXT,
    amount        INTEGER NOT NULL,
    asset         TEXT NOT NULL,
    pay_to        TEXT NOT NULL,
    confirmations INTEGER NOT NULL DEFAULT 0,
    block_ref     TEXT,
    observed_at   TEXT NOT NULL,
    evidence      TEXT NOT NULL DEFAULT '{}',
    UNIQUE(network, tx)
);
CREATE TABLE IF NOT EXISTS events (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    invoice_id TEXT NOT NULL,
    at         TEXT NOT NULL,
    kind       TEXT NOT NULL,
    actor      TEXT,
    detail     TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS invoices_status ON invoices(status);
CREATE INDEX IF NOT EXISTS settlements_invoice ON settlements(invoice_id);
"""

_COLUMNS = (
    "id, service, description, amount, asset, network, pay_to, status, created_at, "
    "expires_at, paid_at, paid_amount, claimed_by, claimed_at, fulfilled_at, "
    "failed_at, failure_reason, metadata"
)


class InvoiceStore:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        with closing(self.connect()) as connection:
            connection.executescript(SCHEMA)

    def connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=30.0, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA busy_timeout=30000")
        return connection

    # -- helpers -----------------------------------------------------------

    @staticmethod
    def _row(row: sqlite3.Row) -> Invoice:
        data = dict(row)
        data["metadata"] = loads(data.get("metadata") or "{}")
        return Invoice(**data)

    def _event(self, connection, invoice_id: str, kind: str, actor: str | None,
               detail: dict | None = None) -> None:
        connection.execute(
            "INSERT INTO events(invoice_id, at, kind, actor, detail) VALUES (?,?,?,?,?)",
            (invoice_id, utc_now(), kind, actor, dumps(detail or {})),
        )

    # -- lifecycle ---------------------------------------------------------

    def create(self, *, service: str, amount: int, asset: str, network: str,
               pay_to: str, description: str | None = None,
               expires_at: str | None = None, metadata: dict | None = None,
               invoice_id: str | None = None, actor: str | None = None) -> Invoice:
        from .verify import canonical_network

        amount = atomic(amount)
        if amount <= 0:
            raise PaymentError("an invoice amount must be greater than zero")
        network = canonical_network(network)
        for name, value in (("service", service), ("asset", asset),
                            ("network", network), ("pay_to", pay_to)):
            if not isinstance(value, str) or not value.strip():
                raise PaymentError(f"{name} is required")
        invoice = Invoice(
            id=invoice_id or new_id(), service=service.strip(),
            description=description, amount=amount, asset=asset.strip(),
            network=network.strip(), pay_to=pay_to.strip(),
            created_at=utc_now(), expires_at=expires_at,
            metadata=dict(metadata or {}),
        )
        with self._lock, closing(self.connect()) as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                connection.execute(
                    "INSERT INTO invoices(id, service, description, amount, asset, "
                    "network, pay_to, status, created_at, expires_at, paid_amount, "
                    "metadata) VALUES (?,?,?,?,?,?,?,?,?,?,0,?)",
                    (invoice.id, invoice.service, invoice.description, invoice.amount,
                     invoice.asset, invoice.network, invoice.pay_to, invoice.status,
                     invoice.created_at, invoice.expires_at, dumps(invoice.metadata)),
                )
                self._event(connection, invoice.id, "created", actor,
                            {"amount": amount, "asset": asset, "network": network})
                connection.execute("COMMIT")
            except Exception:
                connection.execute("ROLLBACK")
                raise
        return invoice

    def get(self, invoice_id: str) -> Invoice | None:
        with closing(self.connect()) as connection:
            row = connection.execute(
                f"SELECT {_COLUMNS} FROM invoices WHERE id = ?", (invoice_id,)
            ).fetchone()
        return self._row(row) if row else None

    def list(self, status: str | None = None, limit: int = 100) -> list[Invoice]:
        if status and status not in STATES:
            raise PaymentError(f"unknown status: {status}")
        query = f"SELECT {_COLUMNS} FROM invoices"
        params: list = []
        if status:
            query += " WHERE status = ?"
            params.append(status)
        query += " ORDER BY created_at DESC LIMIT ?"
        params.append(int(limit))
        with closing(self.connect()) as connection:
            rows = connection.execute(query, params).fetchall()
        return [self._row(row) for row in rows]

    def settlements(self, invoice_id: str) -> list[dict]:
        with closing(self.connect()) as connection:
            rows = connection.execute(
                "SELECT * FROM settlements WHERE invoice_id = ? ORDER BY id",
                (invoice_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def events(self, invoice_id: str) -> list[dict]:
        with closing(self.connect()) as connection:
            rows = connection.execute(
                "SELECT * FROM events WHERE invoice_id = ? ORDER BY id",
                (invoice_id,),
            ).fetchall()
        return [{**dict(row), "detail": loads(row["detail"])} for row in rows]

    # -- money -------------------------------------------------------------

    def record_settlement(self, invoice_id: str, verification: Verification,
                          network: str, tx: str, *, actor: str | None = None) -> dict:
        """Persist a verified transfer and advance the invoice if fully paid.

        Idempotent per ``(network, tx)``: a replay raises
        :class:`DuplicateSettlement` and changes nothing.
        """
        from .verify import canonical_network

        amount = atomic(verification.amount)
        if amount <= 0:
            raise PaymentError("a settlement must move a positive amount")
        network = canonical_network(network)
        with self._lock, closing(self.connect()) as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                row = connection.execute(
                    f"SELECT {_COLUMNS} FROM invoices WHERE id = ?", (invoice_id,)
                ).fetchone()
                if row is None:
                    raise PaymentError(f"unknown invoice: {invoice_id}")
                invoice = self._row(row)
                if invoice.status not in ("open", "paid"):
                    raise PaymentError(
                        f"invoice {invoice.id} is {invoice.status}; payments are not accepted"
                    )
                if network != canonical_network(invoice.network):
                    raise PaymentError(
                        f"wrong network: invoice is {invoice.network}, payment is {network}"
                    )
                if verification.asset != invoice.asset:
                    raise PaymentError(
                        f"wrong asset: invoice is {invoice.asset}, payment is {verification.asset}"
                    )
                if verification.pay_to != invoice.pay_to:
                    raise PaymentError("payment was sent to a different address")
                existing = connection.execute(
                    "SELECT invoice_id FROM settlements WHERE network = ? AND tx = ?",
                    (network, tx),
                ).fetchone()
                if existing is not None:
                    raise DuplicateSettlement(
                        f"transaction {tx} is already recorded (invoice {existing['invoice_id']})"
                    )
                connection.execute(
                    "INSERT INTO settlements(invoice_id, network, tx, payer, amount, asset, "
                    "pay_to, confirmations, block_ref, observed_at, evidence) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (invoice.id, network, tx, verification.payer, amount,
                     verification.asset, verification.pay_to,
                     int(verification.confirmations or 0), verification.block,
                     utc_now(), dumps(verification.evidence)),
                )
                paid = invoice.paid_amount + amount
                status = invoice.status
                paid_at = invoice.paid_at
                if paid >= invoice.amount and status == "open":
                    status = "paid"
                    paid_at = utc_now()
                connection.execute(
                    "UPDATE invoices SET paid_amount = ?, status = ?, paid_at = ? WHERE id = ?",
                    (paid, status, paid_at, invoice.id),
                )
                self._event(connection, invoice.id, "settlement", actor,
                            {"tx": tx, "amount": amount, "asset": verification.asset,
                             "network": network, "paid_amount": paid})
                connection.execute("COMMIT")
            except Exception:
                connection.execute("ROLLBACK")
                raise
        updated = self.get(invoice_id)
        assert updated is not None
        return {
            "ok": True,
            "invoice": updated.record(),
            "settled": updated.status == "paid",
            "remaining": updated.remaining,
            "duplicate": False,
        }

    # -- transitions -------------------------------------------------------

    def _transition(self, invoice_id: str, target: str, *, allowed_from: set[str],
                    updates: dict, kind: str, actor: str | None,
                    detail: dict | None = None) -> Invoice:
        with self._lock, closing(self.connect()) as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                row = connection.execute(
                    f"SELECT {_COLUMNS} FROM invoices WHERE id = ?", (invoice_id,)
                ).fetchone()
                if row is None:
                    raise PaymentError(f"unknown invoice: {invoice_id}")
                invoice = self._row(row)
                if invoice.status not in allowed_from:
                    raise PaymentError(
                        f"cannot {kind} an invoice in state {invoice.status}"
                    )
                if target not in TRANSITIONS.get(invoice.status, set()):
                    raise PaymentError(f"illegal transition {invoice.status} -> {target}")
                assignments = ", ".join(f"{key} = ?" for key in updates)
                connection.execute(
                    f"UPDATE invoices SET {assignments} WHERE id = ?",
                    (*updates.values(), invoice.id),
                )
                self._event(connection, invoice.id, kind, actor, detail)
                connection.execute("COMMIT")
            except Exception:
                connection.execute("ROLLBACK")
                raise
        updated = self.get(invoice_id)
        assert updated is not None
        return updated

    def claim(self, invoice_id: str, worker: str) -> dict:
        """Atomically take a paid invoice. Exactly one worker can win."""
        if not worker or not worker.strip():
            raise PaymentError("a worker id is required")
        with self._lock, closing(self.connect()) as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                row = connection.execute(
                    f"SELECT {_COLUMNS} FROM invoices WHERE id = ?", (invoice_id,)
                ).fetchone()
                if row is None:
                    raise PaymentError(f"unknown invoice: {invoice_id}")
                invoice = self._row(row)
                if invoice.status == "working":
                    owner = invoice.claimed_by or "another worker"
                    connection.execute("ROLLBACK")
                    return {"ok": False, "claimed": False, "claimed_by": owner,
                            "invoice": invoice.record()}
                if invoice.status != "paid":
                    raise PaymentError(
                        f"cannot claim an invoice in state {invoice.status}"
                    )
                updated = connection.execute(
                    "UPDATE invoices SET status = 'working', claimed_by = ?, claimed_at = ? "
                    "WHERE id = ? AND status = 'paid'",
                    (worker.strip(), utc_now(), invoice.id),
                ).rowcount
                if updated != 1:
                    connection.execute("ROLLBACK")
                    return {"ok": False, "claimed": False, "reason": "lost the race"}
                self._event(connection, invoice.id, "claimed", worker)
                connection.execute("COMMIT")
            except Exception:
                connection.execute("ROLLBACK")
                raise
        fresh = self.get(invoice_id)
        assert fresh is not None
        return {"ok": True, "claimed": True, "invoice": fresh.record()}

    def fulfil(self, invoice_id: str, *, worker: str | None = None,
               result: dict | None = None, actor: str | None = None) -> Invoice:
        current = self.get(invoice_id)
        if current is None:
            raise PaymentError(f"unknown invoice: {invoice_id}")
        if current.status == "working" and worker and current.claimed_by != worker:
            raise PaymentError(f"invoice is claimed by {current.claimed_by}")
        return self._transition(
            invoice_id, "fulfilled", allowed_from={"working"},
            updates={"status": "fulfilled", "fulfilled_at": utc_now()},
            kind="fulfilled", actor=actor or worker, detail=result or {},
        )

    def fail(self, invoice_id: str, reason: str, *, actor: str | None = None) -> Invoice:
        """Mark delivery as failed. This is terminal and never becomes 'paid'."""
        if not reason or not reason.strip():
            raise PaymentError("a failure reason is required")
        return self._transition(
            invoice_id, "failed", allowed_from={"paid", "working"},
            updates={"status": "failed", "failed_at": utc_now(),
                     "failure_reason": reason.strip()},
            kind="failed", actor=actor, detail={"reason": reason.strip()},
        )

    def expire(self, invoice_id: str, *, actor: str | None = None) -> Invoice:
        current = self.get(invoice_id)
        if current is None:
            raise PaymentError(f"unknown invoice: {invoice_id}")
        if not current.is_expired:
            raise PaymentError("invoice has not reached its expiry time")
        if current.paid_amount:
            raise PaymentError("a partially paid invoice is not expired automatically")
        return self._transition(
            invoice_id, "expired", allowed_from={"open"},
            updates={"status": "expired"}, kind="expired", actor=actor,
        )

    def cancel(self, invoice_id: str, reason: str = "cancelled by operator",
               *, actor: str | None = None) -> Invoice:
        return self._transition(
            invoice_id, "cancelled", allowed_from={"open", "paid"},
            updates={"status": "cancelled"}, kind="cancelled", actor=actor,
            detail={"reason": reason},
        )
