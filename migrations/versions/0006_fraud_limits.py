"""Fraud limits: an inquiry is paid once, and the limit queries have an index.

FR-18 keeps every refused attempt as a REJECTED payment. Migration 0005's UNIQUE(inquiry_id) would
then stop the customer retrying after a top-up, so it becomes a partial unique index that ignores
rejected attempts. The daily and velocity checks also get the (account_holder_id, created_at)
index they scan.

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-09
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006"
down_revision: str | Sequence[str] | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_constraint(op.f("uq_payment_inquiry_id"), "payment", type_="unique")
    op.create_index(
        "uq_payment_inquiry_id_paid",
        "payment",
        ["inquiry_id"],
        unique=True,
        postgresql_where=sa.text("status <> 'REJECTED'"),
    )
    op.create_index(
        "ix_payment_account_holder_created",
        "payment",
        ["account_holder_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_payment_account_holder_created", table_name="payment")
    op.drop_index("uq_payment_inquiry_id_paid", table_name="payment")
    op.create_unique_constraint(op.f("uq_payment_inquiry_id"), "payment", ["inquiry_id"])
