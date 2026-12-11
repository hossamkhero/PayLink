"""Shared fixtures: a migrated test database, a rolled-back session per test, and an API client."""

import os
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, make_url, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from paylink.accounts import service as accounts
from paylink.accounts.models import AccountHolder, StaffUser
from paylink.catalog.models import Biller, BillerService
from paylink.fees.models import FeeRule
from paylink.main import create_app
from paylink.payments.models import Inquiry, Payment
from paylink.shared.audit import SYSTEM
from paylink.shared.auth import hash_password
from paylink.shared.db import get_db, sqlalchemy_url

AMOUNT = Decimal("350.00")
FEE = Decimal("2.50")
TOTAL = Decimal("352.50")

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
def app(db: Session) -> FastAPI:
    """The app, with every request using the test's session."""
    app = create_app()

    def test_db() -> Iterator[Session]:
        yield db

    app.dependency_overrides[get_db] = test_db

    return app


@pytest.fixture
def client(app: FastAPI) -> TestClient:
    """A logged-out client."""
    return TestClient(app)


@pytest.fixture
def login_as(app: FastAPI) -> Callable[[str], TestClient]:
    """login_as(phone_or_email) gives a new client holding that user's session cookie."""

    def login(login: str) -> TestClient:
        client = TestClient(app)
        response = client.post("/auth/login", json={"login": login, "password": PASSWORD})

        assert response.status_code == 200, response.text

        return client

    return login


# Users

PASSWORD = "paylink-test"
PASSWORD_HASH = hash_password(PASSWORD)  # hashed once: scrypt is slow on purpose


@pytest.fixture
def make_customer(db: Session) -> Callable[..., AccountHolder]:
    """make_customer(phone=..., level="BASIC"): a customer with an empty, opened wallet."""

    def make(phone: str, name: str = "Customer", level: str = "BASIC") -> AccountHolder:
        customer = AccountHolder(
            type="CUSTOMER",
            name=name,
            phone=phone,
            password_hash=PASSWORD_HASH,
            verification_level=level,
        )

        db.add(customer)
        db.flush()
        accounts.open_wallet(db, "CUSTOMER", holder=customer)

        return customer

    return make


@pytest.fixture
def fund(db: Session) -> Callable[[AccountHolder, str], None]:
    """fund(holder, "500.00"): a card top-up into the holder's wallet, through the ledger."""

    def top_up(holder: AccountHolder, amount: str) -> None:
        wallet = accounts.wallet_of(db, holder.id)
        clearing = accounts.system_wallet(db, "TOPUP_CLEARING")

        accounts.post(
            db,
            [
                accounts.Movement(clearing.id, "TOPUP", available_delta=-Decimal(amount)),
                accounts.Movement(wallet.id, "TOPUP", available_delta=Decimal(amount)),
            ],
            reason_code="TOPUP_CARD",
            actor=SYSTEM,
        )

    return top_up


@pytest.fixture
def make_staff(db: Session) -> Callable[..., StaffUser]:
    """make_staff(email=..., role="ADMIN")."""

    def make(email: str, role: str, name: str = "Staff") -> StaffUser:
        staff = StaffUser(name=name, email=email, password_hash=PASSWORD_HASH, role=role)

        db.add(staff)
        db.flush()

        return staff

    return make


@pytest.fixture
def sara(make_customer: Callable[..., AccountHolder]) -> AccountHolder:
    """Sara from brief §2.2: a basic customer."""
    return make_customer(phone="01000000001", name="Sara")


@pytest.fixture
def sara_client(sara: AccountHolder, login_as: Callable[[str], TestClient]) -> TestClient:
    return login_as(sara.phone)


@pytest.fixture
def admin(make_staff: Callable[..., StaffUser]) -> StaffUser:
    return make_staff(email="admin@paylink.test", role="ADMIN", name="Admin")


@pytest.fixture
def admin_client(admin: StaffUser, login_as: Callable[[str], TestClient]) -> TestClient:
    return login_as(admin.email)


@pytest.fixture
def support(make_staff: Callable[..., StaffUser]) -> StaffUser:
    return make_staff(email="support@paylink.test", role="SUPPORT", name="Support")


@pytest.fixture
def support_client(support: StaffUser, login_as: Callable[[str], TestClient]) -> TestClient:
    return login_as(support.email)


# Catalog


