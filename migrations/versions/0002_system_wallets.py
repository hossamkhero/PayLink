"""System wallets: PayLink's FEE_INCOME and TOPUP_CLEARING wallets, one of each.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-07
"""

from collections.abc import Sequence
from uuid import uuid4

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: str | Sequence[str] | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SYSTEM_WALLETS = ["FEE_INCOME", "TOPUP_CLEARING"]


def upgrade() -> None:
    op.create_index(
        "uq_wallet_system_type",
        "wallet",
        ["wallet_type"],
        unique=True,
        postgresql_where="account_holder_id IS NULL AND biller_id IS NULL",
    )

    wallet = sa.table(
        "wallet",
        sa.column("id", sa.Uuid()),
        sa.column("wallet_type", sa.String()),
        sa.column("currency", sa.String()),
    )

    op.bulk_insert(
        wallet,
        [{"id": uuid4(), "wallet_type": kind, "currency": "EGP"} for kind in SYSTEM_WALLETS],
    )


def downgrade() -> None:
    op.execute(
        "DELETE FROM wallet WHERE account_holder_id IS NULL AND biller_id IS NULL "
        "AND wallet_type IN ('FEE_INCOME', 'TOPUP_CLEARING')"
    )
    op.drop_index("uq_wallet_system_type", table_name="wallet")
