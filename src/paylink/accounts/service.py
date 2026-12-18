"""Use cases. This is the module's public interface: other modules call only this file."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID, uuid4

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from paylink.accounts.models import (
    AccountBlock,
    AccountHolder,
    LedgerEntry,
    LimitPolicy,
    StaffUser,
    TopUp,
    VerificationRequest,
    Wallet,
)
from paylink.shared.audit import SYSTEM, Actor, record_admin, record_money
from paylink.shared.auth import CurrentUser, as_current_user, hash_password, verify_password
from paylink.shared.errors import Conflict, NotFound, Unauthenticated, Unprocessable
from paylink.shared.models import AuditLog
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


class InsufficientFunds(Unprocessable):
    code = "INSUFFICIENT_FUNDS"


# Wallets that belong to people. Their balances never go below zero (BR-15); PayLink's own system
# wallets (TOPUP_CLEARING) may.
PEOPLE_WALLETS = ("CUSTOMER", "AGENT")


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


def biller_wallet(db: Session, biller_id: UUID) -> Wallet:
    """The biller's payable wallet, opened the first time money is owed to it.

    Billers are added through the catalog, which does not create wallets, so the first completed
    payment opens it. Two completions racing for the same biller lose the unique key, and the loser
    reads the winner's wallet.
    """
    wallet = db.scalars(select(Wallet).where(Wallet.biller_id == biller_id)).one_or_none()

    if wallet is not None:
        return wallet

    try:
        with db.begin_nested():
            return open_wallet(db, "BILLER_PAYABLE", biller_id=biller_id)
    except IntegrityError:
        return db.scalars(select(Wallet).where(Wallet.biller_id == biller_id)).one()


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

    check_people_wallets(db, movements)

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


def check_people_wallets(db: Session, movements: Sequence[Movement]) -> None:
    """Locks the people wallets a posting touches, then refuses it if any would go negative.

    The lock (SELECT ... FOR UPDATE, in id order so two postings can't deadlock) makes a second
    posting on the same wallet wait until the first commits, then read the balance it left.
    """
    wallet_ids = sorted({m.wallet_id for m in movements})
    locked = db.scalars(
        select(Wallet.id)
        .where(Wallet.id.in_(wallet_ids), Wallet.wallet_type.in_(PEOPLE_WALLETS))
        .order_by(Wallet.id)
        .with_for_update()
    ).all()

    for wallet_id in locked:
        after = balance_after(balance(db, wallet_id), wallet_id, movements)

        if after.available < ZERO:
            raise InsufficientFunds(
                "Not enough available balance.", details={"short": str(-after.available)}
            )

        if after.held < ZERO:
            raise InsufficientFunds("Not that much is held.", details={"short": str(-after.held)})


def balance_after(current: Balance, wallet_id: UUID, movements: Sequence[Movement]) -> Balance:
    mine = [m for m in movements if m.wallet_id == wallet_id]

    return Balance(
        current.available + sum((m.available_delta for m in mine), ZERO),
        current.held + sum((m.held_delta for m in mine), ZERO),
    )


# Holds (FR-12, US-13)


def hold(
    db: Session,
    wallet_id: UUID,
    amount: Money,
    *,
    actor: Actor,
    payment_id: UUID | None = None,
    correlation_id: UUID | None = None,
) -> LedgerEntry:
    """Moves amount from available to held. Raises InsufficientFunds if available is short."""
    [entry] = post(
        db,
        [Movement(wallet_id, "HOLD", available_delta=-amount, held_delta=amount)],
        reason_code="PAYMENT_HOLD",
        actor=actor,
        correlation_id=correlation_id,
        payment_id=payment_id,
    )

    return entry


def release(
    db: Session,
    wallet_id: UUID,
    amount: Money,
    *,
    actor: Actor,
    payment_id: UUID | None = None,
    correlation_id: UUID | None = None,
) -> LedgerEntry:
    """Moves a held amount back to available, for a payment that failed."""
    [entry] = post(
        db,
        [Movement(wallet_id, "HOLD_RELEASE", available_delta=amount, held_delta=-amount)],
        reason_code="PAYMENT_HOLD_RELEASED",
        actor=actor,
        correlation_id=correlation_id,
        payment_id=payment_id,
    )

    return entry


def capture(
    db: Session,
    wallet_id: UUID,
    amount: Money,
    credits: Sequence[Movement],
    *,
    actor: Actor,
    payment_id: UUID | None = None,
    correlation_id: UUID | None = None,
) -> list[LedgerEntry]:
    """Turns a hold into a final charge and pays it out to credits (biller, fee income).

    The credits must add up to amount, or the posting raises UnbalancedPosting.
    """
    return post(
        db,
        [Movement(wallet_id, "CHARGE", held_delta=-amount), *credits],
        reason_code="PAYMENT_CAPTURED",
        actor=actor,
        correlation_id=correlation_id,
        payment_id=payment_id,
    )


# Registration, verification, history, top-ups and audit view (FR-1..FR-4, FR-25)


def register_customer(
    db: Session,
    *,
    name: str,
    phone: str,
    email: str | None,
    password: str,
) -> tuple[AccountHolder, Wallet]:
    """Create a BASIC customer and an empty wallet with its LEDGER_OPEN entry (US-01)."""
    existing = db.scalar(select(AccountHolder.id).where(AccountHolder.phone == phone))

    if existing is not None:
        raise Conflict("That phone number is already registered.", code="PHONE_ALREADY_REGISTERED")

    customer = AccountHolder(
        type="CUSTOMER",
        name=name,
        phone=phone,
        email=email,
        password_hash=hash_password(password),
        verification_level="BASIC",
    )

    try:
        with db.begin_nested():
            db.add(customer)
            db.flush()
    except IntegrityError as error:
        raise Conflict(
            "That phone number is already registered.", code="PHONE_ALREADY_REGISTERED"
        ) from error

    wallet = open_wallet(db, "CUSTOMER", holder=customer)

    return customer, wallet


def ledger_history(
    db: Session, wallet_id: UUID, *, limit: int = 20, offset: int = 0
) -> Sequence[LedgerEntry]:
    """Paginated ledger entries for one wallet, newest first (US-03)."""
    return db.scalars(
        select(LedgerEntry)
        .where(LedgerEntry.wallet_id == wallet_id)
        .order_by(LedgerEntry.created_at.desc(), LedgerEntry.id.desc())
        .limit(limit)
        .offset(offset)
    ).all()


def submit_verification(
    db: Session, account_holder_id: UUID, document_ref: str
) -> VerificationRequest:
    """Record a customer's request to upgrade to VERIFIED (US-02)."""
    req = VerificationRequest(
        account_holder_id=account_holder_id,
        document_ref=document_ref,
        status="PENDING",
    )

    db.add(req)
    db.flush()

    return req


def approve_verification(
    db: Session, request_id: UUID, actor: Actor
) -> tuple[VerificationRequest, AccountHolder]:
    """Approve a verification request and upgrade the customer to VERIFIED (US-02, US-24)."""
    req = db.get(VerificationRequest, request_id)

    if req is None:
        raise NotFound("No verification request has that id.", code="VERIFICATION_NOT_FOUND")

    customer = db.get(AccountHolder, req.account_holder_id)

    if customer is None:
        raise NotFound("No account holder has that id.", code="ACCOUNT_NOT_FOUND")

    before = {"verification_level": customer.verification_level}
    req.status = "APPROVED"
    req.reviewed_by = actor.id
    req.reviewed_at = datetime.now(UTC)
    customer.verification_level = "VERIFIED"

    record_admin(
        db,
        actor,
        action="VERIFICATION_APPROVED",
        reason_code="KYC_APPROVED",
        entity_type="account_holder",
        entity_id=customer.id,
        before=before,
        after={"verification_level": "VERIFIED"},
        details={"verification_request_id": str(req.id)},
    )
    db.flush()

    return req, customer


def _positive_amount(amount: Money) -> Money:
    value = money(amount)

    if value <= ZERO:
        raise Unprocessable("Amount must be greater than zero.", code="INVALID_AMOUNT")

    return value


def topup_card(db: Session, customer_id: UUID, amount: Money, actor: Actor) -> TopUp:
    """Simulated card top-up into a customer's wallet (US-04 AC1)."""
    value = _positive_amount(amount)
    wallet = wallet_of(db, customer_id)
    clearing = system_wallet(db, "TOPUP_CLEARING")
    topup = TopUp(
        reference=f"TU-{uuid4().hex[:10].upper()}",
        account_holder_id=customer_id,
        customer_type="CUSTOMER",
        channel="CARD",
        amount=value,
        status="COMPLETED",
    )

    db.add(topup)
    db.flush()
    post(
        db,
        [
            Movement(clearing.id, "TOPUP", available_delta=-value),
            Movement(wallet.id, "TOPUP", available_delta=value),
        ],
        reason_code="TOPUP_CARD",
        actor=actor,
        topup_id=topup.id,
    )

    return topup


def customer_by_phone(db: Session, phone: str) -> AccountHolder:
    """Look up a customer by phone number, or raise NotFound."""
    customer = db.scalar(
        select(AccountHolder).where(AccountHolder.phone == phone, AccountHolder.type == "CUSTOMER")
    )

    if customer is None:
        raise NotFound("No customer has that phone number.", code="CUSTOMER_NOT_FOUND")

    return customer


def topup_agent_cash(
    db: Session, agent_id: UUID, customer_phone: str, amount: Money, actor: Actor
) -> TopUp:
    """Agent cash-in top-up: debits agent wallet and credits customer wallet (US-04 AC2)."""
    value = _positive_amount(amount)
    customer = customer_by_phone(db, customer_phone)

    agent_wallet = wallet_of(db, agent_id)
    customer_wallet = wallet_of(db, customer.id)
    topup = TopUp(
        reference=f"TU-{uuid4().hex[:10].upper()}",
        account_holder_id=customer.id,
        customer_type="CUSTOMER",
        agent_id=agent_id,
        agent_type="AGENT",
        channel="AGENT_CASH",
        amount=value,
        status="COMPLETED",
    )

    db.add(topup)
    db.flush()
    post(
        db,
        [
            Movement(agent_wallet.id, "TOPUP_CASH_IN", available_delta=-value),
            Movement(customer_wallet.id, "TOPUP", available_delta=value),
        ],
        reason_code="TOPUP_AGENT_CASH",
        actor=actor,
        topup_id=topup.id,
    )

    return topup


def list_audit_logs(
    db: Session, *, audit_type: str | None = None, limit: int = 50, offset: int = 0
) -> Sequence[AuditLog]:
    """Read audit log rows newest first for staff/auditors (US-24)."""
    stmt = select(AuditLog)

    if audit_type is not None:
        stmt = stmt.where(AuditLog.audit_type == audit_type.upper())

    return db.scalars(
        stmt.order_by(AuditLog.created_at.desc(), AuditLog.id.desc()).limit(limit).offset(offset)
    ).all()


def block_account(
    db: Session,
    account_holder_id: UUID,
    reason_code: str,
    actor: Actor,
    *,
    blocked_until: datetime | None = None,
) -> AccountBlock:
    """Block an account until unblocked or until `blocked_until` (FR-21)."""
    holder = db.get(AccountHolder, account_holder_id)

    if holder is None:
        raise NotFound("No account holder has that id.", code="ACCOUNT_NOT_FOUND")

    now = datetime.now(UTC)
    block = AccountBlock(
        account_holder_id=holder.id,
        reason_code=reason_code,
        blocked_from=now,
        blocked_until=blocked_until,
        created_by=actor.id,
    )

    db.add(block)
    db.flush()
    record_admin(
        db,
        actor,
        action="BLOCK_ACCOUNT",
        reason_code=reason_code,
        entity_type="account_holder",
        entity_id=holder.id,
        after={
            "block_id": str(block.id),
            "blocked_from": block.blocked_from,
            "blocked_until": block.blocked_until,
            "reason_code": reason_code,
        },
    )

    return block


def unblock_account(db: Session, account_holder_id: UUID, reason_code: str, actor: Actor) -> int:
    """Expire all currently active blocks for an account (FR-21)."""
    holder = db.get(AccountHolder, account_holder_id)

    if holder is None:
        raise NotFound("No account holder has that id.", code="ACCOUNT_NOT_FOUND")

    now = datetime.now(UTC)
    active = db.scalars(
        select(AccountBlock).where(
            AccountBlock.account_holder_id == holder.id,
            or_(AccountBlock.blocked_until.is_(None), AccountBlock.blocked_until > now),
        )
    ).all()

    for block in active:
        block.blocked_until = now

    record_admin(
        db,
        actor,
        action="UNBLOCK_ACCOUNT",
        reason_code=reason_code,
        entity_type="account_holder",
        entity_id=holder.id,
        after={"unblocked_count": len(active)},
    )
    db.flush()

    return len(active)


def list_limit_policies(db: Session) -> Sequence[LimitPolicy]:
    """All configured verification-level payment limits (FR-24)."""
    return db.scalars(select(LimitPolicy).order_by(LimitPolicy.verification_level)).all()


def update_limit_policy(
    db: Session,
    verification_level: str,
    single_limit: Money,
    daily_limit: Money,
    actor: Actor,
) -> LimitPolicy:
    """Update single and daily payment limits without redeploying (FR-24)."""
    single = _positive_amount(single_limit)
    daily = _positive_amount(daily_limit)

    if single > daily:
        raise Unprocessable(
            "Single payment limit cannot exceed the daily limit.", code="INVALID_LIMIT_POLICY"
        )

    level = verification_level.upper()
    policy = db.get(LimitPolicy, level)

    if policy is None:
        raise NotFound(f"No limit policy for {level!r}.", code="LIMIT_POLICY_NOT_FOUND")

    before = {"single_limit": policy.single_limit, "daily_limit": policy.daily_limit}
    policy.single_limit = single
    policy.daily_limit = daily

    record_admin(
        db,
        actor,
        action="UPDATE_LIMIT_POLICY",
        reason_code="CONFIG_CHANGE",
        entity_type="limit_policy",
        entity_id=None,
        before=before,
        after={"verification_level": level, "single_limit": single, "daily_limit": daily},
    )
    db.flush()

    return policy
