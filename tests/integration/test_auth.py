from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from paylink.accounts.models import AccountHolder
from paylink.accounts.models import Session as LoginSession
from paylink.shared.auth import CurrentUser, require_role


def test_customer_logs_in_by_phone(sara: AccountHolder, sara_client: TestClient) -> None:
    response = sara_client.get("/auth/me")

    assert response.status_code == 200
    assert response.json() == {
        "id": str(sara.id),
        "kind": "HOLDER",
        "role": "CUSTOMER",
        "name": "Sara",
    }


def test_staff_logs_in_by_email(admin_client: TestClient) -> None:
    response = admin_client.get("/auth/me")

    assert response.json()["kind"] == "STAFF"
    assert response.json()["role"] == "ADMIN"


def test_login_sets_an_httponly_cookie(sara: AccountHolder, client: TestClient) -> None:
    response = client.post("/auth/login", json={"login": sara.phone, "password": "paylink-test"})

    assert "paylink_session=" in response.headers["set-cookie"]
    assert "HttpOnly" in response.headers["set-cookie"]


def test_wrong_password_is_rejected(sara: AccountHolder, client: TestClient) -> None:
    response = client.post("/auth/login", json={"login": sara.phone, "password": "wrong"})

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "INVALID_CREDENTIALS"


def test_me_needs_a_login(client: TestClient) -> None:
    response = client.get("/auth/me")

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "UNAUTHENTICATED"


def test_logout_ends_the_session(sara_client: TestClient) -> None:
    sara_client.post("/auth/logout")

    assert sara_client.get("/auth/me").status_code == 401


def test_an_expired_session_is_refused(
    db: Session, sara: AccountHolder, sara_client: TestClient
) -> None:
    session = db.scalars(select(LoginSession).where(LoginSession.user_id == sara.id)).one()
    session.expires_at = datetime.now(UTC) - timedelta(minutes=1)

    db.flush()

    response = sara_client.get("/auth/me")

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "SESSION_EXPIRED"


def test_require_role_lets_only_those_roles_through(
    app: FastAPI, sara_client: TestClient, admin_client: TestClient
) -> None:
    @app.get("/admin-only")
    def admin_only(user: Annotated[CurrentUser, Depends(require_role("ADMIN"))]) -> str:
        return user.name

    assert admin_client.get("/admin-only").json() == "Admin"
    assert sara_client.get("/admin-only").status_code == 403


def test_each_client_keeps_its_own_session(
    login_as: Callable[[str], TestClient], sara: AccountHolder, admin_client: TestClient
) -> None:
    other = login_as(sara.phone)

    assert other.get("/auth/me").json()["name"] == "Sara"
    assert admin_client.get("/auth/me").json()["name"] == "Admin"
