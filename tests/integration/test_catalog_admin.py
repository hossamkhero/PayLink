"""US-07 / FR-6: the admin adds, edits and disables billers and services over HTTP.

The rules under test: only an admin may do it, every change is audited before it is acknowledged
(US-24), a new active biller shows up in the customer list on the very next read, and disabling a
biller stops new payments without stranding the ones already on their way.
"""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from paylink.accounts.models import StaffUser
from paylink.catalog import service as catalog
from paylink.catalog.models import BillerService
from paylink.payments import service as payments
from paylink.payments.models import Payment
from paylink.payments.states import PaymentEvent
from paylink.shared.errors import Unprocessable
from paylink.shared.models import AuditLog

NEW_BILLER = {
    "code": "FIBERCO",
    "name": "NetCo",
    "protocol": "REST",
    "adapter_key": "netco",
    "timeout_seconds": 10,
    "config": {"base_url": "http://netco.test"},
}

NEW_SERVICE = {
    "code": "INTERNET",
    "name": "Internet bill",
    "category": "INTERNET",
    "required_fields": ["landlineNumber"],
}


def audit_rows(db: Session, entity_id: str) -> list[AuditLog]:
    return list(
        db.scalars(
            select(AuditLog).where(AuditLog.entity_id == entity_id).order_by(AuditLog.created_at)
        )
    )


def create_biller(admin_client: TestClient, **changes) -> dict:
    response = admin_client.post("/admin/billers", json={**NEW_BILLER, **changes})

    assert response.status_code == 201, response.text

    return response.json()


# Who may do it


def test_a_customer_cannot_manage_billers(sara_client: TestClient) -> None:
    response = sara_client.post("/admin/billers", json=NEW_BILLER)

    assert response.status_code == 403


def test_support_cannot_manage_billers(support_client: TestClient) -> None:
    response = support_client.post("/admin/billers", json=NEW_BILLER)

    assert response.status_code == 403


def test_managing_billers_needs_a_login(client: TestClient) -> None:
    assert client.post("/admin/billers", json=NEW_BILLER).status_code == 401
    assert client.get("/admin/billers").status_code == 401


# Adding (US-07 AC1)


def test_a_new_active_biller_is_stored_and_shows_in_the_customer_list_at_once(
    admin_client: TestClient, sara_client: TestClient
) -> None:
    biller = create_biller(admin_client)

    admin_client.post(f"/admin/billers/{biller['id']}/services", json=NEW_SERVICE)

    listed = sara_client.get("/billers").json()
    shown = next(item for item in listed if item["id"] == biller["id"])

    assert biller["status"] == "ACTIVE"
    assert shown["services"][0]["required_fields"] == ["landlineNumber"]


def test_a_biller_added_as_disabled_stays_out_of_the_customer_list(
    admin_client: TestClient, sara_client: TestClient
) -> None:
    biller = create_biller(admin_client, status="DISABLED")

    admin_client.post(f"/admin/billers/{biller['id']}/services", json=NEW_SERVICE)

    assert biller["status"] == "DISABLED"
    assert biller["id"] not in {item["id"] for item in sara_client.get("/billers").json()}


def test_the_admin_sees_every_biller_with_its_settings_and_services(
    admin_client: TestClient,
) -> None:
    biller = create_biller(admin_client, status="DISABLED")

    admin_client.post(f"/admin/billers/{biller['id']}/services", json=NEW_SERVICE)

    listed = admin_client.get("/admin/billers").json()
    shown = next(item for item in listed if item["id"] == biller["id"])

    assert shown["adapter_key"] == "netco"
    assert shown["config"] == {"base_url": "http://netco.test"}
    assert shown["services"][0]["status"] == "ACTIVE"


def test_two_billers_cannot_share_a_code(admin_client: TestClient) -> None:
    create_biller(admin_client)

    response = admin_client.post("/admin/billers", json=NEW_BILLER)

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "BILLER_CODE_TAKEN"


def test_a_service_code_is_unique_within_its_biller(admin_client: TestClient) -> None:
    biller = create_biller(admin_client)
    url = f"/admin/billers/{biller['id']}/services"

    admin_client.post(url, json=NEW_SERVICE)
    response = admin_client.post(url, json=NEW_SERVICE)

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "SERVICE_CODE_TAKEN"


def test_a_service_for_an_unknown_biller_is_not_found(admin_client: TestClient) -> None:
    unknown = "00000000-0000-0000-0000-000000000000"

    response = admin_client.post(f"/admin/billers/{unknown}/services", json=NEW_SERVICE)

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "BILLER_NOT_FOUND"


def test_a_biller_with_an_unknown_status_is_refused(admin_client: TestClient) -> None:
    response = admin_client.post("/admin/billers", json={**NEW_BILLER, "status": "PAUSED"})

    assert response.status_code == 422


# Editing


def test_the_admin_edits_a_biller_and_a_service(admin_client: TestClient) -> None:
    biller = create_biller(admin_client)
    service = admin_client.post(f"/admin/billers/{biller['id']}/services", json=NEW_SERVICE).json()

    edited_biller = admin_client.patch(
        f"/admin/billers/{biller['id']}", json={"name": "NetCo Egypt", "timeout_seconds": 15}
    ).json()
    edited_service = admin_client.patch(
        f"/admin/services/{service['id']}", json={"required_fields": ["landlineNumber", "area"]}
    ).json()

    assert edited_biller["name"] == "NetCo Egypt"
    assert edited_biller["timeout_seconds"] == 15
    assert edited_biller["code"] == "FIBERCO"
    assert edited_service["required_fields"] == ["landlineNumber", "area"]


