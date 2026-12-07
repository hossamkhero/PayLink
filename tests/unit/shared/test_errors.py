from fastapi import FastAPI
from fastapi.testclient import TestClient

from paylink.shared import errors


def make_client() -> TestClient:
    app = FastAPI()

    errors.install(app)

    @app.get("/conflict")
    def conflict() -> None:
        raise errors.Conflict("Phone is taken.", code="PHONE_ALREADY_REGISTERED")

    @app.get("/number/{n}")
    def number(n: int) -> int:
        return n

    return TestClient(app)


def test_app_error_uses_the_shared_format() -> None:
    response = make_client().get("/conflict")

    assert response.status_code == 409
    assert response.json() == {
        "error": {
            "code": "PHONE_ALREADY_REGISTERED",
            "message": "Phone is taken.",
            "details": {},
        }
    }


def test_validation_error_uses_the_shared_format() -> None:
    response = make_client().get("/number/abc")

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"


def test_unknown_route_uses_the_shared_format() -> None:
    response = make_client().get("/missing")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "HTTP_ERROR"
