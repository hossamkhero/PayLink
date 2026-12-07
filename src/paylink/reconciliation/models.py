"""This module's tables: reconciliation runs, settlement rows, and the discrepancies found."""

from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import ForeignKey, func
from sqlalchemy.orm import Mapped, mapped_column

from paylink.shared.db import Base, set_on_insert, uuid_pk


class ReconciliationRun(Base):
    """One settlement file from one biller, compared against PayLink's payments."""

    __tablename__ = "reconciliation_run"

    id: Mapped[UUID] = uuid_pk()
    biller_id: Mapped[UUID] = mapped_column(ForeignKey("biller.id"))
    settlement_date: Mapped[date]
    file_name: Mapped[str]
    status: Mapped[str] = mapped_column(default="RUNNING")
    started_at: Mapped[datetime] = mapped_column(server_default=func.now())
    finished_at: Mapped[datetime | None]


class SettlementRow(Base):
    __tablename__ = "settlement_row"

    id: Mapped[UUID] = uuid_pk()
    run_id: Mapped[UUID] = mapped_column(ForeignKey("reconciliation_run.id"), index=True)
    biller_reference: Mapped[str]
    amount: Mapped[Decimal]
    settlement_status: Mapped[str]
    matched_payment_id: Mapped[UUID | None] = mapped_column(ForeignKey("payment.id"))
    match_result: Mapped[str | None]


class Discrepancy(Base):
    """A difference for support to review. MISSING_SETTLEMENT rows have no settlement row."""

    __tablename__ = "discrepancy"

    id: Mapped[UUID] = uuid_pk()
    run_id: Mapped[UUID] = mapped_column(ForeignKey("reconciliation_run.id"), index=True)
    settlement_row_id: Mapped[UUID | None] = mapped_column(ForeignKey("settlement_row.id"))
    payment_id: Mapped[UUID | None] = mapped_column(ForeignKey("payment.id"))
    discrepancy_type: Mapped[str]
    expected: Mapped[str | None]
    actual: Mapped[str | None]
    status: Mapped[str] = mapped_column(default="OPEN")
    resolved_by: Mapped[UUID | None] = mapped_column(ForeignKey("staff_user.id"))
    resolved_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = set_on_insert()
