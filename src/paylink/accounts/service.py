"""Use cases. This is the module's public interface: other modules call only this file."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from paylink.accounts.models import AccountHolder, StaffUser
from paylink.shared.auth import CurrentUser, as_current_user, verify_password
from paylink.shared.errors import Unauthenticated


def authenticate(db: Session, login: str, password: str) -> CurrentUser:
    """Customers and agents log in by phone, staff by email (requirements §5 A-8)."""
    user: AccountHolder | StaffUser | None = db.scalars(
        select(AccountHolder).where(AccountHolder.phone == login)
    ).one_or_none()

    if user is None:
        user = db.scalars(select(StaffUser).where(StaffUser.email == login)).one_or_none()

    if user is None or not verify_password(password, user.password_hash):
        raise Unauthenticated("Wrong login or password.", code="INVALID_CREDENTIALS")

    return as_current_user(user)
