"""This module's tables: users, sessions, verification, limits, blocks, wallets, ledger, top-ups."""

from datetime import datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import CheckConstraint, ForeignKey, ForeignKeyConstraint, Index, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from paylink.shared.db import RATE, Base, set_on_insert, uuid_pk


class AccountHolder(Base):
    """A customer or an agent. Agents have no verification level."""

    __tablename__ = "account_holder"
    __table_args__ = (
        # Lets wallet, top-up and payment rows point at (id, type) and so pin the holder's type.
        UniqueConstraint("id", "type"),
        CheckConstraint("type IN ('CUSTOMER', 'AGENT')", name="type"),
    )

    id: Mapped[UUID] = uuid_pk()
    type: Mapped[str]
    name: Mapped[str]
    phone: Mapped[str] = mapped_column(unique=True)
    email: Mapped[str | None]
    password_hash: Mapped[str]
    verification_level: Mapped[str | None] = mapped_column(
        ForeignKey("limit_policy.verification_level")
    )
    status: Mapped[str] = mapped_column(default="ACTIVE")
    shop_name: Mapped[str | None]
    commission_rate: Mapped[Decimal | None] = mapped_column(RATE)
    created_at: Mapped[datetime] = set_on_insert()


class StaffUser(Base):
    """Support, admin, risk and finance employees. They have no wallet."""

    __tablename__ = "staff_user"

    id: Mapped[UUID] = uuid_pk()
    name: Mapped[str]
    email: Mapped[str] = mapped_column(unique=True)
    password_hash: Mapped[str]
    role: Mapped[str]


class Session(Base):
    """A login. Its id is the cookie value; user_kind says which user table user_id points into."""

    __tablename__ = "session"
    __table_args__ = (CheckConstraint("user_kind IN ('HOLDER', 'STAFF')", name="user_kind"),)

    id: Mapped[str] = mapped_column(primary_key=True)
    user_id: Mapped[UUID]
    user_kind: Mapped[str]
    expires_at: Mapped[datetime]
    created_at: Mapped[datetime] = set_on_insert()


class VerificationRequest(Base):
    __tablename__ = "verification_request"

    id: Mapped[UUID] = uuid_pk()
    account_holder_id: Mapped[UUID] = mapped_column(ForeignKey("account_holder.id"))
    document_ref: Mapped[str]
    status: Mapped[str] = mapped_column(default="PENDING")
    reviewed_by: Mapped[UUID | None] = mapped_column(ForeignKey("staff_user.id"))
    reviewed_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = set_on_insert()


class LimitPolicy(Base):
    """Single and daily payment limits per verification level (BR-1, BR-2)."""

    __tablename__ = "limit_policy"

    verification_level: Mapped[str] = mapped_column(primary_key=True)
    single_limit: Mapped[Decimal]
    daily_limit: Mapped[Decimal]


class AccountBlock(Base):
    """An account block. blocked_until is empty for a manual block that lasts until unblocked."""

    __tablename__ = "account_block"

    id: Mapped[UUID] = uuid_pk()
    account_holder_id: Mapped[UUID] = mapped_column(ForeignKey("account_holder.id"))
    reason_code: Mapped[str]
    blocked_from: Mapped[datetime]
    blocked_until: Mapped[datetime | None]
    created_by: Mapped[UUID | None]


class Wallet(Base):
    """A holder's wallet, a biller's payable wallet, or a system wallet (fee income, clearing)."""

    __tablename__ = "wallet"
    __table_args__ = (
        ForeignKeyConstraint(
            ["account_holder_id", "holder_type"], ["account_holder.id", "account_holder.type"]
        ),
        # A wallet belongs to a holder, to a biller, or to neither (system wallets), never both.
        CheckConstraint("account_holder_id IS NULL OR biller_id IS NULL", name="one_owner"),
        # One system wallet per type: a single FEE_INCOME and a single TOPUP_CLEARING.
        Index(
            "uq_wallet_system_type",
            "wallet_type",
            unique=True,
            postgresql_where="account_holder_id IS NULL AND biller_id IS NULL",
        ),
    )

    id: Mapped[UUID] = uuid_pk()
    account_holder_id: Mapped[UUID | None] = mapped_column(unique=True)
    holder_type: Mapped[str | None]
    biller_id: Mapped[UUID | None] = mapped_column(ForeignKey("biller.id"), unique=True)
    wallet_type: Mapped[str]
    currency: Mapped[str] = mapped_column(default="EGP")
    created_at: Mapped[datetime] = set_on_insert()


class LedgerEntry(Base):
    """Append-only. A wallet's balances are the sums of its entries' deltas (BR-14)."""

    __tablename__ = "ledger_entry"

    id: Mapped[UUID] = uuid_pk()
    wallet_id: Mapped[UUID] = mapped_column(ForeignKey("wallet.id"), index=True)
    payment_id: Mapped[UUID | None] = mapped_column(ForeignKey("payment.id"), index=True)
    topup_id: Mapped[UUID | None] = mapped_column(ForeignKey("topup.id"))
    posting_id: Mapped[UUID]
    entry_type: Mapped[str]
    available_delta: Mapped[Decimal] = mapped_column(default=Decimal("0.00"))
    held_delta: Mapped[Decimal] = mapped_column(default=Decimal("0.00"))
    reason_code: Mapped[str]
    correlation_id: Mapped[UUID]
    actor_id: Mapped[UUID | None]
    created_at: Mapped[datetime] = set_on_insert()


class TopUp(Base):
    """Money coming in: a simulated card payment, or cash handed to an agent."""

    __tablename__ = "topup"
    __table_args__ = (
        ForeignKeyConstraint(
            ["account_holder_id", "customer_type"], ["account_holder.id", "account_holder.type"]
        ),
        ForeignKeyConstraint(
            ["agent_id", "agent_type"], ["account_holder.id", "account_holder.type"]
        ),
        CheckConstraint("customer_type = 'CUSTOMER'", name="customer_type"),
        CheckConstraint("agent_type = 'AGENT'", name="agent_type"),
    )

    id: Mapped[UUID] = uuid_pk()
    reference: Mapped[str] = mapped_column(unique=True)
    account_holder_id: Mapped[UUID]
    customer_type: Mapped[str] = mapped_column(default="CUSTOMER")
    agent_id: Mapped[UUID | None]
    agent_type: Mapped[str | None]
    channel: Mapped[str]
    amount: Mapped[Decimal]
    status: Mapped[str]
    created_at: Mapped[datetime] = set_on_insert()
