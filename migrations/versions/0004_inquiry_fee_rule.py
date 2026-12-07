"""The fee rule an inquiry quoted from, so the payment freezes the same rule.

The inquiry already froze the amounts (`amount_due`, `service_fee`, `total`, `fee_snapshot`); the
rule id was the one thing a payment needed and the inquiry did not carry. No inquiry can exist
before this migration, because nothing created them yet.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-07
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004"
down_revision: str | Sequence[str] | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("inquiry", sa.Column("fee_rule_id", sa.Uuid(), nullable=False))
    op.create_foreign_key(
        op.f("fk_inquiry_fee_rule_id_fee_rule"), "inquiry", "fee_rule", ["fee_rule_id"], ["id"]
    )


def downgrade() -> None:
    op.drop_constraint(op.f("fk_inquiry_fee_rule_id_fee_rule"), "inquiry", type_="foreignkey")
    op.drop_column("inquiry", "fee_rule_id")
