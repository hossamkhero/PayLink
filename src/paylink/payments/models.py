"""This module's tables: inquiries, payments, idempotency keys, and the payment life cycle."""

from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from paylink.shared.db import RATE, Base, set_on_insert, uuid_pk


class Inquiry(Base):
    """A bill preview: amount due, fee and total. It expires."""

    __tablename__ = "inquiry"

    id: Mapped[UUID] = uuid_pk()
    account_holder_id: Mapped[UUID] = mapped_column(ForeignKey("account_holder.id"))
    biller_service_id: Mapped[UUID] = mapped_column(ForeignKey("biller_service.id"))
    fee_rule_id: Mapped[UUID] = mapped_column(ForeignKey("fee_rule.id"))
    input_fields: Mapped[dict[str, Any]]
    amount_due: Mapped[Decimal]
    service_fee: Mapped[Decimal]
    total: Mapped[Decimal]
    fee_snapshot: Mapped[dict[str, Any]]
    biller_bill_ref: Mapped[str | None]
    expires_at: Mapped[datetime]
    created_at: Mapped[datetime] = set_on_insert()


class Payment(Base):
    """One bill payment. status follows the life cycle in docs/RULES.md; version guards updates."""

    __tablename__ = "payment"
    __table_args__ = (
        ForeignKeyConstraint(
            ["account_holder_id", "payer_type"], ["account_holder.id", "account_holder.type"]
        ),
        ForeignKeyConstraint(
            ["initiated_by_agent_id", "agent_type"], ["account_holder.id", "account_holder.type"]
        ),
        CheckConstraint("payer_type = 'CUSTOMER'", name="payer_type"),
        CheckConstraint("agent_type = 'AGENT'", name="agent_type"),
        # An inquiry is paid once, but a refused attempt must stay as an audit row without
        # blocking the retry (FR-18). Postgres partial indexes skip the rejected attempts.
        Index(
            "uq_payment_inquiry_id_paid",
            "inquiry_id",
            unique=True,
            postgresql_where=text("status <> 'REJECTED'"),
        ),
        # The daily and velocity checks count this account's payments by time.
        Index("ix_payment_account_holder_created", "account_holder_id", "created_at"),
    )

    id: Mapped[UUID] = uuid_pk()
    reference: Mapped[str] = mapped_column(unique=True)
    correlation_id: Mapped[UUID] = mapped_column(default=uuid4)
    account_holder_id: Mapped[UUID]
    payer_type: Mapped[str] = mapped_column(default="CUSTOMER")
    wallet_id: Mapped[UUID] = mapped_column(ForeignKey("wallet.id"))
    initiated_by_agent_id: Mapped[UUID | None]
    agent_type: Mapped[str | None]
    biller_service_id: Mapped[UUID] = mapped_column(ForeignKey("biller_service.id"))
    inquiry_id: Mapped[UUID | None] = mapped_column(ForeignKey("inquiry.id"))
    input_fields: Mapped[dict[str, Any]]
    amount: Mapped[Decimal]
    service_fee: Mapped[Decimal]
    total: Mapped[Decimal]
    fee_rule_id: Mapped[UUID] = mapped_column(ForeignKey("fee_rule.id"))
    promotion_id: Mapped[UUID | None] = mapped_column(ForeignKey("promotion.id"))
    fee_snapshot: Mapped[dict[str, Any]]
    commission_rate: Mapped[Decimal | None] = mapped_column(RATE)
    commission_amount: Mapped[Decimal | None]
    status: Mapped[str] = mapped_column(default="INITIATED")
    rejection_reason: Mapped[str | None]
    failure_reason: Mapped[str | None]
    biller_reference: Mapped[str | None] = mapped_column(index=True)
    attempt_count: Mapped[int] = mapped_column(default=0)
    next_retry_at: Mapped[datetime | None]
    version: Mapped[int] = mapped_column(default=1)
    created_at: Mapped[datetime] = set_on_insert()
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())


class IdempotencyRecord(Base):
    """One row per (account holder, key): the first payment made with that key (BR-18)."""

    __tablename__ = "idempotency_record"

    account_holder_id: Mapped[UUID] = mapped_column(
        ForeignKey("account_holder.id"), primary_key=True
    )
    idempotency_key: Mapped[str] = mapped_column(primary_key=True)
    payment_id: Mapped[UUID] = mapped_column(ForeignKey("payment.id"), unique=True)
    created_at: Mapped[datetime] = set_on_insert()


class PaymentTransitionRule(Base):
    """The legal (from, to) pairs of the life cycle. Seeded by the initial migration."""

    __tablename__ = "payment_transition_rule"

    from_state: Mapped[str] = mapped_column(primary_key=True)
    to_state: Mapped[str] = mapped_column(primary_key=True)


class PaymentStateHistory(Base):
    """Every applied transition, numbered per payment.

    The creation row has no from_state, so no rule applies to it. `sequence` exists because
    `created_at` is `now()`, which is the same for every row written in one transaction.
    """

    __tablename__ = "payment_state_history"
    __table_args__ = (
        ForeignKeyConstraint(
            ["from_state", "to_state"],
            ["payment_transition_rule.from_state", "payment_transition_rule.to_state"],
        ),
        UniqueConstraint("payment_id", "sequence"),
    )

    id: Mapped[UUID] = uuid_pk()
    payment_id: Mapped[UUID] = mapped_column(ForeignKey("payment.id"), index=True)
    from_state: Mapped[str | None]
    to_state: Mapped[str]
    event: Mapped[str]
    sequence: Mapped[int]
    created_at: Mapped[datetime] = set_on_insert()
