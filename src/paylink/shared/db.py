"""The declarative base every module's models inherit from, and the database session."""

from collections.abc import Iterator
from datetime import datetime
from decimal import Decimal
from functools import lru_cache
from typing import Annotated, Any
from uuid import UUID, uuid4

from fastapi import Depends
from sqlalchemy import DateTime, Engine, MetaData, Numeric, create_engine, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, MappedColumn, Session, mapped_column, sessionmaker

from paylink.shared.config import get_settings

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


def sqlalchemy_url(url: str) -> str:
    # docker-compose gives a plain postgresql:// URL; SQLAlchemy needs the psycopg 3 driver named.
    return url.replace("postgresql://", "postgresql+psycopg://", 1)


def database_url() -> str:
    return sqlalchemy_url(get_settings().database_url)


@lru_cache
def get_engine() -> Engine:
    # Models only reference other modules' tables by name, so every module's models must be
    # imported before the first flush, or a foreign key can't find its table.
    import paylink.models  # noqa: F401

    return create_engine(database_url(), pool_pre_ping=True, pool_size=20, max_overflow=30)


@lru_cache
def get_sessionmaker() -> sessionmaker[Session]:
    return sessionmaker(get_engine(), expire_on_commit=False)


def get_db() -> Iterator[Session]:
    """FastAPI dependency: one session per request, committed if the request succeeds."""
    with get_sessionmaker().begin() as session:
        yield session


# Use as `db: DB` in an endpoint. scope="function" commits before the response is sent, so a
# failed commit is an error response, never a success the database didn't keep.
DB = Annotated[Session, Depends(get_db, scope="function")]
