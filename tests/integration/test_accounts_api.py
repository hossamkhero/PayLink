"""Integration tests for FR-1..FR-4 and FR-25 (register, verify, wallet, top-up, audit)."""

from decimal import Decimal
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from paylink.accounts import service as accounts
from paylink.accounts.models import AccountHolder, LedgerEntry
from paylink.shared.auth import hash_password


def test_register_creates_basic_customer_and_empty_wallet_and_rejects_duplicate(
    client: TestClient, db: Session
) -> None:
    phone = f"015{uuid4().hex[:8]}"
    payload = {
        "name": "Nadia",
        "phone": phone,
        "email": "nadia@test.eg",
        "password": "secret-password",
    }

    first = client.post("/auth/register", json=payload)
    assert first.status_code == 201, first.text
    body = first.json()
    assert body["verification_level"] == "BASIC"
    assert Decimal(body["available"]) == Decimal("0.00")
    assert Decimal(body["held"]) == Decimal("0.00")

    entries = db.scalars(
        select(LedgerEntry).where(LedgerEntry.wallet_id == body["wallet_id"])
    ).all()
    assert [e.entry_type for e in entries] == ["LEDGER_OPEN"]

    dup = client.post("/auth/register", json=payload)
    assert dup.status_code == 409
    assert dup.json()["error"]["code"] == "PHONE_ALREADY_REGISTERED"


def test_verification_upgrade_and_audit_log(
    sara_client: TestClient, admin_client: TestClient, sara: AccountHolder, db: Session
) -> None:
    req = sara_client.post("/accounts/verification-requests", json={"document_ref": "id-123.pdf"})
    assert req.status_code == 201, req.text
    req_id = req.json()["id"]

    # Non-admin cannot approve.
    assert sara_client.post(f"/admin/verification-requests/{req_id}/approve").status_code == 403

    approved = admin_client.post(f"/admin/verification-requests/{req_id}/approve")
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "APPROVED"

    db.refresh(sara)
    assert sara.verification_level == "VERIFIED"

    logs = admin_client.get("/admin/audit-logs?audit_type=ADMIN")
    assert logs.status_code == 200
    assert any(row["action"] == "VERIFICATION_APPROVED" for row in logs.json())


def test_card_topup_agent_topup_and_wallet_history(
    sara_client: TestClient, sara: AccountHolder, db: Session, fund, login_as
) -> None:
    card = sara_client.post("/wallet/topup", json={"amount": "500.00"})
    assert card.status_code == 201, card.text

    wallet = sara_client.get("/wallet?limit=10&offset=0")
    assert wallet.status_code == 200
    assert Decimal(wallet.json()["available"]) == Decimal("500.00")
    assert len(wallet.json()["entries"]) >= 2

    agent = AccountHolder(
        type="AGENT",
        name="Agent Shop",
        phone=f"018{uuid4().hex[:8]}",
        password_hash=hash_password("paylink-test"),
        verification_level=None,
    )
    db.add(agent)
    db.flush()
    accounts.open_wallet(db, "AGENT", holder=agent)
    fund(agent, "1000.00")

    agent_client = login_as(agent.phone)
    cash = agent_client.post(
        "/agent/topups", json={"customer_phone": sara.phone, "amount": "200.00"}
    )
    assert cash.status_code == 201, cash.text
    assert cash.json()["channel"] == "AGENT_CASH"

    sara_bal = accounts.balance(db, accounts.wallet_of(db, sara.id).id)
    agent_bal = accounts.balance(db, accounts.wallet_of(db, agent.id).id)
    assert sara_bal.available == Decimal("700.00")
    assert agent_bal.available == Decimal("800.00")
