"""The three launch billers, their services and their fee rules (BR-3, BR-4).

ElectroCo sells electricity, AquaCo water and TopUpNet mobile top-ups. Their adapter settings
(`config`) start empty: the adapters fill in what they need. Internet (BR-5, tiered) has no biller
yet; adding NetCo is the NFR-4 exercise, an adapter folder plus catalog and fee rows.

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-11
"""

from collections.abc import Sequence
from decimal import Decimal
from uuid import uuid4

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0007"
down_revision: str | Sequence[str] | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# (code, name, protocol, adapter_key, service code, service name, category, required fields, fee)
LAUNCH = [
    (
        "ELECTROCO",
        "ElectroCo",
        "REST",
        "electroco",
        "ELECTRICITY",
        "Electricity bill",
        "ELECTRICITY",
        ["meterNumber"],
        {"fee_type": "FIXED", "fixed_amount": Decimal("2.50")},
    ),
    (
        "AQUACO",
        "AquaCo",
        "SOAP",
        "aquaco",
        "WATER",
        "Water bill",
        "WATER",
        ["accountNumber"],
        {"fee_type": "FIXED", "fixed_amount": Decimal("2.50")},
    ),
    (
        "TOPUPNET",
        "TopUpNet",
        "REST_CALLBACK",
        "topupnet",
        "MOBILE_TOPUP",
        "Mobile top-up",
        "MOBILE",
        ["phoneNumber"],
        {"fee_type": "PERCENTAGE", "percentage": Decimal("0.0150"), "min_fee": Decimal("1.00")},
    ),
]

JSONB = postgresql.JSONB(astext_type=sa.Text())


def upgrade() -> None:
    biller = sa.table(
        "biller",
        sa.column("id", sa.Uuid()),
        sa.column("code", sa.String()),
        sa.column("name", sa.String()),
        sa.column("protocol", sa.String()),
        sa.column("adapter_key", sa.String()),
        sa.column("status", sa.String()),
        sa.column("timeout_seconds", sa.Integer()),
        sa.column("config", JSONB),
    )
    service = sa.table(
        "biller_service",
        sa.column("id", sa.Uuid()),
        sa.column("biller_id", sa.Uuid()),
        sa.column("code", sa.String()),
        sa.column("name", sa.String()),
        sa.column("category", sa.String()),
        sa.column("required_fields", JSONB),
        sa.column("status", sa.String()),
    )
    fee_rule = sa.table(
        "fee_rule",
        sa.column("id", sa.Uuid()),
        sa.column("biller_service_id", sa.Uuid()),
        sa.column("fee_type", sa.String()),
        sa.column("fixed_amount", sa.Numeric(12, 2)),
        sa.column("percentage", sa.Numeric(5, 4)),
        sa.column("min_fee", sa.Numeric(12, 2)),
    )

    for code, name, protocol, adapter_key, svc_code, svc_name, category, fields, fee in LAUNCH:
        biller_id, service_id = uuid4(), uuid4()

        op.bulk_insert(
            biller,
            [
                {
                    "id": biller_id,
                    "code": code,
                    "name": name,
                    "protocol": protocol,
                    "adapter_key": adapter_key,
                    "status": "ACTIVE",
                    "timeout_seconds": 10,
                    "config": {},
                }
            ],
        )
        op.bulk_insert(
            service,
            [
                {
                    "id": service_id,
                    "biller_id": biller_id,
                    "code": svc_code,
                    "name": svc_name,
                    "category": category,
                    "required_fields": fields,
                    "status": "ACTIVE",
                }
            ],
        )
        op.bulk_insert(
            fee_rule,
            [
                {
                    "id": uuid4(),
                    "biller_service_id": service_id,
                    "fixed_amount": fee.get("fixed_amount"),
                    "percentage": fee.get("percentage"),
                    "min_fee": fee.get("min_fee"),
                    "fee_type": fee["fee_type"],
                }
            ],
        )


def downgrade() -> None:
    codes = ", ".join(f"'{row[0]}'" for row in LAUNCH)
    services = (
        "SELECT s.id FROM biller_service s JOIN biller b ON b.id = s.biller_id "
        f"WHERE b.code IN ({codes})"
    )

    op.execute(f"DELETE FROM fee_rule WHERE biller_service_id IN ({services})")
    op.execute(f"DELETE FROM biller_service WHERE id IN ({services})")
    op.execute(f"DELETE FROM biller WHERE code IN ({codes})")