@pytest.fixture
def make_biller(db: Session) -> Callable[..., Biller]:
    """make_biller(name, status="ACTIVE"): a biller whose code is unique to this test."""

    def make(name: str = "ElectroCo", status: str = "ACTIVE") -> Biller:
        biller = Biller(
            code=f"{name.upper()}-{uuid4().hex[:8]}",
            name=name,
            protocol="REST",
            adapter_key=name.lower(),
            status=status,
            config={},
        )

        db.add(biller)
        db.flush()

        return biller

    return make


@pytest.fixture
def make_biller_service(db: Session) -> Callable[..., BillerService]:
    """make_biller_service(biller, code, required_fields, status="ACTIVE")."""

    def make(
        biller: Biller,
        code: str = "ELECTRICITY",
        required_fields: list[str] | None = None,
        status: str = "ACTIVE",
    ) -> BillerService:
        service = BillerService(
            biller_id=biller.id,
            code=code,
            name=code.title(),
            category=code,
            required_fields=["meterNumber"] if required_fields is None else required_fields,
            status=status,
        )

        db.add(service)
        db.flush()

        return service

    return make


# Payments


def build_catalog(db: Session) -> tuple[BillerService, FeeRule]:
    """An ElectroCo electricity service and the fixed 2.50 fee rule that quotes it."""
    suffix = uuid4().hex[:8]
    biller = Biller(
        code=f"ELECTROCO-{suffix}",
        name="ElectroCo",
        protocol="REST",
        adapter_key="electroco",
        config={},
    )

    db.add(biller)
    db.flush()

    biller_service = BillerService(
        biller_id=biller.id,
        code="ELECTRICITY",
        name="Electricity",
        category="ELECTRICITY",
        required_fields=["meterNumber"],
    )

    db.add(biller_service)
    db.flush()

    fee_rule = FeeRule(
        biller_service_id=biller_service.id,
        fee_type="FIXED",
        fixed_amount=FEE,
    )

    db.add(fee_rule)
    db.flush()

    return biller_service, fee_rule


def build_payment(
    db: Session,
    holder: AccountHolder,
    status: str = "INITIATED",
    *,
    amount: Decimal = AMOUNT,
    fee: Decimal = FEE,
) -> Payment:
    """A payment with the catalog rows it needs; the status is set directly, not transitioned."""
    biller_service, fee_rule = build_catalog(db)

    payment = Payment(
        reference=uuid4().hex,
        account_holder_id=holder.id,
        wallet_id=accounts.wallet_of(db, holder.id).id,
        biller_service_id=biller_service.id,
        input_fields={"meterNumber": "123"},
        amount=amount,
        service_fee=fee,
        total=amount + fee,
        fee_rule_id=fee_rule.id,
        fee_snapshot={"fee_type": "FIXED", "fixed_amount": str(fee)},
        status=status,
    )

    db.add(payment)
    db.flush()

    return payment


@pytest.fixture
def make_payment(db: Session) -> Callable[..., Payment]:
    """make_payment(holder, status="INITIATED", amount=..., fee=...) in the test's session."""

    def make(
        holder: AccountHolder,
        status: str = "INITIATED",
        *,
        amount: Decimal = AMOUNT,
        fee: Decimal = FEE,
    ) -> Payment:
        return build_payment(db, holder, status, amount=amount, fee=fee)

    return make


@pytest.fixture
def payment(make_payment: Callable[..., Payment], sara: AccountHolder) -> Payment:
    """Sara's payment, as it looks while the biller is processing it."""
    return make_payment(sara, status="SENT_TO_BILLER")


@pytest.fixture
def make_inquiry(db: Session) -> Callable[..., Inquiry]:
    """make_inquiry(holder, expires_in=...): a bill preview of 350.00 + 2.50 = 352.50."""

    def make(
        holder: AccountHolder,
        *,
        amount: Decimal = AMOUNT,
        fee: Decimal = FEE,
        expires_in: timedelta = timedelta(minutes=5),
    ) -> Inquiry:
        biller_service, fee_rule = build_catalog(db)
        inquiry = Inquiry(
            account_holder_id=holder.id,
            biller_service_id=biller_service.id,
            input_fields={"meterNumber": "123"},
            amount_due=amount,
            service_fee=fee,
            total=amount + fee,
            fee_rule_id=fee_rule.id,
            fee_snapshot={"fee_type": "FIXED", "fixed_amount": str(fee)},
            expires_at=datetime.now(UTC) + expires_in,
        )

        db.add(inquiry)
        db.flush()

        return inquiry

    return make
