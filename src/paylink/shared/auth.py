"""Login sessions and the current user (requirements §5 A-8).

POST /auth/login (in accounts/) sets an httponly cookie holding a session id. Endpoints that need
the caller take `user: CurrentUserDep`, or add `Depends(require_role(...))` to limit who may call.
"""

import hashlib
import hmac
import secrets
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Annotated
from uuid import UUID

from fastapi import Depends, Request

from paylink.accounts.models import AccountHolder, StaffUser
from paylink.accounts.models import Session as LoginSession
from paylink.shared.audit import Actor
from paylink.shared.config import get_settings
from paylink.shared.db import DB
from paylink.shared.errors import Forbidden, Unauthenticated

SCRYPT_N = 2**14
SCRYPT_R = 8
SCRYPT_P = 1


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P)

    return f"scrypt${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    scheme, salt, digest = stored.split("$")

    if scheme != "scrypt":
        return False

    candidate = hashlib.scrypt(
        password.encode(), salt=bytes.fromhex(salt), n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P
    )

    return hmac.compare_digest(candidate.hex(), digest)


@dataclass(frozen=True)
class CurrentUser:
    """kind is HOLDER or STAFF. role is CUSTOMER or AGENT for holders, the staff role for staff."""

    id: UUID
    kind: str
    role: str
    name: str

    @property
    def actor(self) -> Actor:
        return Actor(id=self.id, type="STAFF" if self.kind == "STAFF" else self.role)


def start_session(db: DB, user_id: UUID, user_kind: str) -> LoginSession:
    ttl = timedelta(minutes=get_settings().session_ttl_minutes)
    session = LoginSession(
        id=secrets.token_urlsafe(32),
        user_id=user_id,
        user_kind=user_kind,
        expires_at=datetime.now(UTC) + ttl,
    )

    db.add(session)
    db.flush()

    return session


def end_session(db: DB, session_id: str) -> None:
    session = db.get(LoginSession, session_id)

    if session is not None:
        db.delete(session)
        db.flush()


def as_current_user(user: AccountHolder | StaffUser) -> CurrentUser:
    if isinstance(user, AccountHolder):
        return CurrentUser(id=user.id, kind="HOLDER", role=user.type, name=user.name)

    return CurrentUser(id=user.id, kind="STAFF", role=user.role, name=user.name)


def current_user(request: Request, db: DB) -> CurrentUser:
    session_id = request.cookies.get(get_settings().session_cookie)

    if not session_id:
        raise Unauthenticated("Log in first.")

    session = db.get(LoginSession, session_id)

    # A missing row means logged out; a past expiry means the login ran out.
    if session is None or session.expires_at <= datetime.now(UTC):
        raise Unauthenticated("Your session has ended. Log in again.", code="SESSION_EXPIRED")

    model = AccountHolder if session.user_kind == "HOLDER" else StaffUser
    user = db.get(model, session.user_id)

    if user is None:
        raise Unauthenticated("Your session has ended. Log in again.", code="SESSION_EXPIRED")

    return as_current_user(user)


CurrentUserDep = Annotated[CurrentUser, Depends(current_user)]


def require_role(*roles: str) -> Callable[[CurrentUser], CurrentUser]:
    """A dependency that lets only these roles through, e.g. require_role("ADMIN")."""

    def check(user: CurrentUserDep) -> CurrentUser:
        if user.role not in roles:
            raise Forbidden(f"Only {', '.join(roles)} may do this.")

        return user

    return check
