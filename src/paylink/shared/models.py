"""Shared tables: the audit log."""

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import CheckConstraint, ForeignKey
from sqlalchemy.orm import Mapped, mapped_column

from paylink.shared.db import Base, set_on_insert, uuid_pk


class AuditLog(Base):
    """Who did what, when and why (BR-19). A MONEY row belongs to exactly one ledger entry."""

    __tablename__ = "audit_log"
    __table_args__ = (
        # MONEY rows point at their ledger entry; ADMIN rows have none.
        CheckConstraint(
            "(audit_type = 'MONEY') = (ledger_entry_id IS NOT NULL)", name="money_has_entry"
        ),
    )

    id: Mapped[UUID] = uuid_pk()
    audit_type: Mapped[str]
    actor_id: Mapped[UUID | None]
    actor_type: Mapped[str]
    action: Mapped[str]
    reason_code: Mapped[str]
    correlation_id: Mapped[UUID | None]
    ledger_entry_id: Mapped[UUID | None] = mapped_column(ForeignKey("ledger_entry.id"), unique=True)
    entity_type: Mapped[str | None]
    entity_id: Mapped[UUID | None]
    before_state: Mapped[dict[str, Any] | None]
    after_state: Mapped[dict[str, Any] | None]
    details: Mapped[dict[str, Any] | None]
    created_at: Mapped[datetime] = set_on_insert()
