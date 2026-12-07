"""Demo users for trying PayLink by hand (manual/*.hurl, Swagger at /docs). Safe to run twice.

    uv run python scripts/dev_seed.py                          # against PAYLINK_DATABASE_URL
    docker compose exec app python scripts/dev_seed.py         # inside the running stack

Everyone's password is `paylink`.
"""

from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from paylink.accounts import service as accounts
from paylink.accounts.models import AccountHolder, StaffUser
from paylink.shared.audit import SYSTEM
from paylink.shared.auth import hash_password
from paylink.shared.db import get_sessionmaker

PASSWORD = "paylink"
SARA_PHONE = "01000000001"
SARA_STARTING_BALANCE = Decimal("500.00")  # docs/RULES.md reference case
STAFF = [
    ("Admin", "admin@paylink.local", "ADMIN"),
    ("Support", "support@paylink.local", "SUPPORT"),
]


def seed_sara(db: Session) -> None:
    exists = db.scalars(select(AccountHolder).where(AccountHolder.phone == SARA_PHONE)).first()

    if exists:
        return

    sara = AccountHolder(
        type="CUSTOMER",
        name="Sara",
        phone=SARA_PHONE,
        email="sara@paylink.local",
        password_hash=hash_password(PASSWORD),
        verification_level="BASIC",
    )

    db.add(sara)
    db.flush()

    wallet = accounts.open_wallet(db, "CUSTOMER", holder=sara)
    clearing = accounts.system_wallet(db, "TOPUP_CLEARING")

    accounts.post(
        db,
        [
            accounts.Movement(clearing.id, "TOPUP", available_delta=-SARA_STARTING_BALANCE),
            accounts.Movement(wallet.id, "TOPUP", available_delta=SARA_STARTING_BALANCE),
        ],
        reason_code="DEV_SEED",
        actor=SYSTEM,
    )


def seed_staff(db: Session) -> None:
    for name, email, role in STAFF:
        exists = db.scalars(select(StaffUser).where(StaffUser.email == email)).first()

        if not exists:
            password_hash = hash_password(PASSWORD)
            staff = StaffUser(name=name, email=email, password_hash=password_hash, role=role)

            db.add(staff)


def main() -> None:
    with get_sessionmaker().begin() as db:
        seed_sara(db)
        seed_staff(db)

    print(f"Seeded Sara ({SARA_PHONE}), admin and support. Password: {PASSWORD}")


if __name__ == "__main__":
    main()
