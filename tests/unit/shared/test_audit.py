from decimal import Decimal
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from paylink.accounts.models import LedgerEntry, Wallet
from paylink.shared.audit import SYSTEM, Actor, record_admin, record_money
from paylink.shared.models import AuditLog


def test_record_money_links_the_audit_row_to_its_entry(db: Session) -> None:
    wallet = Wallet(id=uuid4(), wallet_type="FEE_INCOME")

    db.add(wallet)
    db.flush()

    entry = LedgerEntry(
        id=uuid4(),
        wallet_id=wallet.id,
        posting_id=uuid4(),
        entry_type="FEE",
        available_delta=Decimal("2.50"),
        held_delta=Decimal("0.00"),
        reason_code="PAYMENT_COMPLETED",
        correlation_id=uuid4(),
    )

    db.add(entry)
    db.flush()
    record_money(db, entry, SYSTEM)
    db.flush()

    audit = db.scalars(select(AuditLog).where(AuditLog.ledger_entry_id == entry.id)).one()

    assert audit.audit_type == "MONEY"
    assert audit.actor_type == "SYSTEM"
    assert audit.reason_code == "PAYMENT_COMPLETED"
    assert audit.details is not None
    assert audit.details["available_delta"] == "2.50"
    assert audit.created_at is not None


def test_record_admin_keeps_before_and_after(db: Session) -> None:
    admin = Actor(id=uuid4(), type="STAFF")
    biller_id = uuid4()

    record_admin(
        db,
        admin,
        action="DISABLE_BILLER",
        reason_code="MAINTENANCE",
        entity_type="biller",
        entity_id=biller_id,
        before={"status": "ACTIVE"},
        after={"status": "DISABLED"},
    )
    db.flush()

    audit = db.scalars(select(AuditLog).where(AuditLog.entity_id == biller_id)).one()

    assert audit.audit_type == "ADMIN"
    assert audit.ledger_entry_id is None
    assert audit.before_state == {"status": "ACTIVE"}
    assert audit.after_state == {"status": "DISABLED"}
