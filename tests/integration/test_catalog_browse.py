"""US-06 / FR-7: the billers page, over HTTP.

The migrations seed the real billers, so these tests look for the rows they create by id and never
count the page.
"""

from fastapi.testclient import TestClient

from paylink.catalog.models import Biller


def find(body: list[dict], biller: Biller) -> dict | None:
    return next((item for item in body if item["id"] == str(biller.id)), None)


def test_a_customer_sees_each_active_biller_with_its_required_fields(
    sara_client: TestClient, make_biller, make_biller_service
) -> None:
    electro = make_biller("ElectroCo")
    topup = make_biller("TopUpNet")
    make_biller_service(electro, "ELECTRICITY", ["meterNumber"])
    make_biller_service(topup, "MOBILE", ["phoneNumber"])

    response = sara_client.get("/billers")

    assert response.status_code == 200, response.text

    body = response.json()

    assert find(body, electro)["services"][0]["required_fields"] == ["meterNumber"]
    assert find(body, topup)["services"][0]["required_fields"] == ["phoneNumber"]


def test_a_biller_shows_what_the_customer_needs_to_choose_it(
    sara_client: TestClient, make_biller, make_biller_service
) -> None:
    biller = make_biller("ElectroCo")
    service = make_biller_service(biller, "ELECTRICITY")

    item = find(sara_client.get("/billers").json(), biller)

    assert item["code"] == biller.code
    assert item["name"] == "ElectroCo"
    assert item["services"][0]["id"] == str(service.id)
    assert item["services"][0]["name"] == service.name
    assert item["services"][0]["category"] == "ELECTRICITY"


def test_a_disabled_biller_is_not_in_the_customer_list(
    sara_client: TestClient, make_biller, make_biller_service
) -> None:
    biller = make_biller("AquaCo", status="DISABLED")
    make_biller_service(biller, "WATER")

    assert find(sara_client.get("/billers").json(), biller) is None


def test_the_billers_page_needs_a_login(client: TestClient) -> None:
    response = client.get("/billers")

    assert response.status_code == 401


def test_the_internal_adapter_settings_never_reach_the_customer(
    sara_client: TestClient, make_biller, make_biller_service
) -> None:
    biller = make_biller("ElectroCo")

    make_biller_service(biller)

    item = find(sara_client.get("/billers").json(), biller)

    assert "adapter_key" not in item
    assert "config" not in item
    assert "timeout_seconds" not in item


def seeded_service(body: list[dict], code: str) -> dict | None:
    return next(
        (service for item in body for service in item["services"] if service["category"] == code),
        None,
    )


def test_the_three_launch_billers_are_there_from_the_start(sara_client: TestClient) -> None:
    body = sara_client.get("/billers").json()

    assert seeded_service(body, "ELECTRICITY") is not None
    assert seeded_service(body, "WATER") is not None
    assert seeded_service(body, "MOBILE") is not None
