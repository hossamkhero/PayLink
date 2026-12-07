"""This module's tables: every call to a biller and every callback from one."""

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import ForeignKey, Index, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from paylink.shared.db import Base, set_on_insert, uuid_pk


class BillerCallLog(Base):
    __tablename__ = "biller_call_log"

    id: Mapped[UUID] = uuid_pk()
    biller_id: Mapped[UUID] = mapped_column(ForeignKey("biller.id"))
    payment_id: Mapped[UUID | None] = mapped_column(ForeignKey("payment.id"), index=True)
    inquiry_id: Mapped[UUID | None] = mapped_column(ForeignKey("inquiry.id"))
    operation: Mapped[str]
    request_body: Mapped[str] = mapped_column(Text)
    response_body: Mapped[str | None] = mapped_column(Text)
    outcome: Mapped[str]
    http_status: Mapped[int | None]
    duration_ms: Mapped[int | None]
    created_at: Mapped[datetime] = set_on_insert()


class BillerCallbackLog(Base):
    """Every callback is logged, duplicates included (HC6); only one per dedupe key is APPLIED."""

    __tablename__ = "biller_callback_log"
    __table_args__ = (
        Index(
            "uq_biller_callback_log_applied_dedupe_key",
            "biller_id",
            "dedupe_key",
            unique=True,
            postgresql_where="processing_result = 'APPLIED'",
        ),
    )

    id: Mapped[UUID] = uuid_pk()
    biller_id: Mapped[UUID] = mapped_column(ForeignKey("biller.id"))
    payment_id: Mapped[UUID | None] = mapped_column(ForeignKey("payment.id"), index=True)
    biller_reference: Mapped[str]
    external_event_id: Mapped[str | None]
    callback_status: Mapped[str]
    dedupe_key: Mapped[str]
    payload: Mapped[dict[str, Any]]
    processing_result: Mapped[str]
    received_at: Mapped[datetime] = mapped_column(server_default=func.now())
