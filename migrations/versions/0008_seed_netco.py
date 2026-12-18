"""Seed NetCo internet biller with tiered BR-5 fee rule (US-08, NFR-4).

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-18
"""

from collections.abc import Sequence
from decimal import Decimal
from uuid import uuid4

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0008"
down_revision: str | Sequence[str] | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSONB = postgresql.JSONB(astext_type=sa.Text())


def upgrade() -> None:
    biller_id, service_id, fee_rule_id = uuid4(), uuid4(), uuid4()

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
    )
    fee_tier = sa.table(
        "fee_tier",
        sa.column("id", sa.Uuid()),
        sa.column("fee_rule_id", sa.Uuid()),
        sa.column("min_amount", sa.Numeric(12, 2)),
        sa.column("max_amount", sa.Numeric(12, 2)),
        sa.column("fee", sa.Numeric(12, 2)),
    )

    op.bulk_insert(
        biller,
        [
            {
                "id": biller_id,
                "code": "NETCO",
                "name": "NetCo",
                "protocol": "REST",
                "adapter_key": "netco",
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
                "code": "INTERNET",
                "name": "Internet bill",
                "category": "INTERNET",
                "required_fields": ["subscriberId"],
                "status": "ACTIVE",
            }
        ],
    )
    op.bulk_insert(
        fee_rule,
        [
            {
                "id": fee_rule_id,
                "biller_service_id": service_id,
                "fee_type": "TIERED",
            }
        ],
    )
    # BR-5: 2.00 EGP up to and including 200.00 EGP, 4.00 EGP above.
    op.bulk_insert(
        fee_tier,
        [
            {
                "id": uuid4(),
                "fee_rule_id": fee_rule_id,
                "min_amount": Decimal("0.01"),
                "max_amount": Decimal("200.00"),
                "fee": Decimal("2.00"),
            },
            {
                "id": uuid4(),
                "fee_rule_id": fee_rule_id,
                "min_amount": Decimal("200.01"),
                "max_amount": None,
                "fee": Decimal("4.00"),
            },
        ],
    )


def downgrade() -> None:
    services = (
        "SELECT s.id FROM biller_service s JOIN biller b ON b.id = s.biller_id "
        "WHERE b.code = 'NETCO'"
    )
    rules = f"SELECT id FROM fee_rule WHERE biller_service_id IN ({services})"

    op.execute(f"DELETE FROM fee_tier WHERE fee_rule_id IN ({rules})")
    op.execute(f"DELETE FROM fee_rule WHERE biller_service_id IN ({services})")
    op.execute(f"DELETE FROM biller_service WHERE id IN ({services})")
    op.execute("DELETE FROM biller WHERE code = 'NETCO'")
