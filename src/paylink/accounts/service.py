"""Use cases. This is the module's public interface: other modules call only this file."""

from collections.abc import Sequence
from dataclasses import dataclass
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from paylink.accounts.models import AccountHolder, LedgerEntry, StaffUser, Wallet
from paylink.shared.audit import SYSTEM, Actor, record_money
from paylink.shared.auth import CurrentUser, as_current_user, verify_password
from paylink.shared.errors import NotFound, Unauthenticated
from paylink.shared.money import ZERO, Money, money

# Login


def authenticate(db: Session, login: str, password: str) -> CurrentUser:
    """Customers and agents log in by phone, staff by email (requirements §5 A-8)."""
    user: AccountHolder | StaffUser | None = db.scalars(
        select(AccountHolder).where(AccountHolder.phone == login)
    ).one_or_none()

    if user is None:
        user = db.scalars(select(StaffUser).where(StaffUser.email == login)).one_or_none()

    if user is None or not verify_password(password, user.password_hash):
        raise Unauthenticated("Wrong login or password.", code="INVALID_CREDENTIALS")

    return as_current_user(user)


# Wallets and the ledger (FR-5, BR-14)


@dataclass(frozen=True)
class Balance:
    available: Money
    held: Money


@dataclass(frozen=True)
class Movement:
    """One wallet's side of a posting."""

    wallet_id: UUID
    entry_type: str
    available_delta: Money = ZERO
    held_delta: Money = ZERO


class UnbalancedPosting(ValueError):
    """A posting's deltas don't sum to zero: it would create or destroy money."""


def open_wallet(
    db: Session,
    wallet_type: str,
    *,
    holder: AccountHolder | None = None,
    biller_id: UUID | None = None,
    actor: Actor = SYSTEM,
) -> Wallet:
    """A new, empty wallet with its LEDGER_OPEN entry (US-01)."""
    wallet = Wallet(
        wallet_type=wallet_type,
        account_holder_id=holder.id if holder else None,
        holder_type=holder.type if holder else None,
        biller_id=biller_id,
    )

    db.add(wallet)
    db.flush()
    post(db, [Movement(wallet.id, "LEDGER_OPEN")], reason_code="WALLET_OPENED", actor=actor)

    return wallet


def wallet_of(db: Session, account_holder_id: UUID) -> Wallet:
    wallet = db.scalars(
        select(Wallet).where(Wallet.account_holder_id == account_holder_id)
    ).one_or_none()

    if wallet is None:
        raise NotFound("This account has no wallet.", code="WALLET_NOT_FOUND")

    return wallet


def system_wallet(db: Session, wallet_type: str) -> Wallet:
    """PayLink's own FEE_INCOME or TOPUP_CLEARING wallet, seeded by migration 0002."""
    return db.scalars(
        select(Wallet).where(
            Wallet.wallet_type == wallet_type,
            Wallet.account_holder_id.is_(None),
            Wallet.biller_id.is_(None),
        )
    ).one()


def balance(db: Session, wallet_id: UUID) -> Balance:
    """Computed from the ledger every time; no balance is ever stored (BR-14)."""
    available, held = db.execute(
        select(
            func.coalesce(func.sum(LedgerEntry.available_delta), ZERO),
            func.coalesce(func.sum(LedgerEntry.held_delta), ZERO),
        ).where(LedgerEntry.wallet_id == wallet_id)
    ).one()

    return Balance(money(available), money(held))


def post(
    db: Session,
    movements: Sequence[Movement],
    *,
    reason_code: str,
    actor: Actor,
    correlation_id: UUID | None = None,
    payment_id: UUID | None = None,
    topup_id: UUID | None = None,
) -> list[LedgerEntry]:
    """Append one balanced posting: one entry per movement, each with its MONEY audit row."""
    total = sum((m.available_delta + m.held_delta for m in movements), ZERO)

    if total != ZERO:
        raise UnbalancedPosting(f"posting is off by {total}")

    posting_id = uuid4()
    correlation_id = correlation_id or uuid4()
    entries = [
        LedgerEntry(
            id=uuid4(),
            wallet_id=movement.wallet_id,
            payment_id=payment_id,
            topup_id=topup_id,
            posting_id=posting_id,
            entry_type=movement.entry_type,
            available_delta=money(movement.available_delta),
            held_delta=money(movement.held_delta),
            reason_code=reason_code,
            correlation_id=correlation_id,
            actor_id=actor.id,
        )
        for movement in movements
    ]

    db.add_all(entries)
    db.flush()

    for entry in entries:
        record_money(db, entry, actor)

    db.flush()

    return entries
