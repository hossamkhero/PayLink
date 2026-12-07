"""Shared fixtures: a migrated test database, a rolled-back session per test, and an API client."""

import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, make_url, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from paylink.main import create_app
from paylink.shared.db import get_db, sqlalchemy_url

TEST_DATABASE_URL = sqlalchemy_url(
    os.environ.get(
        "PAYLINK_TEST_DATABASE_URL", "postgresql://paylink:paylink@localhost:5432/paylink_test"
    )
)

ROOT = Path(__file__).resolve().parent.parent


def create_database_if_missing(url: str) -> None:
    target = make_url(url)
    server = create_engine(target.set(database="postgres"), isolation_level="AUTOCOMMIT")

    try:
        with server.connect() as connection:
            exists = connection.execute(
                text("SELECT 1 FROM pg_database WHERE datname = :name"),
                {"name": target.database},
            ).scalar()

            if not exists:
                connection.execute(text(f'CREATE DATABASE "{target.database}"'))
    except OperationalError as error:
        pytest.fail(
            f"Can't reach the test database at {target.render_as_string()}. "
            f"Start one with `docker compose up -d db`.\n{error}",
            pytrace=False,
        )
    finally:
        server.dispose()


@pytest.fixture(scope="session")
def engine() -> Iterator[Engine]:
    create_database_if_missing(TEST_DATABASE_URL)

    engine = create_engine(TEST_DATABASE_URL)

    # Start every run from an empty schema, then build it with the real migrations.
    with engine.begin() as connection:
        connection.execute(text("DROP SCHEMA public CASCADE"))
        connection.execute(text("CREATE SCHEMA public"))

    config = Config(ROOT / "alembic.ini")

    config.set_main_option("script_location", str(ROOT / "migrations"))
    config.set_main_option("sqlalchemy.url", TEST_DATABASE_URL.replace("%", "%%"))
    command.upgrade(config, "head")

    yield engine

    engine.dispose()


@pytest.fixture
def db(engine: Engine) -> Iterator[Session]:
    """A session whose work is rolled back after the test, even if the code under test commits."""
    connection = engine.connect()
    transaction = connection.begin()
    session = Session(
        bind=connection, join_transaction_mode="create_savepoint", expire_on_commit=False
    )

    yield session

    session.close()
    transaction.rollback()
    connection.close()


@pytest.fixture
def client(db: Session) -> Iterator[TestClient]:
    """The app, with every request using the test's session."""
    app = create_app()

    def test_db() -> Iterator[Session]:
        yield db

    app.dependency_overrides[get_db] = test_db

    with TestClient(app) as client:
        yield client
