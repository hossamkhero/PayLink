"""The audit writer (BR-19, FR-25): who did what, when and why.

Audit rows are added to the caller's session, so they commit or roll back together with the change
they describe. Write the audit row before acknowledging the change (US-24).
"""

from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING, Any
from uuid import UUID

from fastapi.encoders import jsonable_encoder
from sqlalchemy.orm import Session

from paylink.shared.models import AuditLog

if TYPE_CHECKING:
    from paylink.accounts.models import LedgerEntry


@dataclass(frozen=True)
class Actor:
    """Who caused a change. type is CUSTOMER, AGENT, STAFF or SYSTEM; SYSTEM has no id."""

    id: UUID | None
    type: str


SYSTEM = Actor(id=None, type="SYSTEM")


def to_json(value: Any) -> Any:
    # Money stays exact in the audit trail: Decimals become strings, not floats.
    return jsonable_encoder(value, custom_encoder={Decimal: str})


def record_money(db: Session, entry: "LedgerEntry", actor: Actor) -> AuditLog:
    """The MONEY audit row for one ledger entry. The entry needs its id already set."""
    if entry.id is None:
        raise ValueError("a ledger entry needs its id before it can be audited")

    audit = AuditLog(
        audit_type="MONEY",
        actor_id=actor.id,
        actor_type=actor.type,
        action=entry.entry_type,
        reason_code=entry.reason_code,
        correlation_id=entry.correlation_id,
        ledger_entry_id=entry.id,
        entity_type="wallet",
        entity_id=entry.wallet_id,
        details=to_json(
            {
                "available_delta": entry.available_delta,
                "held_delta": entry.held_delta,
                "payment_id": entry.payment_id,
                "topup_id": entry.topup_id,
            }
        ),
    )

    db.add(audit)

    return audit


def record_admin(
    db: Session,
    actor: Actor,
    action: str,
    reason_code: str,
    entity_type: str,
    entity_id: UUID | None,
    before: dict[str, Any] | None = None,
    after: dict[str, Any] | None = None,
    details: dict[str, Any] | None = None,
    correlation_id: UUID | None = None,
) -> AuditLog:
    """The ADMIN audit row for a change made by staff or by the system (a velocity block)."""
    audit = AuditLog(
        audit_type="ADMIN",
        actor_id=actor.id,
        actor_type=actor.type,
        action=action,
        reason_code=reason_code,
        correlation_id=correlation_id,
        entity_type=entity_type,
        entity_id=entity_id,
        before_state=to_json(before),
        after_state=to_json(after),
        details=to_json(details),
    )

    db.add(audit)

    return audit
