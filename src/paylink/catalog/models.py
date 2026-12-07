"""This module's tables: billers and the services they sell."""

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import ForeignKey, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from paylink.shared.db import Base, set_on_insert, uuid_pk


class Biller(Base):
    """adapter_key picks the integration adapter; config holds its URLs and settings."""

    __tablename__ = "biller"

    id: Mapped[UUID] = uuid_pk()
    code: Mapped[str] = mapped_column(unique=True)
    name: Mapped[str]
    protocol: Mapped[str]
    adapter_key: Mapped[str]
    status: Mapped[str] = mapped_column(default="ACTIVE")
    timeout_seconds: Mapped[int] = mapped_column(default=10)
    config: Mapped[dict[str, Any]] = mapped_column(default=dict)
    created_at: Mapped[datetime] = set_on_insert()
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())


class BillerService(Base):
    """What a biller sells, and the inputs a customer must give for it (e.g. ["meterNumber"])."""

    __tablename__ = "biller_service"
    __table_args__ = (UniqueConstraint("biller_id", "code"),)

    id: Mapped[UUID] = uuid_pk()
    biller_id: Mapped[UUID] = mapped_column(ForeignKey("biller.id"))
    code: Mapped[str]
    name: Mapped[str]
    category: Mapped[str]
    required_fields: Mapped[list[str]] = mapped_column(default=list)
    status: Mapped[str] = mapped_column(default="ACTIVE")
