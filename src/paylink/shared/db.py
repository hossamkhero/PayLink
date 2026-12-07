"""The declarative base every module's models inherit from, and the database URL."""

import os

from sqlalchemy import MetaData
from sqlalchemy.orm import DeclarativeBase

# Constraint names are fixed, so migrations stay stable across machines.
NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_N_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


LOCAL_DATABASE_URL = "postgresql://paylink:paylink@localhost:5432/paylink"


def database_url() -> str:
    url = os.environ.get("PAYLINK_DATABASE_URL", LOCAL_DATABASE_URL)

    # docker-compose gives a plain postgresql:// URL; SQLAlchemy needs the psycopg 3 driver named.
    return url.replace("postgresql://", "postgresql+psycopg://", 1)
