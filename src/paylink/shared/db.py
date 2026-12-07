"""The declarative base every module's models inherit from, and the database URL."""

import os
from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import DateTime, MetaData, Numeric, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, MappedColumn, mapped_column

# Constraint names are fixed, so migrations stay stable across machines.
NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_N_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

# Money is DECIMAL(12,2) EGP everywhere (BR-12). Rates such as 0.4000 or 0.0150 use RATE.
RATE = Numeric(5, 4)


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)

    type_annotation_map = {
        datetime: DateTime(timezone=True),
        Decimal: Numeric(12, 2),
        dict[str, Any]: JSONB,
        list[str]: JSONB,
    }

    # Read server-side defaults (created_at) back on insert.
    __mapper_args__ = {"eager_defaults": True}


def uuid_pk() -> MappedColumn[UUID]:
    return mapped_column(primary_key=True, default=uuid4)


def set_on_insert() -> MappedColumn[datetime]:
    return mapped_column(server_default=func.now())


LOCAL_DATABASE_URL = "postgresql://paylink:paylink@localhost:5432/paylink"


def database_url() -> str:
    url = os.environ.get("PAYLINK_DATABASE_URL", LOCAL_DATABASE_URL)

    # docker-compose gives a plain postgresql:// URL; SQLAlchemy needs the psycopg 3 driver named.
    return url.replace("postgresql://", "postgresql+psycopg://", 1)
