"""Integration tests for FR-17 (agent pay + commission), FR-21 (block/unblock), FR-24 (config)."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session
from tests.conftest import PASSWORD_HASH, build_catalog

from paylink.accounts import service as accounts
from paylink.accounts.models import AccountHolder
from paylink.integrations.base import BillerAccepted
from paylink.shared.models import AuditLog


def _make_agent(db: Session, phone: str = "01100000099") -> AccountHolder:
    agent = AccountHolder(
        type="AGENT",
        name="Shop Agent",
        phone=phone,
        password_hash=PASSWORD_HASH,
        shop_name="Corner Shop",
    )

    db.add(agent)
    db.flush()
    accounts.open_wallet(db, "AGENT", holder=agent)

    return agent


def test_agent_pays_on_behalf_of_customer_and_earns_commission(
    db: Session, sara, fund, login_as, monkeypatch: Any
) -> None:
    agent = _make_agent(db)
    fund(sara, "500.00")
    biller_service, _ = build_catalog(db)

    monkeypatch.setattr(
        "paylink.integrations.service.inquire_with_log",
        lambda *_a, **_kw: (BillerAccepted(amount_due=Decimal("350.00")), None),
    )
    monkeypatch.setattr(
        "paylink.integrations.service.pay",
        lambda *_a, **_kw: BillerAccepted(biller_reference="EC-AGENT-1"),
    )

    agent_client = login_as(agent.phone)
    inq = agent_client.post(
        "/agent/inquiries",
        json={
            "customer_phone": sara.phone,
            "biller_service_id": str(biller_service.id),
            "input_fields": {"meterNumber": "123"},
        },
    )
    assert inq.status_code == 201, inq.text

    pay = agent_client.post(
        "/agent/payments",
        json={"customer_phone": sara.phone, "inquiry_id": inq.json()["id"]},
        headers={"Idempotency-Key": "agent-pay-1"},
    )
    assert pay.status_code == 201, pay.text
    body = pay.json()
    assert body["status"] == "COMPLETED"
    assert body["initiated_by_agent_id"] == str(agent.id)
    # 40% of 2.50 EGP = 1.00 EGP (BR-7).
    assert Decimal(body["commission_amount"]) == Decimal("1.00")

    agent_bal = accounts.balance(db, accounts.wallet_of(db, agent.id).id)
    sara_bal = accounts.balance(db, accounts.wallet_of(db, sara.id).id)
    assert agent_bal.available == Decimal("1.00")
    assert sara_bal.available == Decimal("147.50")


def test_support_can_block_and_unblock_account(
    db: Session, sara, sara_client, support_client, fund, make_inquiry, monkeypatch: Any
) -> None:
    fund(sara, "500.00")
    blocked = support_client.post(
        f"/admin/accounts/{sara.id}/block",
        json={"reason_code": "SUSPECTED_FRAUD"},
    )
    assert blocked.status_code == 201, blocked.text

    inq1 = make_inquiry(sara)
    resp1 = sara_client.post(
        "/payments",
        json={"inquiry_id": str(inq1.id)},
        headers={"Idempotency-Key": "blocked-pay-1"},
    )
    assert resp1.status_code == 201
    assert resp1.json()["status"] == "REJECTED"
    assert resp1.json()["rejection_reason"] == "ACCOUNT_BLOCKED"

    unblocked = support_client.post(
        f"/admin/accounts/{sara.id}/unblock",
        json={"reason_code": "CLEARED"},
    )
    assert unblocked.status_code == 200, unblocked.text
    assert unblocked.json()["unblocked_count"] == 1

    monkeypatch.setattr(
        "paylink.integrations.service.pay",
        lambda *_a, **_kw: BillerAccepted(biller_reference="EC-UNBLK-1"),
    )
    inq2 = make_inquiry(sara)
    resp2 = sara_client.post(
        "/payments",
        json={"inquiry_id": str(inq2.id)},
        headers={"Idempotency-Key": "blocked-pay-2"},
    )
    assert resp2.status_code == 201
    assert resp2.json()["status"] == "COMPLETED"

    actions = db.scalars(
        select(AuditLog.action).where(AuditLog.entity_id == sara.id, AuditLog.audit_type == "ADMIN")
    ).all()
    assert "BLOCK_ACCOUNT" in actions
    assert "UNBLOCK_ACCOUNT" in actions


def test_admin_can_update_fee_rule_promotion_and_limit_policy(
    db: Session, admin_client, sara_client, make_biller, make_biller_service
) -> None:
    biller = make_biller("TestCo")
    service = make_biller_service(biller, "ELECTRICITY")

    # Customers cannot touch admin config endpoints.
    forbidden = sara_client.get("/admin/fee-rules")
    assert forbidden.status_code == 403

    rule_resp = admin_client.put(
        f"/admin/fee-rules/{service.id}",
        json={"fee_type": "FIXED", "fixed_amount": "3.00"},
    )
    assert rule_resp.status_code == 200, rule_resp.text
    assert Decimal(rule_resp.json()["fixed_amount"]) == Decimal("3.00")

    now = datetime.now(UTC)
    promo_resp = admin_client.post(
        "/admin/promotions",
        json={
            "biller_id": str(biller.id),
            "fee_override": "0.00",
            "starts_at": (now - timedelta(hours=1)).isoformat(),
            "ends_at": (now + timedelta(days=1)).isoformat(),
        },
    )
    assert promo_resp.status_code == 201, promo_resp.text
    assert Decimal(promo_resp.json()["fee_override"]) == Decimal("0.00")

    limit_resp = admin_client.put(
        "/admin/limit-policies/BASIC",
        json={"single_limit": "2000.00", "daily_limit": "6000.00"},
    )
    assert limit_resp.status_code == 200, limit_resp.text
    assert Decimal(limit_resp.json()["daily_limit"]) == Decimal("6000.00")

    bad_limit = admin_client.put(
        "/admin/limit-policies/BASIC",
        json={"single_limit": "9000.00", "daily_limit": "5000.00"},
    )
    assert bad_limit.status_code == 422

    policies = admin_client.get("/admin/limit-policies")
    assert policies.status_code == 200
