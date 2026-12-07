"""This module's tables: SMS and push messages and their delivery attempts."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import ForeignKey, Text
from sqlalchemy.orm import Mapped, mapped_column

from paylink.shared.db import Base, set_on_insert, uuid_pk


class Notification(Base):
    """One message on one channel. Retried until SENT or UNDELIVERED (BR-11)."""

    __tablename__ = "notification"

    id: Mapped[UUID] = uuid_pk()
    payment_id: Mapped[UUID] = mapped_column(ForeignKey("payment.id"), index=True)
    account_holder_id: Mapped[UUID] = mapped_column(ForeignKey("account_holder.id"))
    channel: Mapped[str]
    message: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(default="QUEUED")
    attempts: Mapped[int] = mapped_column(default=0)
    last_error: Mapped[str | None] = mapped_column(Text)
    next_attempt_at: Mapped[datetime | None]
    sent_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = set_on_insert()
