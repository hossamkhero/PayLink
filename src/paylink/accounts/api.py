"""Endpoints."""

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel

from paylink.accounts import service
from paylink.shared.auth import CurrentUser, CurrentUserDep, end_session, start_session
from paylink.shared.config import get_settings
from paylink.shared.db import DB

router = APIRouter(tags=["accounts"])


class LoginRequest(BaseModel):
    login: str  # phone for customers and agents, email for staff
    password: str


@router.post("/auth/login")
def login(body: LoginRequest, response: Response, db: DB) -> CurrentUser:
    settings = get_settings()
    user = service.authenticate(db, body.login, body.password)
    session = start_session(db, user.id, user.kind)

    response.set_cookie(
        settings.session_cookie,
        session.id,
        max_age=settings.session_ttl_minutes * 60,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
    )

    return user


@router.post("/auth/logout", status_code=204)
def logout(request: Request, response: Response, db: DB) -> None:
    settings = get_settings()
    session_id = request.cookies.get(settings.session_cookie)

    if session_id:
        end_session(db, session_id)

    response.delete_cookie(settings.session_cookie)


@router.get("/auth/me")
def me(user: CurrentUserDep) -> CurrentUser:
    return user
