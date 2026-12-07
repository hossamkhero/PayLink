"""FR-5 / US-05: every balance change is a ledger entry; balances come from the ledger."""

from decimal import Decimal

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from paylink.accounts import service
from paylink.accounts.models import AccountHolder, LedgerEntry
from paylink.accounts.service import Movement
from paylink.shared.audit import SYSTEM
from paylink.shared.models import AuditLog


def test_a_new_wallet_starts_empty_with_a_ledger_open_entry(
    db: Session, sara: AccountHolder
) -> None:
    wallet = service.wallet_of(db, sara.id)
    entries = db.scalars(select(LedgerEntry).where(LedgerEntry.wallet_id == wallet.id)).all()

    assert [entry.entry_type for entry in entries] == ["LEDGER_OPEN"]
    assert service.balance(db, wallet.id) == service.Balance(Decimal("0.00"), Decimal("0.00"))


def test_balance_is_the_sum_of_the_ledger(db: Session, sara: AccountHolder) -> None:
    wallet = service.wallet_of(db, sara.id)
    clearing = service.system_wallet(db, "TOPUP_CLEARING")

    for amount in ["500.00", "120.25"]:
        service.post(
            db,
            [
                Movement(clearing.id, "TOPUP", available_delta=-Decimal(amount)),
                Movement(wallet.id, "TOPUP", available_delta=Decimal(amount)),
            ],
            reason_code="TOPUP_CARD",
            actor=SYSTEM,
        )

    assert service.balance(db, wallet.id).available == Decimal("620.25")
    assert service.balance(db, wallet.id).held == Decimal("0.00")


def test_a_posting_must_balance(db: Session, sara: AccountHolder) -> None:
    wallet = service.wallet_of(db, sara.id)

    # Money can't appear from nowhere: every posting's deltas sum to zero.
    with pytest.raises(service.UnbalancedPosting):
        service.post(
            db,
            [Movement(wallet.id, "TOPUP", available_delta=Decimal("100.00"))],
            reason_code="TOPUP_CARD",
            actor=SYSTEM,
        )


def test_every_ledger_entry_has_one_money_audit_row(db: Session, sara: AccountHolder) -> None:
    entries = db.scalar(select(func.count()).select_from(LedgerEntry))
    audits = db.scalar(
        select(func.count()).select_from(AuditLog).where(AuditLog.audit_type == "MONEY")
    )

    assert entries
    assert entries == audits