def test_an_edit_that_changes_nothing_writes_no_audit_row(
    admin_client: TestClient, db: Session
) -> None:
    biller = create_biller(admin_client)

    admin_client.patch(f"/admin/billers/{biller['id']}", json={"name": "NetCo"})

    assert [row.action for row in audit_rows(db, biller["id"])] == ["BILLER_CREATED"]


# Disabling (US-07 AC2)


def test_a_disabled_biller_leaves_the_customer_list_and_can_come_back(
    admin_client: TestClient, sara_client: TestClient
) -> None:
    biller = create_biller(admin_client)

    admin_client.post(f"/admin/billers/{biller['id']}/services", json=NEW_SERVICE)
    admin_client.patch(f"/admin/billers/{biller['id']}", json={"status": "DISABLED"})

    assert biller["id"] not in {item["id"] for item in sara_client.get("/billers").json()}

    admin_client.patch(f"/admin/billers/{biller['id']}", json={"status": "ACTIVE"})

    assert biller["id"] in {item["id"] for item in sara_client.get("/billers").json()}


def test_disabling_a_biller_stops_new_payments_but_not_the_ones_in_flight(
    admin_client: TestClient, db: Session, payment: Payment
) -> None:
    service = db.get(BillerService, payment.biller_service_id)

    admin_client.patch(f"/admin/billers/{service.biller_id}", json={"status": "DISABLED"})

    # A new payment to this biller is refused ...
    with pytest.raises(Unprocessable) as error:
        catalog.get_payable_service(db, service.id)

    assert error.value.code == "BILLER_DISABLED"

    # ... while the one already sent to the biller still reaches its final state.
    payments.transition(db, payment, PaymentEvent.CONFIRMED)

    assert payment.status == "COMPLETED"
    assert catalog.get_biller(db, service.biller_id).status == "DISABLED"


# The audit trail (US-24)


def test_creating_a_biller_is_audited_with_who_what_and_after(
    admin_client: TestClient, admin: StaffUser, db: Session
) -> None:
    biller = create_biller(admin_client)

    (row,) = audit_rows(db, biller["id"])

    assert row.audit_type == "ADMIN"
    assert row.actor_id == admin.id
    assert row.action == "BILLER_CREATED"
    assert row.entity_type == "biller"
    assert row.after_state["code"] == "FIBERCO"
    assert row.before_state is None
    assert row.created_at is not None


def test_a_change_is_audited_with_what_it_was_and_what_it_became(
    admin_client: TestClient, db: Session
) -> None:
    biller = create_biller(admin_client)

    admin_client.patch(f"/admin/billers/{biller['id']}", json={"status": "DISABLED"})

    created, disabled = audit_rows(db, biller["id"])

    assert disabled.action == "BILLER_DISABLED"
    assert disabled.before_state == {"status": "ACTIVE"}
    assert disabled.after_state == {"status": "DISABLED"}


def test_enabling_and_other_edits_have_their_own_actions(
    admin_client: TestClient, db: Session
) -> None:
    biller = create_biller(admin_client, status="DISABLED")

    admin_client.patch(f"/admin/billers/{biller['id']}", json={"status": "ACTIVE"})
    admin_client.patch(f"/admin/billers/{biller['id']}", json={"timeout_seconds": 20})

    actions = [row.action for row in audit_rows(db, biller["id"])]

    assert actions == ["BILLER_CREATED", "BILLER_ENABLED", "BILLER_UPDATED"]


def test_the_reason_the_admin_gives_is_kept_in_the_audit_row(
    admin_client: TestClient, db: Session
) -> None:
    biller = create_biller(admin_client)

    admin_client.patch(
        f"/admin/billers/{biller['id']}",
        json={"status": "DISABLED", "reason": "ElectroCo planned maintenance"},
    )

    disabled = audit_rows(db, biller["id"])[-1]

    assert disabled.details == {"reason": "ElectroCo planned maintenance"}


def test_service_changes_are_audited_too(admin_client: TestClient, db: Session) -> None:
    biller = create_biller(admin_client)
    service = admin_client.post(f"/admin/billers/{biller['id']}/services", json=NEW_SERVICE).json()

    admin_client.patch(f"/admin/services/{service['id']}", json={"status": "DISABLED"})

    created, disabled = audit_rows(db, service["id"])

    assert created.action == "SERVICE_CREATED"
    assert created.entity_type == "biller_service"
    assert disabled.action == "SERVICE_DISABLED"
    assert disabled.before_state == {"status": "ACTIVE"}
    assert disabled.after_state == {"status": "DISABLED"}


def test_a_refused_change_leaves_no_audit_row(admin_client: TestClient, db: Session) -> None:
    create_biller(admin_client)

    before = db.scalars(select(AuditLog)).all()
    admin_client.post("/admin/billers", json=NEW_BILLER)
    after = db.scalars(select(AuditLog)).all()

    assert len(after) == len(before)
